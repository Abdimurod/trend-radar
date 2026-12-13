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
    "Micro-Niches,Finance & Business,True Crime & Disasters,"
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
        run_step("git pull", ["git", "pull", "--rebase", "--autostash", "origin", "main"], log_fh)

        # Avoid double-burning Search API quota if GitHub Actions already ran today
        last_bot = subprocess.run(
            ["git", "log", "-n", "1", "--author=github-actions", "--format=%cs"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        today_utc = subprocess.run(
            [py_exe, "-c", "from datetime import datetime, timezone; print(datetime.now(timezone.utc).strftime('%Y-%m-%d'))"],
            capture_output=True,
            text=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()

        if last_bot.stdout.strip() == today_utc:
            log_fh.write(f"[INFO] GitHub Actions already ran today ({today_utc}); skipping discover.py.\n")
        else:
            run_step(
                "discover.py",
                [
                    py_exe,
                    str(BASE_DIR / "discover.py"),
                    "--rotate",
                    "15",
                    "--days",
                    "30",
                    "--max-subs",
                    "25000",
                    "--max-channel-age-days",
                    "180",
                    "--min-views-per-sub",
                    "5.0",
                    "--max-seed-views",
                    "700000",
                    "--min-duration",
                    "600",
                ],
                log_fh,
            )

        fetch_rc = run_step("fetch.py", [py_exe, str(BASE_DIR / "fetch.py")], log_fh)
        if fetch_rc == 0:
            run_step(
                "git add",
                ["git", "add", "channels.json", "data.json", "monetization_cache.json", "rotation_state.json"],
                log_fh,
            )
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
