#!/usr/bin/env python3
"""Daily silent runner for Trend Radar discovery and data refresh."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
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


DEFAULT_SYNC_FILES = (
    "channels.json",
    "data.json",
    "monetization_cache.json",
    "rotation_state.json",
    "fast_rotation_state.json",
    "query_bank.json",
    "fast_query_bank.json",
    "rejected_cache.json",
    "baby_breakouts.json",
    "predicted_niches.json",
    "early_radar.json",
    "signal_provenance_summary.json",
    "stage3_signals.json",
    "evergreen_data.json",
    "scan_report.json",
)
DEFAULT_SYNC_COMMIT_MESSAGE = "chore: local Trend Radar sync & monetization verify [skip ci]"
CHANNEL_DICT_MERGE_FILES = {"monetization_cache.json", "rejected_cache.json"}
WRITEBACK_MERGED_FILES = {"channels.json", "monetization_cache.json", "rejected_cache.json"}


def _extract_channel_id(item: object) -> str:
    if not isinstance(item, dict):
        return ""
    return str(item.get("channel_id") or item.get("id") or "").strip()


def merge_channel_list_by_id(local_items: list, remote_items: list) -> tuple[list, int]:
    """Union two channel lists by channel_id/id, preserving channels discovered by both sides."""
    remote_by_id: dict[str, dict] = {}
    for item in remote_items:
        cid = _extract_channel_id(item)
        if cid and cid not in remote_by_id:
            remote_by_id[cid] = item

    merged: list = []
    seen_ids: set[str] = set()
    for item in local_items:
        cid = _extract_channel_id(item)
        if cid:
            if cid in seen_ids:
                continue
            remote_item = remote_by_id.get(cid)
            merged.append({**remote_item, **item} if remote_item is not None else item)
            seen_ids.add(cid)
        else:
            merged.append(item)

    added_from_remote = 0
    for item in remote_items:
        cid = _extract_channel_id(item)
        if cid and cid not in seen_ids:
            merged.append(item)
            seen_ids.add(cid)
            added_from_remote += 1

    return merged, added_from_remote


def _write_json_atomic(path: Path, data: object) -> None:
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


def merge_json_with_remote(
    rel: str,
    local_path: Path,
    remote_path: Path,
    dst_path: Path,
    log_fh,
) -> None:
    """Merge local JSON with the latest remote JSON by channel ID before staging."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    if not remote_path.exists():
        shutil.copy2(local_path, dst_path)
        return

    name = Path(rel).name
    if name == "channels.json":
        local_data = json.loads(local_path.read_text(encoding="utf-8"))
        remote_data = json.loads(remote_path.read_text(encoding="utf-8"))
        if not isinstance(local_data, list) or not isinstance(remote_data, list):
            raise ValueError("channels.json must be a JSON list on both local and remote")
        merged, added = merge_channel_list_by_id(local_data, remote_data)
        _write_json_atomic(dst_path, merged)
        if added > 0:
            log_fh.write(
                f"[sync] Merged {added} remote channel(s) into {rel} by channel_id (total={len(merged)})\n"
            )
            log_fh.flush()
        return

    if name in CHANNEL_DICT_MERGE_FILES:
        local_data = json.loads(local_path.read_text(encoding="utf-8"))
        remote_data = json.loads(remote_path.read_text(encoding="utf-8"))
        if not isinstance(local_data, dict) or not isinstance(remote_data, dict):
            raise ValueError(f"{rel} must be a JSON object on both local and remote")
        merged_dict = {**remote_data, **local_data}
        added = len(merged_dict) - len(local_data)
        _write_json_atomic(dst_path, merged_dict)
        if added > 0:
            log_fh.write(
                f"[sync] Merged {added} remote channel key(s) into {rel} (total={len(merged_dict)})\n"
            )
            log_fh.flush()
        return

    if name == "data.json":
        local_data = json.loads(local_path.read_text(encoding="utf-8"))
        remote_data = json.loads(remote_path.read_text(encoding="utf-8"))
        if (
            isinstance(local_data, dict)
            and isinstance(remote_data, dict)
            and isinstance(local_data.get("channels"), list)
            and isinstance(remote_data.get("channels"), list)
        ):
            local_cids = {_extract_channel_id(c) for c in local_data["channels"]}
            local_cids.discard("")
            merged_channels, added = merge_channel_list_by_id(local_data["channels"], remote_data["channels"])
            if added > 0:
                merged_data = dict(local_data)
                merged_data["channels"] = merged_channels
                merged_data["channel_count"] = len(merged_channels)
                if isinstance(local_data.get("videos"), list) and isinstance(remote_data.get("videos"), list):
                    added_cids = {
                        _extract_channel_id(c)
                        for c in remote_data["channels"]
                        if _extract_channel_id(c) and _extract_channel_id(c) not in local_cids
                    }
                    seen_vids = {
                        str(v.get("id") or "")
                        for v in local_data["videos"]
                        if isinstance(v, dict) and v.get("id")
                    }
                    merged_videos = list(local_data["videos"])
                    for v in remote_data["videos"]:
                        if not isinstance(v, dict):
                            continue
                        vid = str(v.get("id") or "")
                        vcid = str(v.get("channel_id") or "").strip()
                        if vcid in added_cids and (not vid or vid not in seen_vids):
                            merged_videos.append(v)
                            if vid:
                                seen_vids.add(vid)
                    merged_data["videos"] = merged_videos
                    merged_data["video_count"] = len(merged_videos)
                _write_json_atomic(dst_path, merged_data)
                log_fh.write(
                    f"[sync] Merged {added} remote channel(s) into {rel} by channel_id (total={len(merged_channels)})\n"
                )
                log_fh.flush()
                return
        shutil.copy2(local_path, dst_path)
        return

    if name == "baby_breakouts.json":
        local_data = json.loads(local_path.read_text(encoding="utf-8"))
        remote_data = json.loads(remote_path.read_text(encoding="utf-8"))
        if (
            isinstance(local_data, dict)
            and isinstance(remote_data, dict)
            and isinstance(local_data.get("channels"), list)
            and isinstance(remote_data.get("channels"), list)
        ):
            merged_channels, added = merge_channel_list_by_id(local_data["channels"], remote_data["channels"])
            if added > 0:
                merged_data = dict(local_data)
                merged_data["channels"] = merged_channels
                merged_data["count"] = len(merged_channels)
                _write_json_atomic(dst_path, merged_data)
                log_fh.write(
                    f"[sync] Merged {added} remote channel(s) into {rel} by channel_id (total={len(merged_channels)})\n"
                )
                log_fh.flush()
                return
        shutil.copy2(local_path, dst_path)
        return

    shutil.copy2(local_path, dst_path)


def sync_data_to_github(
    sync_files: list[str],
    log_fh,
    *,
    commit_message: str = DEFAULT_SYNC_COMMIT_MESSAGE,
    max_attempts: int = 4,
    base_dir: Path | None = None,
) -> int:
    """Push ONLY data JSON files via an isolated detached worktree off origin/main.
    Before every push and every retry, fetches the latest origin/main and merges remote JSON
    with local JSON by channel ID so channels discovered by both sides are preserved.
    Always rebuilds the sync commit onto fresh origin/main and never masks sync errors with exit=0."""
    if not sync_files:
        return 0
    if max_attempts < 1:
        max_attempts = 1

    repo_dir = base_dir or BASE_DIR
    sync_wt_dir = repo_dir / "locks" / "sync_wt"
    (repo_dir / "locks").mkdir(exist_ok=True)
    # Clean up any leftover worktree from an interrupted previous run
    subprocess.run(
        ["git", "worktree", "remove", "--force", str(sync_wt_dir)],
        cwd=str(repo_dir),
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if sync_wt_dir.exists():
        shutil.rmtree(sync_wt_dir, ignore_errors=True)
    subprocess.run(
        ["git", "worktree", "prune"],
        cwd=str(repo_dir),
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    try:
        worktree_created = False
        last_rc = 1
        for attempt in range(1, max_attempts + 1):
            fetch_rc = run_step(
                f"git fetch origin main (sync attempt {attempt}/{max_attempts})",
                ["git", "fetch", "origin", "main"],
                log_fh,
                cwd=repo_dir,
            )
            if fetch_rc != 0:
                return fetch_rc

            if not worktree_created:
                wt_rc = run_step(
                    "git worktree add (sync)",
                    ["git", "worktree", "add", "--detach", str(sync_wt_dir), "origin/main"],
                    log_fh,
                    cwd=repo_dir,
                )
                if wt_rc != 0:
                    return wt_rc
                worktree_created = True
            else:
                reset_rc = run_step(
                    f"git reset origin/main (sync attempt {attempt}/{max_attempts})",
                    ["git", "reset", "--hard", "origin/main"],
                    log_fh,
                    cwd=sync_wt_dir,
                )
                if reset_rc != 0:
                    return reset_rc
                clean_rc = run_step(
                    f"git clean (sync attempt {attempt}/{max_attempts})",
                    ["git", "clean", "-fd"],
                    log_fh,
                    cwd=sync_wt_dir,
                )
                if clean_rc != 0:
                    return clean_rc

            staged: list[str] = []
            try:
                for rel in sync_files:
                    src = repo_dir / rel
                    if src.exists():
                        dst = sync_wt_dir / rel
                        merge_json_with_remote(rel, src, dst, dst, log_fh)
                        staged.append(rel)
            except Exception as exc:
                log_fh.write(f"[sync] ERROR merging remote JSON before push: {exc}\n")
                log_fh.flush()
                return 1

            if not staged:
                return 0

            add_rc = run_step("git add (sync)", ["git", "add", "--", *staged], log_fh, cwd=sync_wt_dir)
            if add_rc != 0:
                return add_rc

            diff_rc = subprocess.run(
                ["git", "diff", "--cached", "--quiet"],
                cwd=str(sync_wt_dir),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).returncode
            if diff_rc == 0:
                log_fh.write("[sync] No data changes to push to origin/main.\n")
                log_fh.flush()
                for rel in staged:
                    if Path(rel).name in WRITEBACK_MERGED_FILES and (sync_wt_dir / rel).exists():
                        shutil.copy2(sync_wt_dir / rel, repo_dir / rel)
                return 0

            commit_rc = run_step(
                f"git commit (sync attempt {attempt}/{max_attempts})",
                ["git", "commit", "-m", commit_message],
                log_fh,
                cwd=sync_wt_dir,
            )
            if commit_rc != 0:
                return commit_rc

            push_rc = run_step(
                f"git push (sync attempt {attempt}/{max_attempts})",
                ["git", "push", "origin", "HEAD:main"],
                log_fh,
                cwd=sync_wt_dir,
            )
            if push_rc == 0:
                for rel in staged:
                    if Path(rel).name in WRITEBACK_MERGED_FILES and (sync_wt_dir / rel).exists():
                        tmp_local = (repo_dir / rel).with_name(f"{Path(rel).name}.sync.tmp")
                        shutil.copy2(sync_wt_dir / rel, tmp_local)
                        tmp_local.replace(repo_dir / rel)
                subprocess.run(
                    ["git", "fetch", "origin", "main"],
                    cwd=str(repo_dir),
                    capture_output=True,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                return 0

            last_rc = push_rc
            if attempt < max_attempts:
                log_fh.write(
                    f"[sync] Push rejected on attempt {attempt}/{max_attempts} (exit={push_rc}); "
                    "re-fetching latest origin/main and re-merging JSON by channel_id.\n"
                )
                log_fh.flush()
                time.sleep(0.25 * attempt)

        log_fh.write(f"[sync] ERROR: sync failed after {max_attempts} attempts (exit={last_rc}).\n")
        log_fh.flush()
        return last_rc if last_rc != 0 else 1
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(sync_wt_dir)],
            cwd=str(repo_dir),
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if sync_wt_dir.exists():
            shutil.rmtree(sync_wt_dir, ignore_errors=True)
        subprocess.run(
            ["git", "worktree", "prune"],
            cwd=str(repo_dir),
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
            sync_files = [f for f in DEFAULT_SYNC_FILES if (BASE_DIR / f).exists()]
            sync_rc = sync_data_to_github(sync_files, log_fh)
            if sync_rc != 0:
                return sync_rc
    return fetch_rc


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Trend Radar daily runner and remote-safe JSON sync.")
    parser.add_argument(
        "--sync-only",
        action="store_true",
        help="Only merge local data JSONs with origin/main by channel ID and push.",
    )
    parser.add_argument(
        "--sync-files",
        nargs="+",
        default=None,
        help="Relative paths to sync when --sync-only is set.",
    )
    parser.add_argument(
        "--commit-message",
        default=DEFAULT_SYNC_COMMIT_MESSAGE,
        help="Commit message used for --sync-only.",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=4,
        help="Maximum fetch+merge+push attempts on concurrent push races.",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    if args.sync_only:
        LOGS_DIR.mkdir(exist_ok=True)
        files = args.sync_files or [f for f in DEFAULT_SYNC_FILES if (BASE_DIR / f).exists()]
        with open(LOG_PATH, "a", encoding="utf-8") as log_fh:
            rc = sync_data_to_github(
                files,
                log_fh,
                commit_message=args.commit_message,
                max_attempts=args.max_attempts,
            )
        raise SystemExit(rc)
    raise SystemExit(main())
