"""Stage 3: Distinct purpose & strict evidence gates for the 4 Trend Radar tracks.

Tracks:
- early_baby:       Brand-new young faceless channels breaking out early (long-form 8+m, real breakout).
- growing_topics:   Confirmed rising demand across 2+ independent channels (>=3x same-age baseline).
- emerging_formats: Repeatable novel mechanics confirmed vs a genuinely matched 90+d archive (1 card per format).
- ideas:            Testable pilot concepts backed by viewer questions & non-zero live demand.

Hard rules:
- Baseline seeding on first run (and cross-check with Stage 1 signal_ledger.json) prevents
  existing/old signals from falsely surfacing as "new".
- Same format/topic/signal re-surfaces ONLY when NEW evidence arrives.
- API failure / stale scan reports status='unavailable' ("Scan unavailable"), NOT "No new signals".
- Clean run with 0 fresh verified items reports status='no_new_signals' ("No new signals").
- Zero external API calls.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

NO_NEW_SIGNALS_MSG = "No new signals"
SCAN_UNAVAILABLE_MSG = "Scan unavailable"
BASELINE_MSG = "Baseline initialized — waiting for new signals"
EXCLUDED_CATEGORIES = {"Bodycam", "AI Drama"}
MAX_AGE_RECENT_DAYS = 14
BABY_MIN_DURATION_MIN = 8
BABY_MIN_VIEWS = 25000
EARLY_MIN_VPD = 3000
EMERGING_MIN_VPD = 1000
IDEAS_MIN_CHANNELS = 2
IDEAS_MIN_MEDIAN_VPD = 500

import faceless_filter

NON_FACELESS_RE = faceless_filter.NON_FACELESS_RE


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _load_seen(path: Path) -> tuple[bool, dict[str, dict[str, str]]]:
    if not path.exists():
        return False, {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("tracks"), dict):
            tracks = {k: v for k, v in raw["tracks"].items() if isinstance(v, dict)}
            return bool(raw.get("initialized")), tracks
    except Exception:
        pass
    return False, {}


def _load_baseline_ids(ledger_path: Path | None) -> set[str]:
    if ledger_path is None or not ledger_path.exists():
        return set()
    try:
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
        items = raw.get("items") if isinstance(raw, dict) else None
        if not isinstance(items, dict):
            return set()
        return {k for k, v in items.items() if isinstance(v, dict) and v.get("is_baseline")}
    except Exception:
        return set()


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


def _num(val: Any, default: float = 0.0) -> float:
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def _is_faceless_ok(item: dict[str, Any]) -> bool:
    if faceless_filter.is_legacy_police_or_bodycam(item):
        return False
    return faceless_filter.is_allowed(item)


def _seen_sig(entry: Any) -> str | None:
    if isinstance(entry, dict):
        s = entry.get("sig")
        return str(s) if s is not None else None
    if isinstance(entry, str) and entry:
        return entry
    return None


def _seen_rev(entry: Any) -> int:
    if isinstance(entry, dict):
        try:
            return max(0, int(entry.get("rev") or 0))
        except Exception:
            return 0
    return 0


def _parse_iso_epoch(raw: Any) -> float:
    if not isinstance(raw, str) or not raw.strip():
        return 0.0
    txt = raw.strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(txt)
    except ValueError:
        try:
            dt = datetime.fromisoformat(txt[:10])
        except ValueError:
            return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _make_seen_entry(
    ev_sig: str,
    prev_entry: Any,
    now_iso: str,
    *,
    faceless_status: str = faceless_filter.STATUS_CONFIRMED,
) -> dict[str, Any]:
    return {
        "sig": ev_sig,
        "rev": _seen_rev(prev_entry) + 1,
        "updated_at": now_iso,
        "faceless_status": faceless_status,
    }


def _apply_evidence_gate(
    track_name: str,
    candidates: list[tuple[str, str, dict[str, Any]]],
    seen_tracks: dict[str, dict[str, Any]],
    seeding_now: bool,
    baseline_ids: set[str],
    upstream_unavailable: bool = False,
) -> dict[str, Any]:
    """Filter candidates strictly:
      - REJECTED faceless items are dropped completely.
      - UNVERIFIED faceless items are separated into 'unverified' (NEVER mixed into 'active'!).
      - Only CONFIRMED faceless items can appear in 'active'.
      - Unchanged/baseline items never re-surface as 'new'.
    """
    track_seen = seen_tracks.setdefault(track_name, {})
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    active: list[dict[str, Any]] = []
    archived: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []
    suppressed = 0
    baseline_cnt = 0

    for key, ev_sig, item in candidates:
        f_status = faceless_filter.classify_faceless(item)["status"]
        if f_status == faceless_filter.STATUS_REJECTED:
            continue
        if f_status != faceless_filter.STATUS_CONFIRMED:
            unverified.append({**item, "faceless_status": faceless_filter.STATUS_UNVERIFIED})
            if seeding_now and key not in track_seen:
                track_seen[key] = _make_seen_entry(
                    ev_sig,
                    None,
                    now_iso,
                    faceless_status=faceless_filter.STATUS_UNVERIFIED,
                )
            continue
        prev_entry = track_seen.get(key)
        prev_sig = _seen_sig(prev_entry)
        was_unverified = (
            isinstance(prev_entry, dict)
            and prev_entry.get("faceless_status") == faceless_filter.STATUS_UNVERIFIED
        )
        # First-run baseline seeding
        if prev_sig is None and seeding_now:
            track_seen[key] = _make_seen_entry(
                ev_sig,
                None,
                now_iso,
                faceless_status=faceless_filter.STATUS_CONFIRMED,
            )
            baseline_cnt += 1
            archived.append({**item, "evidence_state": "baseline", "evidence_signature": ev_sig})
            continue
        # Respect Stage 1 baseline ledger (if unchanged)
        if prev_sig is None and key in baseline_ids:
            track_seen[key] = _make_seen_entry(
                ev_sig,
                None,
                now_iso,
                faceless_status=faceless_filter.STATUS_CONFIRMED,
            )
            baseline_cnt += 1
            archived.append({**item, "evidence_state": "baseline", "evidence_signature": ev_sig})
            continue
        # Backward-compatible suppression: legacy entries (no faceless_status) are treated as previously confirmed;
        # only an explicit UNVERIFIED -> CONFIRMED transition counts as new visual evidence even with unchanged views.
        if prev_sig == ev_sig and not was_unverified:
            suppressed += 1
            archived.append({**item, "evidence_state": "previously_shown", "evidence_signature": ev_sig})
            continue
        is_updated = (prev_sig is not None) and (not was_unverified)
        out_item = {
            **item,
            "evidence_state": "visual_confirmed" if was_unverified else ("updated_evidence" if is_updated else "new"),
            "evidence_signature": ev_sig,
        }
        track_seen[key] = _make_seen_entry(
            ev_sig,
            prev_entry,
            now_iso,
            faceless_status=faceless_filter.STATUS_CONFIRMED,
        )
        active.append(out_item)

    if upstream_unavailable:
        return {
            "status": "unavailable",
            "message": SCAN_UNAVAILABLE_MSG,
            "confirmed_only": True,
            "active_count": 0,
            "unverified_count": len(unverified),
            "baseline_count": baseline_cnt,
            "suppressed_unchanged": suppressed,
            "active": [],
            "unverified": unverified,
            "archived": archived[:30],
        }
    if seeding_now:
        return {
            "status": "baseline_seeded",
            "message": BASELINE_MSG,
            "confirmed_only": True,
            "active_count": 0,
            "unverified_count": len(unverified),
            "baseline_count": baseline_cnt,
            "suppressed_unchanged": suppressed,
            "active": [],
            "unverified": unverified,
            "archived": archived[:30],
        }
    if not active:
        return {
            "status": "no_new_signals",
            "message": NO_NEW_SIGNALS_MSG,
            "confirmed_only": True,
            "active_count": 0,
            "unverified_count": len(unverified),
            "baseline_count": baseline_cnt,
            "suppressed_unchanged": suppressed,
            "active": [],
            "unverified": unverified,
            "archived": archived[:30],
        }
    return {
        "status": "active",
        "message": f"{len(active)} confirmed faceless signal(s)",
        "confirmed_only": True,
        "active_count": len(active),
        "unverified_count": len(unverified),
        "baseline_count": baseline_cnt,
        "suppressed_unchanged": suppressed,
        "active": active,
        "unverified": unverified,
        "archived": archived[:30],
    }


def record_view_history(
    data: dict[str, Any] | None,
    history_path: str | Path,
    today: date | None = None,
    max_days: int = 30,
) -> dict[str, Any]:
    """Record daily view-count snapshots (0 API calls) for real 7d/14d same-age comparisons."""
    now_str = str(today or date.today())
    hp = Path(history_path)
    hist: dict[str, Any] = {"version": 1, "snapshots": {}}
    if hp.exists():
        try:
            raw = json.loads(hp.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("snapshots"), dict):
                hist = raw
        except Exception:
            hist = {"version": 1, "snapshots": {}}

    snaps: dict[str, dict[str, int]] = hist["snapshots"]
    day_snap: dict[str, int] = snaps.get(now_str) if isinstance(snaps.get(now_str), dict) else {}
    for v in (data or {}).get("videos") or []:
        vid = v.get("id")
        if not vid or v.get("language") != "English" or (v.get("duration") or 0) < 480:
            continue
        views = int(_num(v.get("view_count")))
        if views >= 0:
            day_snap[str(vid)] = views
    snaps[now_str] = day_snap
    # Keep newest max_days snapshots
    keep_dates = sorted(snaps.keys())[-max_days:]
    hist["snapshots"] = {d: snaps[d] for d in keep_dates}
    _atomic_write_json(hp, hist)
    return hist


def _video_format_id(v: dict[str, Any], format_map: dict[str, str] | None = None) -> str:
    """Return a REAL format identifier (NEVER fall back to category!)."""
    vid = str(v.get("id") or "")
    if format_map and vid in format_map and format_map[vid]:
        return str(format_map[vid]).strip().lower()
    for key in ("format_key", "verified_format_id", "visual_format", "format_tag"):
        val = str(v.get(key) or "").strip().lower()
        if val:
            return val
    return ""


def _same_age_7d_baseline(
    ch_id: str,
    target_vid_id: str,
    target_age_days: int,
    videos: list[dict[str, Any]],
    view_history: dict[str, Any] | None,
    today: date,
    tolerance_days: int = 1,
) -> float | None:
    """Compute a REAL same-age median from recorded view-history snapshots.

    For each OTHER video on the same channel, computes:
        age_at_snapshot = (snapshot_date - video_published_date).days
    Only snapshots where |age_at_snapshot - target_age_days| <= tolerance_days qualify.
    A 3-day-old video is NEVER compared against a 93-day or 193-day video.
    Returns None when fewer than 2 same-age historical video snapshots exist.
    """
    snaps = (view_history or {}).get("snapshots") if isinstance(view_history, dict) else None
    if not isinstance(snaps, dict) or not snaps or target_age_days < 0:
        return None

    parsed_snaps: list[tuple[date, dict[str, Any]]] = []
    for d_str, s_map in snaps.items():
        sd = _parse_date(d_str)
        if sd is not None and isinstance(s_map, dict):
            parsed_snaps.append((sd, s_map))
    if not parsed_snaps:
        return None

    best_by_vid: dict[str, tuple[int, float]] = {}
    for ov in videos:
        if str(ov.get("channel_id") or "") != ch_id:
            continue
        ovid = str(ov.get("id") or "")
        if not ovid or ovid == target_vid_id:
            continue
        ov_pub = _parse_date(ov.get("published_at"))
        if ov_pub is None:
            ov_age = ov.get("age_days")
            if ov_age is None:
                continue
            from datetime import timedelta
            ov_pub = today - timedelta(days=int(ov_age))
        for sd, s_map in parsed_snaps:
            if ovid not in s_map:
                continue
            views_at_snap = _num(s_map[ovid])
            if views_at_snap <= 0:
                continue
            age_at_snap = (sd - ov_pub).days
            if age_at_snap < 0:
                continue
            diff = abs(age_at_snap - target_age_days)
            if diff <= tolerance_days:
                prev = best_by_vid.get(ovid)
                if prev is None or diff < prev[0]:
                    best_by_vid[ovid] = (diff, views_at_snap)

    if len(best_by_vid) < 2:
        return None
    vals = sorted(v for _, v in best_by_vid.values())
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 == 1 else (vals[mid - 1] + vals[mid]) / 2.0


def compute_growth_evidence(
    data: dict[str, Any] | None,
    row: dict[str, Any],
    view_history: dict[str, Any] | None = None,
    format_map: dict[str, str] | None = None,
    today: date | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Compute real growthEvidence requiring BOTH:
      1. Matching REAL format identifier (NEVER category proxy!)
      2. Real 7d/14d same-age baseline from view_history snapshots (NEVER lifetime median!)

    Lifetime multiplier is kept strictly as 'lifetime_multiplier_hint' (estimate only).
    """
    if not data or not isinstance(data.get("videos"), list):
        return [], "insufficient_evidence"
    now = today or date.today()
    phrase = str(row.get("search") or row.get("query") or "").lower().strip()
    tokens = [t for t in re.findall(r"[a-z0-9]+", phrase) if len(t) >= 3]
    if len(tokens) < 2:
        return [], "insufficient_evidence"

    videos = data["videos"]
    by_ch: dict[str, dict[str, Any]] = {}
    for v in videos:
        if v.get("language") != "English" or (v.get("duration") or 0) < 480:
            continue
        if v.get("category") in EXCLUDED_CATEGORIES:
            continue
        age = v.get("age_days")
        if age is None or int(age) > MAX_AGE_RECENT_DAYS:
            continue
        cid = str(v.get("channel_id") or "")
        if not cid:
            continue
        title_low = str(v.get("title") or "").lower()
        if not all(t in title_low for t in tokens):
            continue
        fmt_id = _video_format_id(v, format_map)
        if not fmt_id:
            # Missing verified format -> cannot assert sameFormat!
            continue
        views = int(_num(v.get("view_count")))
        same_age_base = _same_age_7d_baseline(cid, str(v.get("id") or ""), int(age), videos, view_history, now)
        if same_age_base is None or same_age_base <= 0:
            # No real same-age snapshot history -> insufficient evidence (keep lifetime mult as hint only)
            continue
        same_age_mult = round(views / same_age_base, 2)
        prev = by_ch.get(cid)
        if prev is None or same_age_mult > prev["sameAgeMultiple"]:
            by_ch[cid] = {
                "channelId": cid,
                "videoId": v.get("id"),
                "formatId": fmt_id,
                "exactTopic": True,
                "sameFormat": True,
                "sameAgeBaseline": round(same_age_base, 1),
                "views": views,
                "sameAgeMultiple": same_age_mult,
                "lifetime_multiplier_hint": round(_num(v.get("multiplier_8m") or v.get("multiplier")), 2),
            }

    if len(by_ch) < 2:
        return list(by_ch.values()), "insufficient_evidence"
    # Group strictly by REAL formatId (NEVER category!)
    by_fmt: dict[str, list[dict[str, Any]]] = {}
    for ev in by_ch.values():
        by_fmt.setdefault(ev["formatId"], []).append(ev)
    best_group = max(by_fmt.values(), key=len)
    strong = [ev for ev in best_group if ev["sameAgeMultiple"] >= 3.0]
    if len(strong) >= 2:
        return strong, "verified"
    return list(by_ch.values()), "insufficient_evidence"


def evaluate_tracks(
    early: dict[str, Any] | None,
    baby: dict[str, Any] | None,
    predicted: dict[str, Any] | None,
    seen_path: str | Path,
    today: date | None = None,
    persist: bool = True,
    seed_baseline: bool = True,
    ledger_path: str | Path | None = None,
    data: dict[str, Any] | None = None,
    view_history: dict[str, Any] | None = None,
    format_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Evaluate all 4 Stage 3 tracks with separate purpose & strict evidence gates."""
    now = today or date.today()
    spath = Path(seen_path)
    initialized, seen_tracks = _load_seen(spath)
    seeding_now = (not initialized) and seed_baseline
    baseline_ids = _load_baseline_ids(Path(ledger_path) if ledger_path is not None else None)

    video_by_id = {str(v.get("id")): v for v in (data or {}).get("videos", []) if v.get("id")}
    format_rows = (((predicted or {}).get("emerging") or {}).get("formats") or {}).get("rows") or []
    visual_by_id = {str(v.get("id")): v for v in format_rows if v.get("id") and v.get("model")}
    # 1. Early / Baby track (faceless + 8+ min + real breakout velocity/views)
    early_cands: list[tuple[str, str, dict[str, Any]]] = []
    for e in (early or {}).get("early_signals") or []:
        if e.get("category") in EXCLUDED_CATEGORIES or not _is_faceless_ok(e):
            continue
        age = e.get("age_days")
        subs = e.get("subs")
        vpd = _num(e.get("views_per_day"))
        dur_m = _num(e.get("duration_min"))
        if age is None or age > 7 or subs is None or subs > 5000 or vpd < EARLY_MIN_VPD or dur_m < 8:
            continue
        vid = str(e.get("video_id") or "")
        if not vid:
            continue
        ev_sig = _sig("early", vid, int(_num(e.get("views")) // 25000))
        evidence = video_by_id.get(vid, {})
        visual = visual_by_id.get(vid, {})
        statuses = [faceless_filter.classify_faceless(x) for x in (e, evidence, visual)]
        f_res = next((x for x in statuses if x["status"] == "REJECTED"), None) or next((x for x in statuses if x["status"] == "CONFIRMED"), statuses[0])
        early_cands.append((f"video:{vid}", ev_sig, {**e, "kind": "early_video", "faceless_status": f_res["status"], "faceless_reason": f_res["reason"]}))

    # Prefer unified 22-language baby_early_22lang (0-30d channel, <=7d video, 8+m, 1-4v kept).
    # When explicitly present as [], do NOT fall back to the legacy 35-day baby_breakouts.json list!
    baby_22 = (predicted or {}).get("baby_early_22lang")
    if isinstance(baby_22, list):
        for b in baby_22:
            if b.get("category") in EXCLUDED_CATEGORIES or not _is_faceless_ok(b):
                continue
            ch_age = b.get("channel_age_days")
            v_age = b.get("age_days")
            dur_m = _num(b.get("duration_min"))
            views = _num(b.get("view_count"))
            vel_7d = _num(b.get("views_7d_velocity"))
            if ch_age is None or not (0 <= int(ch_age) <= 30):
                continue
            if v_age is None or not (0 <= int(v_age) <= 7):
                continue
            if dur_m < BABY_MIN_DURATION_MIN:
                continue
            if views < BABY_MIN_VIEWS and vel_7d < 5000:
                continue
            cid = str(b.get("channel_id") or "")
            if not cid:
                continue
            vid = str(b.get("video_id") or "")
            visual = visual_by_id.get(vid, {}) if vid else {}
            statuses = [faceless_filter.classify_faceless(x) for x in (b, visual) if x]
            f_res = next((x for x in statuses if x["status"] == "REJECTED"), None) or next((x for x in statuses if x["status"] == "CONFIRMED"), statuses[0])
            if f_res["status"] == faceless_filter.STATUS_REJECTED:
                continue
            ev_sig = _sig("baby22", cid, vid or b.get("title") or "", int(views // 50000))
            early_cands.append((f"baby:{cid}", ev_sig, {"kind": "baby_channel", **b, "faceless_status": f_res["status"], "faceless_reason": f_res["reason"]}))
    else:
        for b in (baby or {}).get("channels") or []:
            if b.get("category") in EXCLUDED_CATEGORIES or not _is_faceless_ok(b):
                continue
            age = b.get("age_days")
            dur_m = _num(b.get("top_video_min"))
            views = _num(b.get("top_video_views"))
            if age is None or age > 35 or dur_m < BABY_MIN_DURATION_MIN or views < BABY_MIN_VIEWS:
                continue
            cid = str(b.get("channel_id") or "")
            if not cid:
                continue
            ev_sig = _sig("baby", cid, b.get("top_video_id") or b.get("top_video_title") or "", int(views // 50000))
            f_res = faceless_filter.classify_faceless(b)
            early_cands.append((f"baby:{cid}", ev_sig, {"kind": "baby_channel", "faceless_status": f_res["status"], "faceless_reason": f_res["reason"], **b}))

    early_res = _apply_evidence_gate("early_baby", early_cands, seen_tracks, seeding_now, baseline_ids)
    early_res["purpose"] = "Spot brand-new young faceless channels breaking out early (22 langs)"
    early_res["evidence_gate"] = "Baby 0-30d ch, <=7d video, 8+m, >=25K views or >=5K vpd, 1-4v kept, faceless OR Early <=7d, <=5K subs, >=3K vpd, 8+m, faceless"

    # 2. Growing topics track (MUST have actual 2+ independent channels >=3x same-age baseline!)
    em = (predicted or {}).get("emerging") or {}
    grow_cands: list[tuple[str, str, dict[str, Any]]] = []
    grow_insufficient = 0
    for row in em.get("rows") or []:
        if not _is_faceless_ok(row):
            continue
        growth_ev = row.get("growthEvidence") or []
        if not growth_ev and data is not None:
            growth_ev, g_status = compute_growth_evidence(data, row, view_history=view_history, format_map=format_map, today=now)
            if g_status != "verified":
                grow_insufficient += 1
                continue
        strong_cids = sorted(
            {
                str(v.get("channelId"))
                for v in growth_ev
                if v.get("exactTopic") is True
                and v.get("sameFormat") is True
                and v.get("channelId")
                and _num(v.get("sameAgeMultiple")) >= 3.0
            }
        )
        if len(strong_cids) < 2:
            grow_insufficient += 1
            continue
        topic_key = str(row.get("search") or row.get("query") or "").lower().strip()
        if not topic_key:
            continue
        ev_sig = _sig("grow", topic_key, ",".join(strong_cids), int(_num(row.get("current"))))
        grow_cands.append((f"topic:{topic_key}", ev_sig, {**row, "growthEvidence": growth_ev, "verified_channels": strong_cids}))

    grow_res = _apply_evidence_gate("growing_topics", grow_cands, seen_tracks, seeding_now, baseline_ids)
    grow_res["insufficient_evidence_count"] = grow_insufficient
    if not grow_res["active_count"] and grow_res["status"] == "no_new_signals" and grow_insufficient > 0:
        grow_res["reason"] = "insufficient evidence"
    grow_res["purpose"] = "Confirm rising demand across 2+ independent channels in the same window"
    grow_res["evidence_gate"] = "2+ independent channels with exactTopic=True, sameFormat=True, sameAgeMultiple>=3x (real data.json baseline)"

    # 3. Emerging formats track (strict real date, velocity, matched archive, 1 BEST CARD per format!)
    fmt = em.get("formats") or {}
    best_by_format: dict[str, dict[str, Any]] = {}
    for r in fmt.get("rows") or []:
        st = str(r.get("status") or "")
        if st not in ("EMERGING CANDIDATE", "EARLY LEAD"):
            continue
        if r.get("field") in EXCLUDED_CATEGORIES or not _is_faceless_ok(r):
            continue
        pub = _parse_date(r.get("published"))
        if pub is None or (now - pub).days > MAX_AGE_RECENT_DAYS:
            continue
        if _num(r.get("views_per_day")) < EMERGING_MIN_VPD:
            continue
        if not str(r.get("reference") or "").strip() or not (r.get("diff_tokens") or []):
            continue
        fkey = str(r.get("format_key") or r.get("id") or "").strip()
        if not fkey:
            continue
        prev = best_by_format.get(fkey)
        rank = (1 if st == "EMERGING CANDIDATE" else 0, _num(r.get("views_per_day")), _num(r.get("views")))
        if prev is None or rank > prev["_rank"]:
            best_by_format[fkey] = {**r, "_rank": rank}

    fmt_unavailable = bool(fmt.get("stopped_reason")) and not best_by_format
    fmt_cands: list[tuple[str, str, dict[str, Any]]] = []
    for fkey, r in sorted(best_by_format.items()):
        clean = {k: v for k, v in r.items() if k != "_rank"}
        peer_ids = sorted(clean.get("peer_ids") or [])
        ev_sig = _sig("fmt", fkey, clean.get("status"), ",".join(peer_ids), clean.get("reference") or "")
        f_res = faceless_filter.classify_faceless(clean)
        fmt_cands.append((f"fmt:{fkey}", ev_sig, {**clean, "faceless_status": f_res["status"], "faceless_reason": f_res["reason"]}))

    fmt_res = _apply_evidence_gate(
        "emerging_formats", fmt_cands, seen_tracks, seeding_now, baseline_ids, upstream_unavailable=fmt_unavailable
    )
    if fmt_unavailable:
        fmt_res["upstream_reason"] = str(fmt.get("stopped_reason"))
    fmt_res["purpose"] = "Detect repeatable novel visual/mechanic formats vs matched 90+d archive"
    fmt_res["evidence_gate"] = "Real <=14d date, >=1K vpd, matched 90+d archive + diff_tokens; 1 best card per format"

    # 4. Ideas track (non-zero live demand; API error = 'unavailable' -> 'Scan unavailable'!)
    lab = em.get("concepts") or {}
    ideas_unavailable = bool(lab.get("stale")) or str(lab.get("status") or "").lower() == "unavailable"
    idea_cands: list[tuple[str, str, dict[str, Any]]] = []
    if not ideas_unavailable:
        for idea in lab.get("ideas") or []:
            decision = str(idea.get("decision") or "")
            if decision not in ("Pilot candidate", "Test"):
                continue
            name = str(idea.get("name") or "").strip()
            me = idea.get("marketEvidence") or {}
            if not name or not isinstance(me, dict):
                continue
            if int(_num(me.get("count"))) < IDEAS_MIN_CHANNELS or _num(me.get("median")) < IDEAS_MIN_MEDIAN_VPD:
                continue
            if not _is_faceless_ok(idea):
                continue
            ikey = f"idea:{name.lower()}"
            ev_sig = _sig("idea", name.lower(), decision, int(_num(me.get("count"))), int(_num(me.get("median"))))
            f_res = faceless_filter.classify_faceless(idea)
            idea_cands.append((ikey, ev_sig, {**idea, "faceless_status": f_res["status"], "faceless_reason": f_res["reason"]}))

    idea_res = _apply_evidence_gate(
        "ideas", idea_cands, seen_tracks, seeding_now, baseline_ids, upstream_unavailable=ideas_unavailable
    )
    idea_res["purpose"] = "Testable pilot concepts backed by viewer questions & live demand"
    idea_res["evidence_gate"] = f"Fresh (non-stale), decision in ('Pilot candidate','Test'), marketEvidence >= {IDEAS_MIN_CHANNELS} ch & >= {IDEAS_MIN_MEDIAN_VPD} median vpd"

    if persist:
        legacy_migrated = False
        if spath.exists():
            try:
                prev_doc = json.loads(spath.read_text(encoding="utf-8"))
                if isinstance(prev_doc, dict) and prev_doc.get("legacy_logs_migrated"):
                    legacy_migrated = True
            except Exception:
                pass
        out_seen: dict[str, Any] = {
            "version": 2,
            "initialized": True,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tracks": seen_tracks,
        }
        if legacy_migrated:
            out_seen["legacy_logs_migrated"] = True
        _atomic_write_json(spath, out_seen)

    return {
        "date": str(now),
        "baseline_seeded_this_run": seeding_now,
        "api_calls": 0,
        "tracks": {
            "early_baby": early_res,
            "growing_topics": grow_res,
            "emerging_formats": fmt_res,
            "ideas": idea_res,
        },
    }


def merge_stage3_seen(local_seen: dict | None, remote_seen: dict | None) -> dict[str, Any]:
    """Non-destructive union merge of two stage3_seen.json states (Windows + Cloud).

    Never compares signature hashes lexicographically: compares entries strictly by
    (rev, updated_at_epoch), falling back to parent document updated_at for legacy bare strings.
    Preserves initialized=True and legacy_logs_migrated=True once set on either side.
    """
    loc = dict(local_seen) if isinstance(local_seen, dict) else {}
    rem = dict(remote_seen) if isinstance(remote_seen, dict) else {}
    loc_tracks = loc.get("tracks") if isinstance(loc.get("tracks"), dict) else {}
    rem_tracks = rem.get("tracks") if isinstance(rem.get("tracks"), dict) else {}
    loc_doc_ts = _parse_iso_epoch(loc.get("updated_at"))
    rem_doc_ts = _parse_iso_epoch(rem.get("updated_at"))

    def _entry_rank(val: Any, doc_ts: float) -> tuple[int, int, float]:
        if isinstance(val, dict):
            rev = _seen_rev(val)
            confirmed_flag = 0 if val.get("faceless_status") == faceless_filter.STATUS_UNVERIFIED else 1
            ts = _parse_iso_epoch(val.get("updated_at") or val.get("last_seen") or val.get("first_seen")) or doc_ts
            # Structured entry with rev/timestamp always ranks above unversioned bare string (rev=0)
            return (max(1, rev) if val.get("sig") is not None else rev, confirmed_flag, ts)
        return (0, 1, doc_ts)

    merged_tracks: dict[str, dict[str, Any]] = {}
    for tname in sorted(set(loc_tracks) | set(rem_tracks)):
        lt = loc_tracks.get(tname) if isinstance(loc_tracks.get(tname), dict) else {}
        rt = rem_tracks.get(tname) if isinstance(rem_tracks.get(tname), dict) else {}
        t_out: dict[str, Any] = {}
        for k in sorted(set(lt) | set(rt)):
            lv = lt.get(k)
            rv = rt.get(k)
            if lv is not None and rv is not None:
                l_rank = _entry_rank(lv, loc_doc_ts)
                r_rank = _entry_rank(rv, rem_doc_ts)
                t_out[k] = rv if r_rank > l_rank else lv
            else:
                t_out[k] = lv if lv is not None else rv
        merged_tracks[tname] = t_out

    initialized = bool(loc.get("initialized")) or bool(rem.get("initialized")) or any(
        bool(v) for v in merged_tracks.values()
    )
    legacy_migrated = bool(loc.get("legacy_logs_migrated")) or bool(rem.get("legacy_logs_migrated"))
    updated_at = (
        str(rem.get("updated_at")) if rem_doc_ts > loc_doc_ts and rem.get("updated_at")
        else str(loc.get("updated_at") or rem.get("updated_at") or datetime.now(timezone.utc).isoformat(timespec="seconds"))
    )
    version = max(2, int(loc.get("version") or 2), int(rem.get("version") or 2))
    out: dict[str, Any] = {
        "version": version,
        "initialized": initialized,
        "updated_at": updated_at,
        "tracks": merged_tracks,
    }
    if legacy_migrated:
        out["legacy_logs_migrated"] = True
    return out


def main(base_dir: str | Path | None = None) -> int:
    base = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    load = lambda name: json.loads((base / name).read_text(encoding="utf-8")) if (base / name).exists() else None
    data = load("data.json")
    view_hist = record_view_history(data, base / "logs" / "view_history_snapshots.json")
    fmt_hist = load("format_history_local.json") or {}
    format_map = {
        str(x["id"]): str(x.get("format_key") or x.get("visual_style") or "")
        for x in (fmt_hist.get("history") or []) + (fmt_hist.get("rows") or [])
        if isinstance(x, dict) and x.get("id") and (x.get("format_key") or x.get("visual_style"))
    }
    shared_seen = base / "stage3_seen.json"
    legacy_seen = base / "logs" / "stage3_seen.json"
    cur_data: dict[str, Any] = {}
    if shared_seen.exists():
        try:
            parsed_cur = json.loads(shared_seen.read_text(encoding="utf-8"))
            if isinstance(parsed_cur, dict):
                cur_data = parsed_cur
        except Exception:
            cur_data = {}
    # Migrate legacy logs/stage3_seen.json STRICTLY ONCE (when legacy_logs_migrated is not yet True)
    if legacy_seen.exists() and not cur_data.get("legacy_logs_migrated"):
        try:
            leg_data = json.loads(legacy_seen.read_text(encoding="utf-8"))
            if isinstance(leg_data, dict):
                merged_seen = merge_stage3_seen(cur_data, leg_data)
                merged_seen["legacy_logs_migrated"] = True
                _atomic_write_json(shared_seen, merged_seen)
        except Exception:
            pass
    out = evaluate_tracks(
        early=load("early_radar.json"),
        baby=load("baby_breakouts.json"),
        predicted=load("predicted_niches.json"),
        seen_path=shared_seen,
        ledger_path=base / "logs" / "signal_ledger.json",
        data=data,
        view_history=view_hist,
        format_map=format_map,
        persist=True,
    )
    out["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if isinstance(data, dict) and data.get("generated_at"):
        out["data_generated_at"] = data["generated_at"]
    _atomic_write_json(base / "stage3_signals.json", out)
    summary = " | ".join(f"{k}={v['active_count']} ({v['status']})" for k, v in out["tracks"].items())
    print(f"Stage 3 signals saved: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
