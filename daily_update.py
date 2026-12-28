#!/usr/bin/env python3
"""Daily silent runner for Trend Radar discovery and data refresh."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR = BASE_DIR / "logs"
LOG_PATH = LOGS_DIR / "daily_update.log"
SYNC_WORKTREE_DIR = BASE_DIR / "locks" / "sync_wt"

HUNT_CATEGORIES = (
    "Micro-Niches,Finance & Business,True Crime,Disasters & Survival,AI Drama,AI Sci-Fi & Fantasy,"
    "Science & Space,Psychology & Behavior,Object & Brand Histories,Military & Geopolitics"
)


def resolve_python() -> str:
    """Resolve console python.exe even when invoked via pythonw.exe."""
    py_exe = Path(sys.executable).with_name("python.exe")
    return str(py_exe) if py_exe.exists() else sys.executable


def run_step(label: str, cmd: list[str], log_fh, cwd: Path | None = None) -> int:
    """Run one Trend Radar script without a popup console window and append output."""
    log_fh.write(f"\n[{datetime.now().isoformat(timespec='seconds')}] START {label}\n")
    log_fh.flush()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd or BASE_DIR),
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


def merge_cloud_channels_from_origin(log_fh) -> int:
    """Safely import any new channels discovered by GitHub Actions while PC was off (read-only git show; never touches code files)."""
    rc = run_step("git fetch origin main", ["git", "fetch", "origin", "main"], log_fh)
    if rc != 0:
        return 0
    proc = subprocess.run(
        ["git", "show", "origin/main:channels.json"],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return 0
    local_path = BASE_DIR / "channels.json"
    if not local_path.exists():
        return 0
    try:
        cloud_chs = json.loads(proc.stdout)
        local_chs = json.loads(local_path.read_text(encoding="utf-8"))
        if not isinstance(cloud_chs, list) or not isinstance(local_chs, list):
            return 0
        seen_ids = {str(c.get("id") or c.get("channel_id") or "") for c in local_chs if isinstance(c, dict)}
        seen_ids.discard("")
        added = 0
        for c in cloud_chs:
            if not isinstance(c, dict):
                continue
            cid = str(c.get("id") or c.get("channel_id") or "")
            if cid and cid not in seen_ids:
                local_chs.append(c)
                seen_ids.add(cid)
                added += 1
        if added > 0:
            tmp_path = local_path.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(local_chs, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp_path.replace(local_path)
            log_fh.write(f"[sync] Merged {added} cloud-discovered channels from origin/main into local channels.json\n")
            log_fh.flush()
        return added
    except Exception as exc:
        log_fh.write(f"[sync] Cloud channels merge skipped: {exc}\n")
        log_fh.flush()
        return 0


def sync_data_to_github(sync_files: list[str], log_fh) -> int:
    """Push ONLY data JSON files via an isolated detached worktree off origin/main.
    Never touches, stashes, or conflicts with local code files or uncommitted edits."""
    if not sync_files:
        return 0
    (BASE_DIR / "locks").mkdir(exist_ok=True)
    # Clean up any leftover worktree from an interrupted previous run
    subprocess.run(
        ["git", "worktree", "remove", "--force", str(SYNC_WORKTREE_DIR)],
        cwd=str(BASE_DIR),
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if SYNC_WORKTREE_DIR.exists():
        shutil.rmtree(SYNC_WORKTREE_DIR, ignore_errors=True)
    subprocess.run(
        ["git", "worktree", "prune"],
        cwd=str(BASE_DIR),
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    try:
        if run_step("git fetch origin main (sync)", ["git", "fetch", "origin", "main"], log_fh) != 0:
            return 1
        if run_step(
            "git worktree add (sync)",
            ["git", "worktree", "add", "--detach", str(SYNC_WORKTREE_DIR), "origin/main"],
            log_fh,
        ) != 0:
            return 1

        copied: list[str] = []
        for rel in sync_files:
            src = BASE_DIR / rel
            if src.exists():
                dst = SYNC_WORKTREE_DIR / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied.append(rel)

        if not copied:
            return 0

        if run_step("git add (sync)", ["git", "add", "--", *copied], log_fh, cwd=SYNC_WORKTREE_DIR) != 0:
            return 1

        diff_rc = subprocess.run(
            ["git", "diff", "--cached", "--quiet"],
            cwd=str(SYNC_WORKTREE_DIR),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).returncode
        if diff_rc == 0:
            log_fh.write("[sync] No data changes to push to origin/main.\n")
            log_fh.flush()
            return 0

        if run_step(
            "git commit (sync)",
            ["git", "commit", "-m", "chore: local Trend Radar sync & monetization verify [skip ci]"],
            log_fh,
            cwd=SYNC_WORKTREE_DIR,
        ) != 0:
            return 1

        push_rc = run_step(
            "git push (sync)",
            ["git", "push", "origin", "HEAD:main"],
            log_fh,
            cwd=SYNC_WORKTREE_DIR,
        )
        if push_rc != 0:
            # Rare race condition: cloud pushed during this few-second window -> rebase data commit onto new origin/main keeping local data (-X theirs in rebase)
            run_step("git fetch retry (sync)", ["git", "fetch", "origin", "main"], log_fh, cwd=SYNC_WORKTREE_DIR)
            run_step("git rebase retry (sync)", ["git", "rebase", "-X", "theirs", "origin/main"], log_fh, cwd=SYNC_WORKTREE_DIR)
            push_rc = run_step("git push retry (sync)", ["git", "push", "origin", "HEAD:main"], log_fh, cwd=SYNC_WORKTREE_DIR)
        if push_rc == 0:
            subprocess.run(
                ["git", "fetch", "origin", "main"],
                cwd=str(BASE_DIR),
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return push_rc
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(SYNC_WORKTREE_DIR)],
            cwd=str(BASE_DIR),
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if SYNC_WORKTREE_DIR.exists():
            shutil.rmtree(SYNC_WORKTREE_DIR, ignore_errors=True)
        subprocess.run(
            ["git", "worktree", "prune"],
            cwd=str(BASE_DIR),
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )


def main() -> int:
    LOGS_DIR.mkdir(exist_ok=True)
    py_exe = resolve_python()
    with open(LOG_PATH, "a", encoding="utf-8") as log_fh:
        log_fh.write(f"\n=== Trend Radar Daily Update {datetime.now().isoformat(timespec='seconds')} ===\n")
        # Safely import any channels discovered by GitHub Actions while PC was off (read-only git show; never touches code files)
        merge_cloud_channels_from_origin(log_fh)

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
            sync_data_to_github(sync_files, log_fh)
    return fetch_rc


if __name__ == "__main__":
    raise SystemExit(main())
