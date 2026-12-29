#!/usr/bin/env python3
"""Parse logs/daily_update.log into scan_report.json for the NichePulse Scan Log UI."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import fetch
import reliability

BASE = Path(__file__).resolve().parent
LOG_PATH = BASE / "logs" / "daily_update.log"
OUT_PATH = BASE / "scan_report.json"

_TS_PREFIX_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})\]\s*(.*)$")
_RUN_START_RE = re.compile(r"=== Trend Radar Daily Update (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}) ===")
_DISC_RE = re.compile(r"evaluated (\d+) channels \| added (\d+) channels \(total: (\d+)\)")
_FETCH_RE = re.compile(r"(\d+)/(\d+) channels ok \| (\d+) videos \| ([\d.]+)s")
_PRED_OLD_RE = re.compile(
    r"Saved predicted_niches\.json: (\d+) pivot breakouts, (\d+) predicted niches, \d+ old-channel new breakouts, (\d+) baby channels"
)
_PRED_NEW_RE = re.compile(
    r"Saved predicted_niches\.json: \d+ verified recs, (\d+) pivot breakouts, (\d+) predicted niches, (\d+) baby_early_22lang"
)
_EXIT_RE = re.compile(r"END\s+(.+?)\s+\(exit=(-?\d+)\)")
_API_ERR_RE = re.compile(
    r"\[WARN\]\s+search\s+.*failed:|"
    r"HTTP\s+(?:400|401|403|429|5\d\d)\b|"
    r"quotaExceeded|invalidRegionCode|"
    r"All\s+.*API\s+keys\s+exhausted|"
    r"Gemini\s+.*(?:failed|error)",
    re.IGNORECASE,
)
_SYNC_LABEL_RE = re.compile(r"\bgit\s+(?:fetch|worktree|add|commit|push)\b|\(sync", re.IGNORECASE)
_SYNC_ERR_RE = re.compile(
    r"\[sync\]\s*(?:ERROR|WARN|Push rejected|sync failed|Cloud channels merge skipped|Failed)",
    re.IGNORECASE,
)


_SYNC_OK_RE = re.compile(
    r"\[sync\]\s*No data changes to push to origin/main\.|"
    r"END\s+git\s+push\s+\(sync[^)]*\)\s+\(exit=0\)",
    re.IGNORECASE,
)


def _finalize_run(cur: dict[str, Any]) -> dict[str, Any]:
    start_dt = cur.pop("_start_dt", None)
    last_dt = cur.pop("_last_dt", None)
    cur.pop("_disc_mode", None)
    sync_completed = cur.pop("_sync_completed", False)
    scan_completed = cur.pop("_scan_completed", False)
    sync_had_terminal_err = cur.pop("_sync_terminal_err", False)

    if start_dt and last_dt and last_dt >= start_dt:
        cycle_sec = round((last_dt - start_dt).total_seconds(), 1)
        cur["duration_sec"] = cycle_sec if cycle_sec > 0 else cur["fetch_duration_sec"]
    else:
        cur["duration_sec"] = cur["fetch_duration_sec"]

    if sync_had_terminal_err or (cur["sync_errors"] > 0 and not sync_completed):
        cur["sync_failed"] = True
    else:
        cur["sync_failed"] = False

    cur["scan_completed"] = bool(scan_completed)
    cur["sync_completed"] = bool(sync_completed)

    # Status rules:
    # - Hard error (sync failed or step non-zero exit) -> ERROR
    # - Scan or GitHub sync not yet completed -> RUNNING
    # - Completed with API/sync errors -> ERROR (only clean final success is OK)
    # - Completed cleanly (scan_completed + sync_completed + 0 errors) -> OK
    if cur["sync_failed"] or cur["step_errors"]:
        cur["status"] = "ERROR"
    elif not (scan_completed and sync_completed):
        cur["status"] = "RUNNING"
    elif cur["api_errors"] > 0 or cur["sync_errors"] > 0:
        cur["status"] = "ERROR"
    else:
        cur["status"] = "OK"
    return cur


def parse_daily_update_log(log_text: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Parse daily_update.log text into structured run summaries (fast+wide combined, full duration, API/sync errors)."""
    now_dt = now or datetime.now()
    lines = (log_text or "").splitlines()
    runs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    for line in lines:
        m_start = _RUN_START_RE.search(line)
        if m_start:
            if cur:
                runs.append(_finalize_run(cur))
            ts = m_start.group(1)
            try:
                start_dt = datetime.fromisoformat(ts)
            except Exception:
                start_dt = None
            cur = {
                "timestamp": ts,
                "date": ts[:10],
                "time": ts[11:16],
                "evaluated": 0,
                "added": 0,
                "fast_evaluated": 0,
                "fast_added": 0,
                "wide_evaluated": 0,
                "wide_added": 0,
                "total_channels": 0,
                "total_videos": 0,
                "duration_sec": 0.0,
                "fetch_duration_sec": 0.0,
                "baby_count": None,
                "pivot_count": None,
                "api_errors": 0,
                "api_error_samples": [],
                "sync_errors": 0,
                "sync_error_samples": [],
                "sync_failed": False,
                "step_errors": [],
                "status": "OK",
                "_start_dt": start_dt,
                "_last_dt": start_dt,
                "_disc_mode": "wide",
                "_scan_completed": False,
                "_sync_completed": False,
                "_sync_terminal_err": False,
            }
            continue
        if not cur:
            continue

        m_ts = _TS_PREFIX_RE.match(line)
        if m_ts:
            try:
                ev_dt = datetime.fromisoformat(m_ts.group(1))
                if cur["_last_dt"] is None or ev_dt >= cur["_last_dt"]:
                    cur["_last_dt"] = ev_dt
            except Exception:
                pass

        if "START discover.py" in line:
            cur["_disc_mode"] = "fast" if "fast" in line.lower() else "wide"
            continue

        m_disc = _DISC_RE.search(line)
        if m_disc:
            ev_n = int(m_disc.group(1))
            add_n = int(m_disc.group(2))
            tot_n = int(m_disc.group(3))
            cur["evaluated"] += ev_n
            cur["added"] += add_n
            cur["total_channels"] = max(cur["total_channels"], tot_n)
            if cur["_disc_mode"] == "fast":
                cur["fast_evaluated"] += ev_n
                cur["fast_added"] += add_n
            else:
                cur["wide_evaluated"] += ev_n
                cur["wide_added"] += add_n
            continue

        m_fetch = _FETCH_RE.search(line)
        if m_fetch:
            cur["total_channels"] = max(cur["total_channels"], int(m_fetch.group(2)))
            cur["total_videos"] = int(m_fetch.group(3))
            cur["fetch_duration_sec"] = round(float(m_fetch.group(4)), 1)
            cur["_scan_completed"] = True
            continue

        m_pred = _PRED_OLD_RE.search(line) or _PRED_NEW_RE.search(line)
        if m_pred:
            cur["pivot_count"] = int(m_pred.group(1))
            cur["baby_count"] = int(m_pred.group(3))
            continue

        if _API_ERR_RE.search(line):
            cur["api_errors"] += 1
            if len(cur["api_error_samples"]) < 5:
                cur["api_error_samples"].append(line.strip()[:180])
            continue

        if _SYNC_ERR_RE.search(line):
            cur["sync_errors"] += 1
            if len(cur["sync_error_samples"]) < 5:
                cur["sync_error_samples"].append(line.strip()[:180])
            if re.search(r"\[sync\]\s*ERROR|sync failed after", line, re.IGNORECASE):
                cur["_sync_terminal_err"] = True
            continue

        if _SYNC_OK_RE.search(line):
            cur["_sync_completed"] = True
            cur["_sync_terminal_err"] = False
            continue

        m_exit = _EXIT_RE.search(line)
        if m_exit:
            step_label = m_exit.group(1).strip()
            rc = int(m_exit.group(2))
            is_sync_step = bool(_SYNC_LABEL_RE.search(step_label))
            if rc != 0:
                if is_sync_step:
                    cur["sync_errors"] += 1
                    if len(cur["sync_error_samples"]) < 5:
                        cur["sync_error_samples"].append(f"{step_label} (exit={rc})")
                else:
                    if len(cur["step_errors"]) < 10:
                        cur["step_errors"].append(f"{step_label} (exit={rc})")
            elif "fetch.py" in step_label.lower() or "scan_report_gen.py" in step_label.lower():
                cur["_scan_completed"] = True
            continue

    if cur:
        runs.append(_finalize_run(cur))

    runs.reverse()
    today = now_dt.strftime("%Y-%m-%d")
    today_runs = [r for r in runs if r["date"] == today]
    today_added = sum(r["added"] for r in today_runs)
    today_api_errors = sum(r["api_errors"] for r in today_runs)
    today_sync_errors = sum(r["sync_errors"] for r in today_runs)
    today_step_errors = sum(len(r["step_errors"]) for r in today_runs)

    next_run = ""
    if runs:
        try:
            last_dt = datetime.fromisoformat(runs[0]["timestamp"])
            next_run = (last_dt + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass

    return {
        "updated_at": now_dt.isoformat(timespec="seconds"),
        "algorithm_version": reliability.ALGORITHM_VERSION,
        "next_scheduled_run": next_run,
        "today_date": today,
        "today_runs": len(today_runs),
        "today_added_channels": today_added,
        "today_api_errors": today_api_errors,
        "today_sync_errors": today_sync_errors,
        "today_step_errors": today_step_errors,
        "runs": runs,
    }


def main() -> int:
    if not LOG_PATH.exists():
        OUT_PATH.write_text(
            json.dumps({"runs": [], "updated_at": datetime.now().isoformat(timespec="seconds")}, indent=2),
            encoding="utf-8",
        )
        return 0

    parsed = parse_daily_update_log(LOG_PATH.read_text(encoding="utf-8", errors="ignore"))
    all_runs = parsed["runs"]

    # Read actual --rotate and --max-subs from daily_update.py so admission rules never drift from live config
    rotate_n = 20
    days_n = 30
    max_subs_n = 250000
    min_dur_n = reliability.PRIMARY_LONG_FORM_MIN_SEC
    du_path = BASE / "daily_update.py"
    if du_path.exists():
        du_txt = du_path.read_text(encoding="utf-8", errors="ignore")
        m_rot = re.search(r'"--rotate",\s*"(\d+)"', du_txt)
        m_day = re.search(r'"--days",\s*"(\d+)"', du_txt)
        m_sub = re.search(r'"--max-subs",\s*"(\d+)"', du_txt)
        m_dur = re.search(r'"--min-duration",\s*"(\d+)"', du_txt)
        if m_rot:
            rotate_n = int(m_rot.group(1))
        if m_day:
            days_n = int(m_day.group(1))
        if m_sub:
            max_subs_n = int(m_sub.group(1))
        if m_dur:
            min_dur_n = int(m_dur.group(1))
    key_count = len(fetch.load_api_keys())

    out = {
        "updated_at": parsed["updated_at"],
        "algorithm_version": parsed["algorithm_version"],
        "next_scheduled_run": parsed["next_scheduled_run"],
        "today_date": parsed["today_date"],
        "today_runs": parsed["today_runs"],
        "today_added_channels": parsed["today_added_channels"],
        "today_api_errors": parsed["today_api_errors"],
        "today_sync_errors": parsed["today_sync_errors"],
        "today_step_errors": parsed["today_step_errors"],
        "configured_rotate_queries": rotate_n,
        "configured_api_keys_count": key_count,
        "admission_rules": [
            f"All 21+ Global Languages — Faceless long-form ({min_dur_n // 60}+ min / {min_dur_n}s+)",
            f"Published within last {days_n} days ({rotate_n} rotated queries / run across {key_count} configured API keys)",
            f"Channel size ≤ {max_subs_n:,} subscribers (catches Baby channels & Mid/Old Pivot breakouts)",
            "Breakout ratio ≥ 5.0x views per subscriber",
            "Strict Faceless-only (Gemini CONFIRMED required; TV, news, podcasts, vlogs, and AI errors excluded)",
        ],
        "runs": all_runs[:30],
    }
    reliability.atomic_write_json(OUT_PATH, out)
    print(
        f"Saved {OUT_PATH.name}: {len(all_runs)} runs "
        f"(today={parsed['today_runs']}, added_today=+{parsed['today_added_channels']}, "
        f"api_errors={parsed['today_api_errors']}, sync_errors={parsed['today_sync_errors']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
