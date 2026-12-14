#!/usr/bin/env python3
"""Parse logs/daily_update.log into scan_report.json for the NichePulse Scan Log UI."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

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

    out = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "next_scheduled_run": next_run,
        "today_date": today,
        "today_runs": len(today_runs),
        "today_added_channels": today_added,
        "admission_rules": [
            "All 21+ Global Languages — Faceless long-form (8+ min / 480s+)",
            "Published within last 30 days (120 rotated queries / 2h across 10 API keys)",
            "Channel size ≤ 250,000 subscribers (catches both Baby channels & Mid/Old Pivot breakouts)",
            "Breakout ratio ≥ 5.0x views per subscriber",
            "Strict Faceless-only (TV, news, podcasts, vlogs, gaming blocked)",
        ],
        "runs": runs[:30],
    }
    OUT_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {OUT_PATH.name}: {len(runs)} runs (today={len(today_runs)}, added_today=+{today_added})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
