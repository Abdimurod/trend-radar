"""Stage 1: Candidate provenance, category coverage, real first-hit channels,
and baseline-aware new/updated/previously-shown signal tracking.

Zero external API calls. Operates purely on local Trend Radar snapshots.
Never modifies main data.json or live logs; writes only to the specified ledger path.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

STATE_BASELINE = "baseline"
STATE_NEW = "new"
STATE_UPDATED = "updated"
STATE_PREVIOUSLY_SHOWN = "previously_shown"

MEANINGFUL_VIEW_DELTA_ABS = 1000
MEANINGFUL_VIEW_DELTA_PCT = 0.25
MEANINGFUL_MULT_DELTA = 0.5
CONCENTRATION_WARN_SHARE = 0.30
MAX_LEDGER_ITEMS = 50000
MAX_PROVENANCE_RUNS = 30
FIRST_HIT_MAX_EXISTING_LONG_VIDS = 4  # >=5 long videos = established channel
FIRST_HIT_MAX_CHANNEL_AGE_DAYS = 180


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _fresh_ledger() -> dict[str, Any]:
    return {"version": 2, "initialized": False, "items": {}, "channels": {}, "runs": 0}


def _load_ledger(path: Path) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    if not path.exists():
        return _fresh_ledger(), warnings
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        warnings.append(f"Corrupt ledger JSON ignored safely: {type(exc).__name__}: {exc}")
        return _fresh_ledger(), warnings

    if not isinstance(raw, dict):
        warnings.append(f"Corrupt ledger root ({type(raw).__name__}) ignored safely")
        return _fresh_ledger(), warnings

    items = raw.get("items")
    if not isinstance(items, dict):
        warnings.append(f"Corrupt ledger 'items' ({type(items).__name__}) reset safely")
        items = {}
    else:
        bad_items = [k for k, v in items.items() if not isinstance(v, dict)]
        if bad_items:
            warnings.append(f"Removed {len(bad_items)} non-dict entries from ledger 'items'")
            items = {k: v for k, v in items.items() if isinstance(v, dict)}

    channels = raw.get("channels")
    if not isinstance(channels, dict):
        warnings.append(f"Corrupt ledger 'channels' ({type(channels).__name__}) reset safely")
        channels = {}
    else:
        bad_ch = [k for k, v in channels.items() if not isinstance(v, dict)]
        if bad_ch:
            warnings.append(f"Removed {len(bad_ch)} non-dict entries from ledger 'channels'")
            channels = {k: v for k, v in channels.items() if isinstance(v, dict)}

    runs_val = raw.get("runs")
    if not isinstance(runs_val, int) or isinstance(runs_val, bool) or runs_val < 0:
        if runs_val is not None:
            warnings.append(f"Corrupt ledger 'runs' ({type(runs_val).__name__}) reset to 0")
        runs_val = 0

    initialized = bool(raw.get("initialized")) if isinstance(raw.get("initialized"), bool) else (runs_val > 0 and bool(items))

    return {
        "version": 2,
        "initialized": initialized,
        "items": items,
        "channels": channels,
        "runs": runs_val,
        "last_run_date": str(raw.get("last_run_date") or ""),
    }, warnings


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


def _build_channel_history(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for v in data.get("videos") or []:
        cid = v.get("channel_id")
        if not cid:
            continue
        st = stats.setdefault(cid, {"long_videos": 0, "total_videos": 0, "has_older_gt_14d": False})
        st["total_videos"] += 1
        if (v.get("duration") or 0) >= 480:
            st["long_videos"] += 1
        age = v.get("age_days")
        if age is not None and int(age) > 14:
            st["has_older_gt_14d"] = True
    return stats


def _extract_candidates(
    data: dict[str, Any],
    early: dict[str, Any] | None = None,
    baby: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}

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
            "source_query": str(v.get("source_query") or ""),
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
                "source_query": str(e.get("source_query") or ""),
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

    for b in (baby or {}).get("channels") or []:
        cid = b.get("channel_id")
        if not cid:
            continue
        key = f"baby:{cid}"
        candidates[key] = {
            "signal_key": key,
            "id": cid,
            "source_stage": "baby_hunter",
            "source_query": str(b.get("source_query") or ""),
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


def _assess_first_hit_channel(
    cand: dict[str, Any],
    seen_channels: dict[str, dict[str, Any]],
    ch_history: dict[str, dict[str, Any]],
) -> tuple[bool, str]:
    cid = cand.get("channel_id") or ""
    if not cid:
        return False, "missing_channel_id"
    if cid in seen_channels:
        return False, "already_in_ledger"
    hist = ch_history.get(cid)
    if not hist or int(hist.get("total_videos") or 0) == 0:
        return False, "unknown_channel_history"
    if hist.get("has_older_gt_14d"):
        return False, "has_older_videos_gt_14d"
    if int(hist.get("long_videos") or 0) > FIRST_HIT_MAX_EXISTING_LONG_VIDS:
        return False, "established_5plus_long_videos"
    raw_age = cand.get("channel_age_days")
    if raw_age is None or int(raw_age) <= 0:
        return False, "unknown_channel_age"
    if int(raw_age) > FIRST_HIT_MAX_CHANNEL_AGE_DAYS:
        return False, "old_channel_gt_180d"
    return True, "true_first_hit"


def process_snapshot(
    data: dict[str, Any],
    ledger_path: str | Path,
    today: date | None = None,
    early: dict[str, Any] | None = None,
    baby: dict[str, Any] | None = None,
    persist: bool = True,
    seed_baseline: bool = True,
) -> dict[str, Any]:
    """Classify snapshot signals as baseline / new / updated / previously_shown.

    - On an uninitialized ledger (first run), seed_baseline=True marks all existing
      signals/channels as 'baseline' so 0 existing videos are falsely flagged 'new'.
    - Subsequent runs flag genuinely new videos as 'new', meaningful jumps as 'updated',
      and unchanged signals as 'previously_shown'.
    - Only young, unestablished channels (<5 long videos, no >14d videos, <=180d age)
      qualify as true first_hit_channels.
    """
    now_str = str(today or date.today())
    lpath = Path(ledger_path)
    ledger, warnings = _load_ledger(lpath)
    items: dict[str, dict[str, Any]] = ledger["items"]
    seen_channels: dict[str, dict[str, Any]] = ledger["channels"]
    seeding_now = (not ledger["initialized"]) and seed_baseline

    ch_history = _build_channel_history(data)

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
    baseline_signals: list[dict[str, Any]] = []
    new_signals: list[dict[str, Any]] = []
    updated_signals: list[dict[str, Any]] = []
    previously_shown: list[dict[str, Any]] = []
    first_hit_channels: list[dict[str, Any]] = []
    new_channel_ids_this_run: set[str] = set()

    cat_stats: dict[str, dict[str, int]] = {
        c: {
            "fresh_14d": fresh_by_cat.get(c, 0),
            "candidates": 0,
            "baseline": 0,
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
        is_first_hit = False
        first_hit_reason = "not_new"

        if prev is None and seeding_now:
            seen_state = STATE_BASELINE
            first_seen_date = now_str
            first_hit_reason = "baseline_seed"
            if cid and cid not in seen_channels:
                seen_channels[cid] = {
                    "first_seen_date": now_str,
                    "last_seen_date": now_str,
                    "channel_name": cand.get("channel_name") or "",
                    "category": cat,
                    "is_baseline": True,
                    "first_signal_key": skey,
                }
        elif prev is None:
            seen_state = STATE_NEW
            first_seen_date = now_str
            is_first_hit, first_hit_reason = _assess_first_hit_channel(cand, seen_channels, ch_history)
            if cid and cid not in seen_channels:
                seen_channels[cid] = {
                    "first_seen_date": now_str,
                    "last_seen_date": now_str,
                    "channel_name": cand.get("channel_name") or "",
                    "category": cat,
                    "is_baseline": False,
                    "is_first_hit": is_first_hit,
                    "first_hit_reason": first_hit_reason,
                    "first_signal_key": skey,
                }
                if is_first_hit:
                    new_channel_ids_this_run.add(cid)
                    first_hit_channels.append(
                        {
                            "channel_id": cid,
                            "channel_name": cand.get("channel_name") or "",
                            "category": cat,
                            "first_seen_date": now_str,
                            "source_stage": cand["source_stage"],
                            "source_query": cand.get("source_query") or "",
                            "signal_key": skey,
                            "existing_long_videos": int((ch_history.get(cid) or {}).get("long_videos") or 0),
                            "channel_age_days": int(cand.get("channel_age_days") or 0),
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
            "is_first_hit_channel": is_first_hit,
            "first_hit_reason": first_hit_reason,
            "provenance": {
                "source_stage": cand["source_stage"],
                "source_query": cand.get("source_query") or "",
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
            "source_query": cand.get("source_query") or "",
            "is_baseline": seen_state == STATE_BASELINE,
        }

        cat_stats[cat][seen_state] += 1
        if seen_state == STATE_BASELINE:
            baseline_signals.append(enriched)
        elif seen_state == STATE_NEW:
            new_signals.append(enriched)
        elif seen_state == STATE_UPDATED:
            updated_signals.append(enriched)
        else:
            previously_shown.append(enriched)

    if len(items) > MAX_LEDGER_ITEMS:
        ordered = sorted(items.items(), key=lambda kv: kv[1].get("last_seen_date", ""), reverse=True)
        ledger["items"] = dict(ordered[:MAX_LEDGER_ITEMS])
    else:
        ledger["items"] = items
    ledger["channels"] = seen_channels
    ledger["runs"] = int(ledger.get("runs") or 0) + 1
    ledger["last_run_date"] = now_str
    ledger["initialized"] = True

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
        "baseline_seeded_this_run": seeding_now,
        "api_calls": 0,
        "counts": {
            "total_candidates": len(candidates),
            "baseline": len(baseline_signals),
            "new": len(new_signals),
            "updated": len(updated_signals),
            "previously_shown": len(previously_shown),
            "first_hit_channels": len(first_hit_channels),
        },
        "baseline_signals": baseline_signals,
        "new_signals": new_signals,
        "updated_signals": updated_signals,
        "previously_shown_signals": previously_shown,
        "first_hit_channels": first_hit_channels,
        "category_coverage": cat_stats,
        "zero_coverage_categories": zero_coverage,
        "concentration_warnings": concentration_warnings,
        "warnings": warnings,
    }


def record_discover_provenance(path: str | Path, run_summary: dict[str, Any]) -> dict[str, Any]:
    """Persist discover.py query coverage, source_query lineage, and drop-off reasons.

    Zero external API calls. Safely recovers from corrupt existing JSON.
    """
    p = Path(path)
    existing: dict[str, Any] = {"version": 1, "runs": []}
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("runs"), list):
                existing = raw
        except Exception:
            existing = {"version": 1, "runs": []}

    existing["runs"].append(run_summary)
    existing["runs"] = existing["runs"][-MAX_PROVENANCE_RUNS:]
    existing["latest"] = run_summary
    _atomic_write_json(p, existing)
    return existing


def main(base_dir: str | Path | None = None) -> int:
    """CLI entrypoint for daily_update.py (0 API calls)."""
    base = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    data_p = base / "data.json"
    if not data_p.exists():
        print("signal_provenance skipped: data.json not found")
        return 0
    data = json.loads(data_p.read_text(encoding="utf-8"))
    early_p = base / "early_radar.json"
    baby_p = base / "baby_breakouts.json"
    early = json.loads(early_p.read_text(encoding="utf-8")) if early_p.exists() else None
    baby = json.loads(baby_p.read_text(encoding="utf-8")) if baby_p.exists() else None
    ledger_p = base / "logs" / "signal_ledger.json"
    result = process_snapshot(data, ledger_p, early=early, baby=baby, persist=True)
    summary = {
        "date": result["date"],
        "run_number": result["run_number"],
        "baseline_seeded_this_run": result["baseline_seeded_this_run"],
        "api_calls": 0,
        "counts": result["counts"],
        "zero_coverage_categories": result["zero_coverage_categories"],
        "concentration_warnings": result["concentration_warnings"],
        "warnings": result["warnings"],
        "first_hit_channels": result["first_hit_channels"][:25],
        "new_signals_preview": result["new_signals"][:25],
        "updated_signals_preview": result["updated_signals"][:25],
        "category_coverage": result["category_coverage"],
    }
    _atomic_write_json(base / "signal_provenance_summary.json", summary)
    c = result["counts"]
    print(
        f"Signal provenance saved: baseline={c['baseline']} | new={c['new']} | "
        f"updated={c['updated']} | previously_shown={c['previously_shown']} | "
        f"first_hit={c['first_hit_channels']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
