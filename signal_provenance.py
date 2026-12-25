"""Stage 1: Candidate provenance, category coverage, first-hit channels,
and new/updated/previously-shown signal tracking.

Zero external API calls. Operates purely on local Trend Radar snapshots.
Never modifies main data.json or live logs; writes only to the specified ledger path.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

STATE_NEW = "new"
STATE_UPDATED = "updated"
STATE_PREVIOUSLY_SHOWN = "previously_shown"

MEANINGFUL_VIEW_DELTA_ABS = 1000
MEANINGFUL_VIEW_DELTA_PCT = 0.25
MEANINGFUL_MULT_DELTA = 0.5
CONCENTRATION_WARN_SHARE = 0.30
MAX_LEDGER_ITEMS = 50000


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _load_ledger(path: Path) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    if not path.exists():
        return {"version": 1, "items": {}, "channels": {}, "runs": 0}, warnings
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("ledger root must be a dict")
        raw.setdefault("version", 1)
        raw.setdefault("items", {})
        raw.setdefault("channels", {})
        raw.setdefault("runs", 0)
        return raw, warnings
    except Exception as exc:
        warnings.append(f"Corrupt ledger ignored safely: {type(exc).__name__}: {exc}")
        return {"version": 1, "items": {}, "channels": {}, "runs": 0}, warnings


def _num(val: Any, default: float = 0.0) -> float:
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def _is_meaningful_update(prev: dict[str, Any], curr: dict[str, Any]) -> bool:
    prev_views = _num(prev.get("views"))
    curr_views = _num(curr.get("views"))
    if curr_views - prev_views >= MEANINGFUL_VIEW_DELTA_ABS:
        if prev_views <= 0 or (curr_views - prev_views) / prev_views >= MEANINGFUL_VIEW_DELTA_PCT:
            return True
    prev_mult = _num(prev.get("multiplier"))
    curr_mult = _num(curr.get("multiplier"))
    if curr_mult - prev_mult >= MEANINGFUL_MULT_DELTA:
        return True
    prev_status = str(prev.get("status") or "")
    curr_status = str(curr.get("status") or "")
    if curr_status and prev_status and curr_status != prev_status:
        return True
    return False


def _extract_candidates(
    data: dict[str, Any],
    early: dict[str, Any] | None = None,
    baby: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}

    # 1. Breakout videos from data.json (1-14d English 8+ min, multiplier >= 1.5)
    for v in data.get("videos") or []:
        vid = v.get("id")
        if not vid or v.get("language") != "English":
            continue
        if (v.get("duration") or 0) < 480:
            continue
        age = v.get("age_days")
        if age is None or not (1 <= int(age) <= 14):
            continue
        mult = _num(v.get("multiplier_8m") or v.get("multiplier"))
        if mult < 1.5:
            continue
        key = f"video:{vid}"
        candidates[key] = {
            "signal_key": key,
            "id": vid,
            "source_stage": "data_breakout_14d",
            "category": v.get("category") or "Unknown",
            "channel_id": v.get("channel_id") or "",
            "channel_name": v.get("channel_name") or "",
            "title": v.get("title") or "",
            "published_date": str(v.get("published_at") or "")[:10],
            "views": int(_num(v.get("view_count"))),
            "views_per_day": round(_num(v.get("views_per_day")), 1),
            "multiplier": round(mult, 2),
            "status": "breakout",
            "channel_subs": int(_num(v.get("channel_subs"))),
            "channel_age_days": int(_num(v.get("channel_age_days"))),
        }

    # 2. Early Radar signals (enrich provenance if already present, else add)
    for e in (early or {}).get("early_signals") or []:
        vid = e.get("video_id")
        if not vid:
            continue
        key = f"video:{vid}"
        if key in candidates:
            candidates[key]["source_stage"] = "early_radar+data_breakout_14d"
            candidates[key]["status"] = "early_signal"
        else:
            candidates[key] = {
                "signal_key": key,
                "id": vid,
                "source_stage": "early_radar",
                "category": e.get("category") or "Unknown",
                "channel_id": e.get("channel_id") or "",
                "channel_name": e.get("channel_name") or "",
                "title": e.get("title") or "",
                "published_date": str(e.get("published_at") or "")[:10],
                "views": int(_num(e.get("views"))),
                "views_per_day": round(_num(e.get("views_per_day")), 1),
                "multiplier": round(_num(e.get("multiplier")), 2),
                "status": "early_signal",
                "channel_subs": int(_num(e.get("subs"))),
                "channel_age_days": int(_num(e.get("channel_age_days"))),
            }

    # 3. Baby channels (<=35d)
    for b in (baby or {}).get("channels") or []:
        cid = b.get("channel_id")
        if not cid:
            continue
        key = f"baby:{cid}"
        candidates[key] = {
            "signal_key": key,
            "id": cid,
            "source_stage": "baby_hunter",
            "category": b.get("category") or "Unknown",
            "channel_id": cid,
            "channel_name": b.get("channel_name") or "",
            "title": b.get("top_video_title") or "",
            "published_date": str(b.get("created_at") or "")[:10],
            "views": int(_num(b.get("top_video_views"))),
            "views_per_day": round(_num(b.get("views_per_day")), 1),
            "multiplier": 0.0,
            "status": "baby_breakout",
            "channel_subs": int(_num(b.get("subs"))),
            "channel_age_days": int(_num(b.get("age_days"))),
        }

    return list(candidates.values())


def process_snapshot(
    data: dict[str, Any],
    ledger_path: str | Path,
    today: date | None = None,
    early: dict[str, Any] | None = None,
    baby: dict[str, Any] | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Classify snapshot signals as new / updated / previously_shown with provenance.

    Running twice on identical data produces 0 new signals and 0 updated signals.
    """
    now_str = str(today or date.today())
    lpath = Path(ledger_path)
    ledger, warnings = _load_ledger(lpath)
    items: dict[str, dict[str, Any]] = ledger["items"]
    seen_channels: dict[str, dict[str, Any]] = ledger["channels"]

    # Track full category universe in data.json for coverage auditing
    all_categories = {
        (v.get("category") or "Unknown")
        for v in (data.get("videos") or [])
        if v.get("language") == "English" and (v.get("duration") or 0) >= 480
    }
    fresh_by_cat = Counter(
        (v.get("category") or "Unknown")
        for v in (data.get("videos") or [])
        if v.get("language") == "English"
        and (v.get("duration") or 0) >= 480
        and v.get("age_days") is not None
        and 1 <= int(v["age_days"]) <= 14
    )

    candidates = _extract_candidates(data, early=early, baby=baby)
    new_signals: list[dict[str, Any]] = []
    updated_signals: list[dict[str, Any]] = []
    previously_shown: list[dict[str, Any]] = []
    first_hit_channels: list[dict[str, Any]] = []
    new_channel_ids_this_run: set[str] = set()

    cat_stats: dict[str, dict[str, int]] = {
        c: {
            "fresh_14d": fresh_by_cat.get(c, 0),
            "candidates": 0,
            "new": 0,
            "updated": 0,
            "previously_shown": 0,
            "first_hit_channels": 0,
        }
        for c in sorted(all_categories | {cand["category"] for cand in candidates})
    }

    for cand in candidates:
        skey = cand["signal_key"]
        cid = cand.get("channel_id") or ""
        cat = cand["category"]
        cat_stats[cat]["candidates"] += 1

        prev = items.get(skey)
        is_first_hit = bool(cid) and (cid not in seen_channels or cid in new_channel_ids_this_run)

        if prev is None:
            seen_state = STATE_NEW
            first_seen_date = now_str
            if cid and cid not in seen_channels:
                new_channel_ids_this_run.add(cid)
                seen_channels[cid] = {
                    "first_seen_date": now_str,
                    "last_seen_date": now_str,
                    "channel_name": cand.get("channel_name") or "",
                    "category": cat,
                    "first_signal_key": skey,
                }
                first_hit_channels.append(
                    {
                        "channel_id": cid,
                        "channel_name": cand.get("channel_name") or "",
                        "category": cat,
                        "first_seen_date": now_str,
                        "source_stage": cand["source_stage"],
                        "signal_key": skey,
                    }
                )
                cat_stats[cat]["first_hit_channels"] += 1
        elif _is_meaningful_update(prev, cand):
            seen_state = STATE_UPDATED
            first_seen_date = prev.get("first_seen_date") or now_str
        else:
            seen_state = STATE_PREVIOUSLY_SHOWN
            first_seen_date = prev.get("first_seen_date") or now_str

        if cid and cid in seen_channels:
            seen_channels[cid]["last_seen_date"] = now_str

        enriched = {
            **cand,
            "first_seen_date": first_seen_date,
            "last_seen_date": now_str,
            "seen_state": seen_state,
            "is_first_hit_channel": is_first_hit if seen_state == STATE_NEW else False,
            "provenance": {
                "source_stage": cand["source_stage"],
                "category": cat,
                "channel_id": cid,
                "published_date": cand["published_date"],
            },
        }
        items[skey] = {
            "first_seen_date": first_seen_date,
            "last_seen_date": now_str,
            "views": cand["views"],
            "multiplier": cand["multiplier"],
            "status": cand["status"],
            "category": cat,
            "channel_id": cid,
            "source_stage": cand["source_stage"],
        }

        cat_stats[cat][seen_state] += 1
        if seen_state == STATE_NEW:
            new_signals.append(enriched)
        elif seen_state == STATE_UPDATED:
            updated_signals.append(enriched)
        else:
            previously_shown.append(enriched)

    # Cap ledger size safely without dropping newest entries
    if len(items) > MAX_LEDGER_ITEMS:
        ordered = sorted(items.items(), key=lambda kv: kv[1].get("last_seen_date", ""), reverse=True)
        ledger["items"] = dict(ordered[:MAX_LEDGER_ITEMS])
    else:
        ledger["items"] = items
    ledger["channels"] = seen_channels
    ledger["runs"] = int(ledger.get("runs") or 0) + 1
    ledger["last_run_date"] = now_str

    if persist:
        _atomic_write_json(lpath, ledger)

    zero_coverage = [c for c, st in sorted(cat_stats.items()) if st["candidates"] == 0]
    total_new = len(new_signals)
    concentration_warnings = [
        {
            "category": c,
            "new_count": st["new"],
            "share": round(st["new"] / total_new, 3),
        }
        for c, st in sorted(cat_stats.items())
        if total_new >= 5 and (st["new"] / total_new) > CONCENTRATION_WARN_SHARE
    ]

    return {
        "date": now_str,
        "run_number": ledger["runs"],
        "api_calls": 0,
        "counts": {
            "total_candidates": len(candidates),
            "new": len(new_signals),
            "updated": len(updated_signals),
            "previously_shown": len(previously_shown),
            "first_hit_channels": len(first_hit_channels),
        },
        "new_signals": new_signals,
        "updated_signals": updated_signals,
        "previously_shown_signals": previously_shown,
        "first_hit_channels": first_hit_channels,
        "category_coverage": cat_stats,
        "zero_coverage_categories": zero_coverage,
        "concentration_warnings": concentration_warnings,
        "warnings": warnings,
    }
