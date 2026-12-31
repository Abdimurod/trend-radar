#!/usr/bin/env python3
"""Independent source audit script for Trend Radar data.json."""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "data.json"
MIN_DURATION_SEC = 60
MAX_MATH_DIFF = 0.05
MAX_LIVE_DRIFT = 0.05


def fetch_live_video(url: str) -> dict[str, Any]:
    """Fetch live metadata for one video via yt-dlp."""
    cmd = ["yt-dlp", "--dump-json", "--no-download", "--no-warnings", url]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        err = (proc.stderr or f"exit {proc.returncode}").strip()
        raise RuntimeError(err.splitlines()[-1] if err else "yt-dlp failed")
    return json.loads(proc.stdout.splitlines()[0])


def pick_sample(videos: list[dict[str, Any]], sample_size: int) -> list[dict[str, Any]]:
    """Select top outliers preferring distinct channels."""
    ordered = sorted(videos, key=lambda v: (v.get("multiplier", 0), v.get("view_count", 0)), reverse=True)
    picked: list[dict[str, Any]] = []
    seen_channels: set[str] = set()
    for v in ordered:
        ch = v.get("channel_name", "")
        if ch not in seen_channels:
            picked.append(v)
            seen_channels.add(ch)
        if len(picked) >= sample_size:
            return picked
    for v in ordered:
        if v not in picked:
            picked.append(v)
        if len(picked) >= sample_size:
            break
    return picked


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit Trend Radar calculations and live YouTube numbers.")
    parser.add_argument("--sample", type=int, default=3, help="Number of top outlier videos to verify live.")
    args = parser.parse_args()

    if not DATA_PATH.exists():
        print(f"FAIL: {DATA_PATH} does not exist. Run fetch.py first.", file=sys.stderr)
        return 1

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    videos: list[dict[str, Any]] = data.get("videos", [])
    if not videos:
        print("FAIL: data.json contains 0 videos.", file=sys.stderr)
        return 1

    failures: list[str] = []

    # 1. Local integrity & math check across all videos
    by_channel: dict[str, list[int]] = defaultdict(list)
    for v in videos:
        dur = v.get("duration") or 0
        if dur < MIN_DURATION_SEC:
            failures.append(f"Short detected (<60s): {v.get('id')} ({dur}s)")
        ch_key = v.get("channel_id") or v.get("channel_handle") or v.get("channel_name", "")
        by_channel[ch_key].append(int(v.get("view_count", 0)))

    recomputed_medians = {
        ch: int(round(statistics.median(views))) for ch, views in by_channel.items() if views
    }

    for v in videos:
        ch_key = v.get("channel_id") or v.get("channel_handle") or v.get("channel_name", "")
        ch_label = v.get("channel_name", ch_key)
        med = recomputed_medians.get(ch_key, 0)
        expected_mult = round(int(v["view_count"]) / med, 2) if med > 0 else 0.0
        actual_mult = float(v.get("multiplier", 0.0))
        if abs(actual_mult - expected_mult) > MAX_MATH_DIFF:
            failures.append(
                f"Math mismatch on {v.get('id')} ({ch_label}): stored={actual_mult}x vs expected={expected_mult}x (median={med})"
            )

    local_status = "PASS" if not failures else "FAIL"
    print(f"[Local Audit] Videos checked: {len(videos)} | Channels: {len(recomputed_medians)} | Status: {local_status}")

    # 2. Live YouTube spot check
    sample = pick_sample(videos, args.sample)
    print(f"\n[Live Audit] Verifying top {len(sample)} outlier videos against live YouTube...")
    print("-" * 88)
    for v in sample:
        vid_id = v["id"]
        stored_views = int(v["view_count"])
        try:
            live = fetch_live_video(v["url"])
            live_views = int(live.get("view_count") or 0)
            live_dur = int(live.get("duration") or 0)
            drift = abs(live_views - stored_views) / max(live_views, 1)
            dur_ok = live_dur >= MIN_DURATION_SEC
            drift_ok = drift <= MAX_LIVE_DRIFT
            row_ok = dur_ok and drift_ok
            status = "PASS" if row_ok else "FAIL"
            print(
                f"  [{status}] {v['channel_name']:<20} | {vid_id} | stored={stored_views:>10,} | live={live_views:>10,} | drift={drift*100:4.2f}% | dur={live_dur}s"
            )
            if not dur_ok:
                failures.append(f"Live duration < 60s for {vid_id}: {live_dur}s")
            if not drift_ok:
                failures.append(
                    f"Live view drift > {MAX_LIVE_DRIFT*100:.0f}% for {vid_id}: stored={stored_views}, live={live_views}"
                )
        except Exception as exc:
            print(f"  [FAIL] {v['channel_name']:<20} | {vid_id} | error={exc}")
            failures.append(f"Live lookup failed for {vid_id}: {exc}")
    print("-" * 88)

    if failures:
        print("AUDIT FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("AUDIT PASSED: All duration, multiplier math, and live YouTube source checks succeeded.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
