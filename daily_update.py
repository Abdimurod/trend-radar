#!/usr/bin/env python3
"""Daily silent runner for Trend Radar discovery and data refresh."""

from __future__ import annotations

import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
LOG_PATH = LOGS_DIR / "daily_update.log"

HUNT_CATEGORIES = (
    "Micro-Niches,Finance & Business,True Crime,Disasters & Survival,AI Drama,AI Sci-Fi & Fantasy,"
    "Science & Space,Psychology & Behavior,Object & Brand Histories,Military & Geopolitics"
)


def resolve_python() -> str:
    """Resolve console python.exe even when invoked via pythonw.exe."""
    py_exe = Path(sys.executable).with_name("python.exe")
    return str(py_exe) if py_exe.exists() else sys.executable


def run_step(label: str, cmd: list[str], log_fh) -> int:
    """Run one Trend Radar script without a popup console window and append output."""
    log_fh.write(f"\n[{datetime.now().isoformat(timespec='seconds')}] START {label}\n")
    log_fh.flush()
    proc = subprocess.run(
        cmd,
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.stdout:
        log_fh.write(proc.stdout)
        if not proc.stdout.endswith("\n"):
            log_fh.write("\n")
    if proc.stderr:
        log_fh.write(proc.stderr)
        if not proc.stderr.endswith("\n"):
            log_fh.write("\n")
    log_fh.write(f"[{datetime.now().isoformat(timespec='seconds')}] END {label} (exit={proc.returncode})\n")
    log_fh.flush()
    return proc.returncode


def main() -> int:
    LOGS_DIR.mkdir(exist_ok=True)
    py_exe = resolve_python()
    with open(LOG_PATH, "a", encoding="utf-8") as log_fh:
        log_fh.write(f"\n=== Trend Radar Daily Update {datetime.now().isoformat(timespec='seconds')} ===\n")
        # Disabled destructive `git pull --rebase --autostash` because conflicts silently stashed local UI/code files.

        run_hour = datetime.now().hour
        # Fast lane (every ~4h on odd schedule hours: 1,5,9,13,17,21): same 16-query budget rotated round-robin across ALL 22 languages
        if run_hour in (1, 5, 9, 13, 17, 21):
            run_step(
                "discover.py (fast-7d)",
                [
                    py_exe,
                    str(BASE_DIR / "discover.py"),
                    "--query-file",
                    "query_bank.json",
                    "--rotation-file",
                    "fast_rotation_state.json",
                    "--rotate",
                    "16",
                    "--days",
                    "7",
                    "--max-subs",
                    "5000",
                    "--min-views-per-sub",
                    "5.0",
                    "--max-seed-views",
                    "1000000",
                    "--min-duration",
                    "480",
                    "--fresh-days",
                    "7",
                    "--fresh-min-views",
                    "15000",
                    "--fresh-min-vpd",
                    "5000",
                ],
                log_fh,
            )

        # Wide lane (60 x 12 runs/day = 720 >= 637 queries => full bank covered every 24h)
        run_step(
            "discover.py",
            [
                py_exe,
                str(BASE_DIR / "discover.py"),
                "--rotate",
                "60",
                "--days",
                "30",
                "--max-subs",
                "250000",
                "--min-views-per-sub",
                "5.0",
                "--max-seed-views",
                "1000000",
                "--min-duration",
                "480",
            ],
            log_fh,
        )

        fetch_rc = run_step("fetch.py", [py_exe, str(BASE_DIR / "fetch.py")], log_fh)
        run_step("baby_hunter.py", [py_exe, str(BASE_DIR / "baby_hunter.py")], log_fh)
        run_step("niche_predictor.py", [py_exe, str(BASE_DIR / "niche_predictor.py")], log_fh)
        run_step("early_radar_gen.py", [py_exe, str(BASE_DIR / "early_radar_gen.py")], log_fh)
        run_step("signal_provenance.py", [py_exe, str(BASE_DIR / "signal_provenance.py")], log_fh)
        run_step("stage3_signals.py", [py_exe, str(BASE_DIR / "stage3_signals.py")], log_fh)
        run_step("telegram_alerts.py", [py_exe, str(BASE_DIR / "telegram_alerts.py")], log_fh)
        run_step("tg_channel_watcher.py", [py_exe, str(BASE_DIR / "tg_channel_watcher.py")], log_fh)
        if datetime.now().hour in (13, 14):
            run_step("evergreen.py", [py_exe, str(BASE_DIR / "evergreen.py")], log_fh)
        run_step("scan_report_gen.py", [py_exe, str(BASE_DIR / "scan_report_gen.py")], log_fh)
        if fetch_rc == 0:
            sync_files = [
                f for f in (
                    "channels.json", "data.json", "monetization_cache.json",
                    "rotation_state.json", "fast_rotation_state.json", "query_bank.json", "fast_query_bank.json", "rejected_cache.json",
                    "baby_breakouts.json", "predicted_niches.json", "early_radar.json", "signal_provenance_summary.json", "stage3_signals.json", "evergreen_data.json", "scan_report.json",
                )
                if (BASE_DIR / f).exists()
            ]
            run_step("git add", ["git", "add", *sync_files], log_fh)
            diff_rc = subprocess.run(
                ["git", "diff", "--cached", "--quiet"],
                cwd=str(BASE_DIR),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).returncode
            if diff_rc != 0:
                run_step(
                    "git commit",
                    ["git", "commit", "-m", "chore: local Trend Radar sync & monetization verify [skip ci]"],
                    log_fh,
                )
                run_step("git push", ["git", "push", "origin", "main"], log_fh)
    return fetch_rc


if __name__ == "__main__":
    raise SystemExit(main())
