#!/usr/bin/env python3
"""Parse logs/daily_update.log into scan_report.json for the NichePulse Scan Log UI."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import fetch
import reliability

BASE = Path(__file__).resolve().parent
LOG_PATH = BASE / "logs" / "daily_update.log"
OUT_PATH = BASE / "scan_report.json"


def main() -> int:
    if not LOG_PATH.exists():
        OUT_PATH.write_text(json.dumps({"runs": [], "updated_at": datetime.now().isoformat(timespec="seconds")}, indent=2), encoding="utf-8")
        return 0

    lines = LOG_PATH.read_text(encoding="utf-8", errors="ignore").splitlines()
    runs = []
    cur = None

    for line in lines:
        m_start = re.search(r"=== Trend Radar Daily Update (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}) ===", line)
        if m_start:
            if cur:
                runs.append(cur)
            ts = m_start.group(1)
            cur = {
                "timestamp": ts,
                "date": ts[:10],
                "time": ts[11:16],
                "evaluated": 0,
                "added": 0,
                "total_channels": 0,
                "total_videos": 0,
                "duration_sec": 0.0,
                "baby_count": None,
                "pivot_count": None,
                "status": "OK",
            }
            continue
        if not cur:
            continue

        m_disc = re.search(r"evaluated (\d+) channels \| added (\d+) channels \(total: (\d+)\)", line)
        if m_disc:
            cur["evaluated"] = int(m_disc.group(1))
            cur["added"] = int(m_disc.group(2))
            cur["total_channels"] = int(m_disc.group(3))
            continue

        m_fetch = re.search(r"(\d+)/(\d+) channels ok \| (\d+) videos \| ([\d.]+)s", line)
        if m_fetch:
            cur["total_channels"] = int(m_fetch.group(2))
            cur["total_videos"] = int(m_fetch.group(3))
            cur["duration_sec"] = round(float(m_fetch.group(4)), 1)
            continue

        m_pred = re.search(r"Saved predicted_niches\.json: (\d+) pivot breakouts, (\d+) predicted niches, \d+ old-channel new breakouts, (\d+) baby channels", line)
        if m_pred:
            cur["pivot_count"] = int(m_pred.group(1))
            cur["baby_count"] = int(m_pred.group(3))
            continue

        if "(exit=" in line and "(exit=0)" not in line:
            cur["status"] = "WARN"

    if cur:
        runs.append(cur)

    runs.reverse()
    today = datetime.now().strftime("%Y-%m-%d")
    today_runs = [r for r in runs if r["date"] == today]
    today_added = sum(r["added"] for r in today_runs)

    next_run = ""
    if runs:
        try:
            last_dt = datetime.fromisoformat(runs[0]["timestamp"])
            next_run = (last_dt + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass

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
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "algorithm_version": reliability.ALGORITHM_VERSION,
        "next_scheduled_run": next_run,
        "today_date": today,
        "today_runs": len(today_runs),
        "today_added_channels": today_added,
        "configured_rotate_queries": rotate_n,
        "configured_api_keys_count": key_count,
        "admission_rules": [
            f"All 21+ Global Languages — Faceless long-form ({min_dur_n // 60}+ min / {min_dur_n}s+)",
            f"Published within last {days_n} days ({rotate_n} rotated queries / run across {key_count} configured API keys)",
            f"Channel size ≤ {max_subs_n:,} subscribers (catches Baby channels & Mid/Old Pivot breakouts)",
            "Breakout ratio ≥ 5.0x views per subscriber",
            "Strict Faceless-only (Gemini CONFIRMED required; TV, news, podcasts, vlogs, and AI errors excluded)",
        ],
        "runs": runs[:30],
    }
    reliability.atomic_write_json(OUT_PATH, out)
    print(f"Saved {OUT_PATH.name}: {len(runs)} runs (today={len(today_runs)}, added_today=+{today_added})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
