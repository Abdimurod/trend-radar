#!/usr/bin/env python3
"""Daily silent runner for Trend Radar discovery and data refresh."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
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
    "stage3_seen.json",
    "evergreen_data.json",
    "format_history_local.json",
    "scan_report.json",
)
DEFAULT_SYNC_COMMIT_MESSAGE = "chore: local Trend Radar sync & monetization verify [skip ci]"
FORMAT_HISTORY_FILE = "format_history_local.json"
STAGE3_SEEN_FILE = "stage3_seen.json"
CHANNEL_DICT_MERGE_FILES = {"monetization_cache.json", "rejected_cache.json"}
ROTATION_STATE_FILES = {"rotation_state.json", "fast_rotation_state.json"}
LAST_SYNCED_ROTATION_REL = Path("locks") / "last_synced_rotation_state.json"
LAST_LOADED_REMOTE_ROTATION_REL = Path("locks") / "last_loaded_remote_rotation_state.json"
TIMESTAMPED_SIGNAL_FILES = {
    "baby_breakouts.json",
    "predicted_niches.json",
    "early_radar.json",
    "evergreen_data.json",
    "signal_provenance_summary.json",
    "stage3_signals.json",
}
WRITEBACK_MERGED_FILES = (
    {"channels.json", "data.json", FORMAT_HISTORY_FILE, STAGE3_SEEN_FILE}
    | CHANNEL_DICT_MERGE_FILES
    | ROTATION_STATE_FILES
    | TIMESTAMPED_SIGNAL_FILES
)


def _extract_channel_id(item: object) -> str:
    if not isinstance(item, dict):
        return ""
    return str(item.get("channel_id") or item.get("id") or "").strip()


def _extract_video_id(item: object) -> str:
    if not isinstance(item, dict):
        return ""
    return str(item.get("id") or item.get("video_id") or "").strip()


def _parse_iso_utc(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_snapshot_freshness(data: object) -> tuple[float, int] | None:
    """Return comparable (utc_epoch_seconds, run_number) freshness key for a signal snapshot."""
    if not isinstance(data, dict):
        return None
    for key in ("generated_at", "updated_at", "last_run"):
        dt = _parse_iso_utc(data.get(key))
        if dt is not None:
            run_num = int(data.get("run_number") or 0) if isinstance(data.get("run_number"), int) else 0
            return (dt.timestamp(), run_num)
    raw_date = data.get("date")
    if isinstance(raw_date, str) and raw_date.strip():
        dt = _parse_iso_utc(raw_date.strip())
        if dt is not None:
            run_num = int(data.get("run_number") or 0) if isinstance(data.get("run_number"), int) else 0
            return (dt.timestamp(), run_num)
    return None


def _merge_dict_list_by_key(
    local_items: list,
    remote_items: list,
    key_fn,
    *,
    prefer_remote_on_overlap: bool = False,
) -> tuple[list, int]:
    """Union two lists of dicts by ID key, preserving unique items from both sides."""
    remote_by_id: dict[str, dict] = {}
    for item in remote_items:
        key = key_fn(item)
        if key and key not in remote_by_id:
            remote_by_id[key] = item

    merged: list = []
    seen_ids: set[str] = set()
    for item in local_items:
        key = key_fn(item)
        if key:
            if key in seen_ids:
                continue
            remote_item = remote_by_id.get(key)
            if remote_item is not None:
                merged.append(
                    {**item, **remote_item} if prefer_remote_on_overlap else {**remote_item, **item}
                )
            else:
                merged.append(item)
            seen_ids.add(key)
        else:
            merged.append(item)

    added_from_remote = 0
    for item in remote_items:
        key = key_fn(item)
        if key and key not in seen_ids:
            merged.append(item)
            seen_ids.add(key)
            added_from_remote += 1

    return merged, added_from_remote


def merge_channel_list_by_id(
    local_items: list,
    remote_items: list,
    *,
    prefer_remote_on_overlap: bool = False,
) -> tuple[list, int]:
    """Union two channel lists by channel_id/id, preserving channels discovered by both sides."""
    return _merge_dict_list_by_key(
        local_items,
        remote_items,
        _extract_channel_id,
        prefer_remote_on_overlap=prefer_remote_on_overlap,
    )


def merge_video_list_by_id(
    local_items: list,
    remote_items: list,
    *,
    prefer_remote_on_overlap: bool = False,
) -> tuple[list, int]:
    """Union two video lists by video id, preserving videos discovered by both sides."""
    return _merge_dict_list_by_key(
        local_items,
        remote_items,
        _extract_video_id,
        prefer_remote_on_overlap=prefer_remote_on_overlap,
    )


def recompute_data_counters(payload: dict) -> dict:
    """Recompute all top-level data.json summary counters from merged channels and videos."""
    channels = payload.get("channels") if isinstance(payload.get("channels"), list) else []
    videos = payload.get("videos") if isinstance(payload.get("videos"), list) else []

    def _mult(v: object) -> float:
        if not isinstance(v, dict):
            return 0.0
        try:
            return float(v.get("multiplier") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def _views(v: object) -> int:
        if not isinstance(v, dict):
            return 0
        try:
            return int(v.get("view_count") or 0)
        except (TypeError, ValueError):
            return 0

    videos_sorted = sorted(videos, key=lambda v: (_mult(v), _views(v)), reverse=True)
    viral_count = sum(1 for v in videos_sorted if _mult(v) >= 2.0)
    mega_count = sum(1 for v in videos_sorted if _mult(v) >= 5.0)
    x5_count = mega_count
    x10_count = sum(1 for v in videos_sorted if _mult(v) >= 10.0)
    x50_count = sum(1 for v in videos_sorted if _mult(v) >= 50.0)
    x100_count = sum(1 for v in videos_sorted if _mult(v) >= 100.0)
    max_multiplier = max((_mult(v) for v in videos_sorted), default=0.0)
    ok_channels = sum(1 for c in channels if isinstance(c, dict) and c.get("status") == "ok")
    monetized_channels = sum(1 for c in channels if isinstance(c, dict) and c.get("is_monetized"))

    out = dict(payload)
    out["channels"] = channels
    out["videos"] = videos_sorted
    out["channel_count"] = len(channels)
    out["ok_channel_count"] = ok_channels
    out["monetized_channel_count"] = monetized_channels
    out["video_count"] = len(videos_sorted)
    out["viral_count"] = viral_count
    out["mega_count"] = mega_count
    out["x5_count"] = x5_count
    out["x10_count"] = x10_count
    out["x50_count"] = x50_count
    out["x100_count"] = x100_count
    out["max_multiplier"] = max_multiplier
    return out


def _retry_sig(item: object) -> str:
    return json.dumps(item, sort_keys=True, ensure_ascii=False)


def _load_git_json_at_ref(repo_dir: Path, ref: str, rel: str) -> dict | None:
    proc = subprocess.run(
        ["git", "show", f"{ref}:{rel}"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    try:
        obj = json.loads(proc.stdout)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _resolve_rotation_base_ref(repo_dir: Path) -> str | None:
    proc = subprocess.run(
        ["git", "merge-base", "HEAD", "origin/main"],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return None


def merge_rotation_state(
    local_data: dict,
    remote_data: dict,
    base_data: dict | None = None,
) -> tuple[dict, int]:
    """Merge rotation_state / fast_rotation_state without rewinding cursor,
    without resurrecting completed retry_queue queries, and without losing
    newly failed queries added by a parallel scan."""
    local_ts = _parse_iso_utc(local_data.get("last_run"))
    remote_ts = _parse_iso_utc(remote_data.get("last_run"))
    remote_is_newer = (
        remote_ts is not None and (local_ts is None or remote_ts > local_ts)
    )
    primary = remote_data if remote_is_newer else local_data
    merged = dict(primary)

    for int_key in ("runs", "offset", "total_queries"):
        lv = local_data.get(int_key)
        rv = remote_data.get(int_key)
        if isinstance(lv, int) and isinstance(rv, int):
            merged[int_key] = max(lv, rv)

    if local_ts is not None and remote_ts is not None:
        merged["last_run"] = remote_data["last_run"] if remote_ts > local_ts else local_data["last_run"]

    local_rq = local_data.get("retry_queue") if isinstance(local_data.get("retry_queue"), list) else []
    remote_rq = remote_data.get("retry_queue") if isinstance(remote_data.get("retry_queue"), list) else []

    if isinstance(base_data, dict):
        base_rq = base_data.get("retry_queue") if isinstance(base_data.get("retry_queue"), list) else []
        base_sigs = {_retry_sig(item) for item in base_rq}
        local_sigs = {_retry_sig(item) for item in local_rq}
        remote_sigs = {_retry_sig(item) for item in remote_rq}

        removed_by_local = base_sigs - local_sigs
        removed_by_remote = base_sigs - remote_sigs
        added_by_local = local_sigs - base_sigs
        added_by_remote = remote_sigs - base_sigs
        keep_sigs = (base_sigs - removed_by_local - removed_by_remote) | added_by_local | added_by_remote

        merged_rq: list = []
        seen_rq: set[str] = set()
        for item in local_rq:
            sig = _retry_sig(item)
            if sig in keep_sigs and sig not in seen_rq:
                seen_rq.add(sig)
                merged_rq.append(item)
        added_rq = 0
        for item in remote_rq:
            sig = _retry_sig(item)
            if sig in keep_sigs and sig not in seen_rq:
                seen_rq.add(sig)
                merged_rq.append(item)
                added_rq += 1

        merged["retry_queue"] = merged_rq
        return merged, added_rq

    if local_ts is not None and remote_ts is not None and local_ts != remote_ts:
        chosen_rq = remote_rq if remote_ts > local_ts else local_rq
        merged_rq = []
        seen_rq = set()
        for item in chosen_rq:
            sig = _retry_sig(item)
            if sig not in seen_rq:
                seen_rq.add(sig)
                merged_rq.append(item)
        merged["retry_queue"] = merged_rq
        return merged, 0

    merged_rq = []
    seen_rq = set()
    for item in local_rq:
        sig = _retry_sig(item)
        if sig not in seen_rq:
            seen_rq.add(sig)
            merged_rq.append(item)
    added_rq = 0
    for item in remote_rq:
        sig = _retry_sig(item)
        if sig not in seen_rq:
            seen_rq.add(sig)
            merged_rq.append(item)
            added_rq += 1

    merged["retry_queue"] = merged_rq
    return merged, added_rq


def _write_json_atomic(path: Path, data: object, *, compact: bool = False) -> None:
    tmp_path = path.with_name(f"{path.name}.tmp")
    if compact:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(data, indent=2, ensure_ascii=False)
    tmp_path.write_text(text, encoding="utf-8")
    tmp_path.replace(path)


def merge_json_with_remote(
    rel: str,
    local_path: Path,
    remote_path: Path,
    dst_path: Path,
    log_fh,
    *,
    base_data: dict | None = None,
) -> None:
    """Merge local JSON with the latest remote JSON before staging."""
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
        if not isinstance(local_data, dict) or not isinstance(remote_data, dict):
            raise ValueError("data.json must be a JSON object on both local and remote")
        if isinstance(local_data.get("channels"), list) and isinstance(remote_data.get("channels"), list):
            local_ts = _parse_iso_utc(local_data.get("generated_at"))
            remote_ts = _parse_iso_utc(remote_data.get("generated_at"))
            prefer_remote = remote_ts is not None and (local_ts is None or remote_ts > local_ts)

            merged_channels, added_chs = merge_channel_list_by_id(
                local_data["channels"],
                remote_data["channels"],
                prefer_remote_on_overlap=prefer_remote,
            )
            local_videos = local_data.get("videos") if isinstance(local_data.get("videos"), list) else []
            remote_videos = remote_data.get("videos") if isinstance(remote_data.get("videos"), list) else []
            merged_videos, added_vids = merge_video_list_by_id(
                local_videos,
                remote_videos,
                prefer_remote_on_overlap=prefer_remote,
            )

            merged_data = dict(remote_data if prefer_remote else local_data)
            merged_data["channels"] = merged_channels
            merged_data["videos"] = merged_videos
            if local_ts is not None and remote_ts is not None:
                merged_data["generated_at"] = (
                    remote_data["generated_at"] if remote_ts > local_ts else local_data["generated_at"]
                )
            merged_data = recompute_data_counters(merged_data)
            _write_json_atomic(dst_path, merged_data, compact=True)
            if added_chs > 0 or added_vids > 0:
                log_fh.write(
                    f"[sync] Merged {rel}: +{added_chs} remote channel(s), +{added_vids} remote video(s) "
                    f"(channels={merged_data['channel_count']}, videos={merged_data['video_count']}, "
                    f"viral={merged_data['viral_count']}, mega={merged_data['mega_count']})\n"
                )
                log_fh.flush()
            return
        shutil.copy2(local_path, dst_path)
        return

    if name == FORMAT_HISTORY_FILE:
        import format_scan

        def _read_dict_or_empty(p: Path) -> dict:
            try:
                parsed = json.loads(p.read_text(encoding="utf-8"))
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}

        local_fh = _read_dict_or_empty(local_path)
        remote_fh = _read_dict_or_empty(remote_path)
        merged_fh = format_scan.merge_format_history(local_fh, remote_fh)
        _write_json_atomic(dst_path, merged_fh)
        log_fh.write(
            f"[sync] Merged {rel}: history={len(merged_fh.get('history') or [])}, "
            f"checked_ids={len(merged_fh.get('checked_ids') or [])}, "
            f"queue={len(merged_fh.get('queue') or [])}, "
            f"attempts={merged_fh.get('attempts_used', 0)}/{merged_fh.get('attempts_limit', format_scan.MAX_DAILY_ATTEMPTS)}, "
            f"stopped_reason={merged_fh.get('stopped_reason')}\n"
        )
        log_fh.flush()
        return

    if name == STAGE3_SEEN_FILE:
        import stage3_signals

        def _read_seen_dict(p: Path) -> dict:
            try:
                parsed = json.loads(p.read_text(encoding="utf-8"))
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}

        local_seen = _read_seen_dict(local_path)
        remote_seen = _read_seen_dict(remote_path)
        merged_seen = stage3_signals.merge_stage3_seen(local_seen, remote_seen)
        _write_json_atomic(dst_path, merged_seen)
        log_fh.write(
            f"[sync] Merged {rel}: initialized={merged_seen.get('initialized')}, "
            f"tracks={ {k: len(v) for k, v in (merged_seen.get('tracks') or {}).items()} }\n"
        )
        log_fh.flush()
        return

    if name in ROTATION_STATE_FILES:
        local_data = json.loads(local_path.read_text(encoding="utf-8"))
        remote_data = json.loads(remote_path.read_text(encoding="utf-8"))
        if not isinstance(local_data, dict) or not isinstance(remote_data, dict):
            raise ValueError(f"{rel} must be a JSON object on both local and remote")
        merged_rot, added_rq = merge_rotation_state(local_data, remote_data, base_data=base_data)
        _write_json_atomic(dst_path, merged_rot)
        if added_rq > 0:
            log_fh.write(
                f"[sync] Preserved {added_rq} parallel retry_queue item(s) in {rel} (total_retry={len(merged_rot['retry_queue'])})\n"
            )
            log_fh.flush()
        return

    if name in TIMESTAMPED_SIGNAL_FILES:
        local_data = json.loads(local_path.read_text(encoding="utf-8"))
        remote_data = json.loads(remote_path.read_text(encoding="utf-8"))
        local_data_ts = _parse_iso_utc(local_data.get("data_generated_at")) if isinstance(local_data, dict) else None
        remote_data_ts = _parse_iso_utc(remote_data.get("data_generated_at")) if isinstance(remote_data, dict) else None
        # Bidirectional data_generated_at precedence: fresher underlying data.json ALWAYS wins
        # regardless of updated_at; updated_at is used ONLY when data_generated_at is equal or absent on both sides.
        if remote_data_ts is not None and (local_data_ts is None or remote_data_ts > local_data_ts):
            if dst_path != remote_path:
                shutil.copy2(remote_path, dst_path)
            log_fh.write(
                f"[sync] Kept remote signal snapshot for {rel} built from newer data.json "
                f"(remote_data={remote_data_ts.isoformat()} > local_data={local_data_ts})\n"
            )
            log_fh.flush()
            return
        if local_data_ts is not None and (remote_data_ts is None or local_data_ts > remote_data_ts):
            shutil.copy2(local_path, dst_path)
            log_fh.write(
                f"[sync] Kept local signal snapshot for {rel} built from newer data.json "
                f"(local_data={local_data_ts.isoformat()} > remote_data={remote_data_ts})\n"
            )
            log_fh.flush()
            return
        local_fresh = _extract_snapshot_freshness(local_data)
        remote_fresh = _extract_snapshot_freshness(remote_data)
        if remote_fresh is not None and (local_fresh is None or remote_fresh > local_fresh):
            # Remote cloud snapshot is strictly newer: keep cloud's newer signals instead of overwriting with older local snapshot.
            if dst_path != remote_path:
                shutil.copy2(remote_path, dst_path)
            log_fh.write(
                f"[sync] Kept newer remote signal snapshot for {rel} "
                f"(remote={remote_fresh} > local={local_fresh})\n"
            )
            log_fh.flush()
            return
        # Local snapshot is newer or equal: write local snapshot cleanly without resurrecting stale remote signals.
        shutil.copy2(local_path, dst_path)
        return

    shutil.copy2(local_path, dst_path)


def _load_rotation_state_cache(repo_dir: Path, rel_path: Path) -> dict[str, dict]:
    path = repo_dir / rel_path
    if not path.exists():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            return {k: v for k, v in parsed.items() if isinstance(k, str) and isinstance(v, dict)}
    except Exception:
        pass
    return {}


def _save_rotation_state_cache_entries(repo_dir: Path, rel_path: Path, updates: dict[str, dict]) -> None:
    if not updates:
        return
    state = _load_rotation_state_cache(repo_dir, rel_path)
    state.update(updates)
    out_path = repo_dir / rel_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(out_path, state)


def _load_last_synced_rotation_states(repo_dir: Path) -> dict[str, dict]:
    return _load_rotation_state_cache(repo_dir, LAST_SYNCED_ROTATION_REL)


def _load_last_loaded_remote_rotation_states(repo_dir: Path) -> dict[str, dict]:
    return _load_rotation_state_cache(repo_dir, LAST_LOADED_REMOTE_ROTATION_REL)


def _save_last_synced_rotation_states(repo_dir: Path, sync_wt_dir: Path, staged: list[str]) -> None:
    rot_files = [rel for rel in staged if Path(rel).name in ROTATION_STATE_FILES]
    if not rot_files:
        return
    updates: dict[str, dict] = {}
    for rel in rot_files:
        synced_path = sync_wt_dir / rel
        if not synced_path.exists():
            continue
        try:
            parsed = json.loads(synced_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                updates[Path(rel).name] = parsed
        except Exception:
            continue
    if updates:
        _save_rotation_state_cache_entries(repo_dir, LAST_SYNCED_ROTATION_REL, updates)
        _save_rotation_state_cache_entries(repo_dir, LAST_LOADED_REMOTE_ROTATION_REL, updates)


def sync_data_to_github(
    sync_files: list[str],
    log_fh,
    *,
    commit_message: str = DEFAULT_SYNC_COMMIT_MESSAGE,
    max_attempts: int = 4,
    base_dir: Path | None = None,
    base_rotation_states: dict[str, dict | None] | None = None,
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
            # Snapshot the last successfully synced origin/main stage3_seen.json BEFORE merging uncommitted local state,
            # so parallel visual_only recompute (and push retries) never treat unpushed active signals as previously_shown.
            remote_stage3_seen_bytes: bytes | None = (
                (sync_wt_dir / STAGE3_SEEN_FILE).read_bytes()
                if (sync_wt_dir / STAGE3_SEEN_FILE).exists()
                else None
            )
            rotation_base_ref = None if base_rotation_states is not None else _resolve_rotation_base_ref(repo_dir)
            try:
                for rel in sync_files:
                    src = repo_dir / rel
                    if src.exists():
                        dst = sync_wt_dir / rel
                        rot_base = None
                        if Path(rel).name in ROTATION_STATE_FILES:
                            if base_rotation_states is not None:
                                rot_base = base_rotation_states.get(Path(rel).name)
                            elif rotation_base_ref:
                                rot_base = _load_git_json_at_ref(repo_dir, rotation_base_ref, rel)
                        merge_json_with_remote(rel, src, dst, dst, log_fh, base_data=rot_base)
                        staged.append(rel)
            except Exception as exc:
                log_fh.write(f"[sync] ERROR merging remote JSON before push: {exc}\n")
                log_fh.flush()
                return 1

            if not staged:
                return 0

            # Parallel Windows push guard for cloud visual_only sync:
            # If origin/main now has a strictly newer data.json than local repo_dir's data.json,
            # recompute predicted_niches.json (0 API) + stage3_signals.json (0 API) inside sync_wt_dir
            # using BOTH the newer origin/main data.json AND the merged visual history + stage3_seen!
            staged_names = {Path(r).name for r in staged}
            if (
                FORMAT_HISTORY_FILE in staged_names
                and ("predicted_niches.json" in staged_names or "stage3_signals.json" in staged_names)
                and "data.json" not in staged_names
                and (sync_wt_dir / "data.json").exists()
            ):
                remote_data_ts = None
                local_data_ts = None
                try:
                    remote_d = json.loads((sync_wt_dir / "data.json").read_text(encoding="utf-8"))
                    remote_data_ts = _parse_iso_utc(remote_d.get("generated_at")) if isinstance(remote_d, dict) else None
                except Exception:
                    remote_data_ts = None
                if (repo_dir / "data.json").exists():
                    try:
                        local_d = json.loads((repo_dir / "data.json").read_text(encoding="utf-8"))
                        local_data_ts = _parse_iso_utc(local_d.get("generated_at")) if isinstance(local_d, dict) else None
                    except Exception:
                        local_data_ts = None
                if remote_data_ts is not None and (local_data_ts is None or remote_data_ts > local_data_ts):
                    log_fh.write(
                        f"[sync] Newer origin/main data.json detected during visual_only push "
                        f"(remote={remote_data_ts.isoformat()} > local={local_data_ts}); "
                        "recomputing Baby, Niche Explorer & Stage3 on fresh data.json + last synced seen state + merged visual evidence (0 API).\n"
                    )
                    log_fh.flush()
                    # Restore last successfully synced origin/main stage3_seen.json as the recompute base
                    # so newly discovered unpushed active signals from pass 1 are NOT suppressed as previously_shown.
                    wt_seen_path = sync_wt_dir / STAGE3_SEEN_FILE
                    if remote_stage3_seen_bytes is not None:
                        wt_seen_path.write_bytes(remote_stage3_seen_bytes)
                    elif wt_seen_path.exists():
                        wt_seen_path.unlink()

                    import niche_predictor as _npred
                    import stage3_signals as _s3

                    _npred.main(["--recompute-visual-only"], base_dir=sync_wt_dir)
                    _s3.main(base_dir=sync_wt_dir)
                    for extra in ("predicted_niches.json", "stage3_signals.json", STAGE3_SEEN_FILE):
                        if (sync_wt_dir / extra).exists() and extra not in staged:
                            staged.append(extra)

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
                _save_last_synced_rotation_states(repo_dir, sync_wt_dir, staged)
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
                _save_last_synced_rotation_states(repo_dir, sync_wt_dir, staged)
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


def sync_cloud_rotation_states_from_origin(
    log_fh,
    repo_dir: Path | None = None,
) -> dict[str, dict | None]:
    """Before discovery starts, 3-way merge local rotation_state with origin/main using
    the last successfully synced rotation state as the common base.
    Preserves unsaved local retries and new cloud retries while never resurrecting
    retries already completed by cloud or completed locally before a failed push.
    Returns the origin/main rotation snapshots to use as the post-scan 3-way merge base."""
    target_dir = repo_dir or BASE_DIR
    last_loaded_all = _load_last_loaded_remote_rotation_states(target_dir)
    last_synced_all = _load_last_synced_rotation_states(target_dir)
    base_rotation_states: dict[str, dict | None] = {}
    loaded_remote_updates: dict[str, dict] = {}
    for fname in ROTATION_STATE_FILES:
        remote_rot = _load_git_json_at_ref(target_dir, "origin/main", fname)
        base_rotation_states[fname] = remote_rot
        if not isinstance(remote_rot, dict):
            continue

        local_path = target_dir / fname
        local_rot: dict | None = None
        if local_path.exists():
            try:
                parsed = json.loads(local_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    local_rot = parsed
            except Exception:
                local_rot = None

        if local_rot is None:
            _write_json_atomic(local_path, remote_rot)
            loaded_remote_updates[fname] = remote_rot
            rq_len = len(remote_rot.get("retry_queue")) if isinstance(remote_rot.get("retry_queue"), list) else 0
            log_fh.write(f"[sync] Loaded remote {fname} from origin/main before scan (retry_queue={rq_len})\n")
            log_fh.flush()
            continue

        startup_base = last_loaded_all.get(fname)
        if not isinstance(startup_base, dict):
            startup_base = last_synced_all.get(fname)
        if isinstance(startup_base, dict):
            merged, added_from_remote = merge_rotation_state(local_rot, remote_rot, base_data=startup_base)
        else:
            # First bootstrap run before any persisted last_synced exists:
            # preserve both unsaved local retries and remote cloud retries.
            local_ts = _parse_iso_utc(local_rot.get("last_run"))
            remote_ts = _parse_iso_utc(remote_rot.get("last_run"))
            remote_is_newer = remote_ts is not None and (local_ts is None or remote_ts > local_ts)
            merged = dict(remote_rot if remote_is_newer else local_rot)
            for int_key in ("runs", "offset", "total_queries"):
                lv = local_rot.get(int_key)
                rv = remote_rot.get(int_key)
                if isinstance(lv, int) and isinstance(rv, int):
                    merged[int_key] = max(lv, rv)
            if local_ts is not None and remote_ts is not None:
                merged["last_run"] = remote_rot["last_run"] if remote_ts > local_ts else local_rot["last_run"]
            local_rq = local_rot.get("retry_queue") if isinstance(local_rot.get("retry_queue"), list) else []
            remote_rq = remote_rot.get("retry_queue") if isinstance(remote_rot.get("retry_queue"), list) else []
            merged_rq: list = []
            seen_rq: set[str] = set()
            for item in local_rq:
                sig = _retry_sig(item)
                if sig not in seen_rq:
                    seen_rq.add(sig)
                    merged_rq.append(item)
            added_from_remote = 0
            for item in remote_rq:
                sig = _retry_sig(item)
                if sig not in seen_rq:
                    seen_rq.add(sig)
                    merged_rq.append(item)
                    added_from_remote += 1
            merged["retry_queue"] = merged_rq

        if merged != local_rot:
            _write_json_atomic(local_path, merged)
            log_fh.write(
                f"[sync] Reconciled {fname} before scan (+{added_from_remote} remote retry_queue, "
                f"total_retry={len(merged.get('retry_queue') or [])})\n"
            )
            log_fh.flush()
        loaded_remote_updates[fname] = remote_rot

    if loaded_remote_updates:
        _save_rotation_state_cache_entries(target_dir, LAST_LOADED_REMOTE_ROTATION_REL, loaded_remote_updates)

    return base_rotation_states


def sync_cloud_format_history_from_origin(
    log_fh,
    repo_dir: Path | None = None,
) -> bool:
    """Import and merge shared visual audit history from origin/main before local Windows steps run.
    Preserves history, checked_ids, retry queue, attempt counts, and 429/503 states without ever
    overwriting existing evidence with empty JSON."""
    import format_scan

    target_dir = repo_dir or BASE_DIR
    remote_fh = _load_git_json_at_ref(target_dir, "origin/main", FORMAT_HISTORY_FILE)
    if not isinstance(remote_fh, dict) or not format_scan._has_visual_state_content(remote_fh):
        return False

    local_path = target_dir / FORMAT_HISTORY_FILE
    local_fh: dict = {}
    if local_path.exists():
        try:
            parsed = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                local_fh = parsed
        except Exception:
            local_fh = {}

    merged = format_scan.merge_format_history(local_fh, remote_fh)
    if merged != local_fh:
        format_scan._safe_write_format_history(local_path, merged)
        log_fh.write(
            f"[sync] Loaded shared {FORMAT_HISTORY_FILE} from origin/main "
            f"(history={len(merged.get('history') or [])}, "
            f"checked_ids={len(merged.get('checked_ids') or [])}, "
            f"queue={len(merged.get('queue') or [])}, "
            f"attempts={merged.get('attempts_used', 0)}/{merged.get('attempts_limit', format_scan.MAX_DAILY_ATTEMPTS)})\n"
        )
        log_fh.flush()
        return True
    return False


def persist_visual_quota_to_github(
    repo_dir: Path | None = None,
    *,
    today_str: str | None = None,
    log_fh=None,
) -> bool:
    """Durably reserve/persist incremented visual audit quota on origin/main BEFORE an API call.

    Fail-closed guarantees:
    - Fetches latest origin/main first; if remote already hit MAX_DAILY_ATTEMPTS on the same UTC day,
      writes merged state locally and returns False (blocks extra call).
    - If git push fails for any reason, returns False so caller aborts BEFORE spending visual API.
    """
    import format_scan

    target_dir = repo_dir or BASE_DIR
    utc_day = today_str or format_scan.utc_today().isoformat()
    local_path = target_dir / FORMAT_HISTORY_FILE
    if not local_path.exists():
        return False

    fh = log_fh if log_fh is not None else io.StringIO()
    fetch_rc = run_step("git fetch origin main (quota pre-check)", ["git", "fetch", "origin", "main"], fh, cwd=target_dir)
    if fetch_rc != 0:
        return False

    remote_fh = _load_git_json_at_ref(target_dir, "origin/main", FORMAT_HISTORY_FILE)
    try:
        local_fh = json.loads(local_path.read_text(encoding="utf-8"))
        if not isinstance(local_fh, dict):
            return False
    except Exception:
        return False

    if isinstance(remote_fh, dict) and str(remote_fh.get("attempts_date") or "") == utc_day:
        remote_used = int(remote_fh.get("attempts_used") or 0)
        if remote_used >= format_scan.MAX_DAILY_ATTEMPTS:
            merged = format_scan.merge_format_history(local_fh, remote_fh)
            merged["stopped_reason"] = "daily_limit"
            format_scan._safe_write_format_history(local_path, merged)
            return False
        local_used = int(local_fh.get("attempts_used") or 0)
        if remote_used >= local_used:
            next_used = remote_used + 1
            if next_used > format_scan.MAX_DAILY_ATTEMPTS:
                merged = format_scan.merge_format_history(local_fh, remote_fh)
                merged["stopped_reason"] = "daily_limit"
                format_scan._safe_write_format_history(local_path, merged)
                return False
            local_fh["attempts_used"] = next_used
            format_scan._safe_write_format_history(local_path, local_fh)

    rc = sync_data_to_github(
        [FORMAT_HISTORY_FILE],
        fh,
        commit_message="chore: reserve visual audit quota [skip ci]",
        max_attempts=4,
        base_dir=target_dir,
    )
    return rc == 0


def migrate_visual_history_to_cloud(
    repo_dir: Path | None = None,
    *,
    log_fh=None,
    backup_root: Path | None = None,
    push: bool = True,
) -> dict[str, object]:
    """One-time safe migration of existing Windows visual history (format_history_local.json) to GitHub.

    1. Validates local format_history_local.json has real evidence/attempts (refuses empty JSON).
    2. Backs up local file with SHA-256 into backups/visual_history_migration_<timestamp>/.
    3. Merges non-destructively with any remote origin/main:format_history_local.json.
    4. Normalizes active today attempts_date to the single UTC day boundary without losing today's attempts.
    5. Marks shared_history_migrated=True and pushes ONLY format_history_local.json when push=True.
    """
    import format_scan

    target_dir = repo_dir or BASE_DIR
    local_path = target_dir / FORMAT_HISTORY_FILE
    fh = log_fh if log_fh is not None else io.StringIO()

    if not local_path.exists():
        raise FileNotFoundError(f"{local_path} not found; cannot migrate empty/missing visual history")

    raw_bytes = local_path.read_bytes()
    local_fh = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(local_fh, dict) or not format_scan._has_visual_state_content(local_fh):
        raise ValueError("Refusing to migrate empty visual history JSON")

    # 1. Backup with SHA-256
    ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    bk_dir = (backup_root or (target_dir / "backups")) / f"visual_history_migration_{ts_tag}"
    bk_dir.mkdir(parents=True, exist_ok=True)
    bk_file = bk_dir / FORMAT_HISTORY_FILE
    bk_file.write_bytes(raw_bytes)
    sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
    (bk_dir / "sha256.txt").write_text(f"{sha256_hex}  {FORMAT_HISTORY_FILE}\n", encoding="utf-8")

    # 2. Fetch & merge with any existing remote history on origin/main
    remote_fh: dict = {}
    fetch_rc = run_step("git fetch origin main (migration)", ["git", "fetch", "origin", "main"], fh, cwd=target_dir)
    if fetch_rc == 0:
        loaded_rem = _load_git_json_at_ref(target_dir, "origin/main", FORMAT_HISTORY_FILE)
        if isinstance(loaded_rem, dict):
            remote_fh = loaded_rem

    merged = format_scan.merge_format_history(local_fh, remote_fh)

    # 3. Single UTC day boundary: if local attempts_date was already today (or ahead due to local UTC+ offset),
    # align to UTC today so cloud immediately honors today's spent attempts without resetting to 0.
    utc_day_str = format_scan.utc_today().isoformat()
    att_date = str(merged.get("attempts_date") or "")
    if att_date and att_date > utc_day_str:
        merged["attempts_date"] = utc_day_str
        if str(merged.get("date") or "") > utc_day_str:
            merged["date"] = utc_day_str

    merged["shared_history_migrated"] = True
    merged.setdefault("migrated_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    merged.setdefault("migrated_from", "windows")
    merged = format_scan._safe_write_format_history(local_path, merged)

    pushed = False
    if push:
        rc = sync_data_to_github(
            [FORMAT_HISTORY_FILE],
            fh,
            commit_message="chore: migrate Windows visual audit history to shared cloud state [skip ci]",
            max_attempts=4,
            base_dir=target_dir,
        )
        if rc != 0:
            raise RuntimeError(f"Failed to push migrated {FORMAT_HISTORY_FILE} to origin/main (exit={rc})")
        pushed = True

    return {
        "ok": True,
        "backup_path": str(bk_file),
        "backup_sha256": sha256_hex,
        "history_count": len(merged.get("history") or []),
        "checked_ids_count": len(merged.get("checked_ids") or []),
        "queue_count": len(merged.get("queue") or []),
        "attempts_date": merged.get("attempts_date"),
        "attempts_used": int(merged.get("attempts_used") or 0),
        "shared_history_migrated": bool(merged.get("shared_history_migrated")),
        "pushed": pushed,
    }


def decide_cloud_run_mode(
    repo_dir: Path | None = None,
    *,
    event_name: str = "schedule",
    now_epoch: int | None = None,
    active_window_sec: int = 12600,
) -> dict[str, object]:
    """Decide GitHub Actions cloud execution mode based on recent Windows PC sync activity.

    - PC-off (no recent local sync >= 3.5h) or manual workflow_dispatch:
      mode='full' -> run cloud discovery/search + visual audit queue.
    - PC-on (local PC synced < 3.5h ago):
      mode='visual_only' -> skip duplicate cloud discovery/search, run visual audit queue only.
    """
    target_dir = repo_dir or BASE_DIR
    now_ts = int(now_epoch) if now_epoch is not None else int(time.time())
    age_sec: int | None = None
    proc = subprocess.run(
        ["git", "log", "-1", "--grep=local Trend Radar sync", "--format=%ct"],
        cwd=str(target_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    raw_ts = (proc.stdout or "").strip()
    if proc.returncode == 0 and raw_ts.isdigit():
        age_sec = max(0, now_ts - int(raw_ts))

    if str(event_name or "").strip().lower() == "workflow_dispatch":
        return {
            "mode": "full",
            "run_discovery": True,
            "run_visual": True,
            "pc_active": False,
            "age_sec": age_sec,
            "reason": "Manual workflow_dispatch: running full cloud scan + visual audit.",
        }

    if age_sec is not None and age_sec < active_window_sec:
        return {
            "mode": "visual_only",
            "run_discovery": False,
            "run_visual": True,
            "pc_active": True,
            "age_sec": age_sec,
            "reason": (
                f"PC is active (last local sync {age_sec}s ago < {active_window_sec}s): "
                "skipping duplicate cloud discovery and running visual audit queue only."
            ),
        }

    return {
        "mode": "full",
        "run_discovery": True,
        "run_visual": True,
        "pc_active": False,
        "age_sec": age_sec,
        "reason": "PC appears offline: running full cloud discovery + visual audit.",
    }


def sync_cloud_stage3_seen_from_origin(
    log_fh,
    repo_dir: Path | None = None,
) -> bool:
    """Import and merge shared Stage 3 seen history from origin/main before local Windows steps run."""
    import stage3_signals

    target_dir = repo_dir or BASE_DIR
    remote_seen = _load_git_json_at_ref(target_dir, "origin/main", STAGE3_SEEN_FILE)
    if not isinstance(remote_seen, dict) or not remote_seen:
        return False

    local_path = target_dir / STAGE3_SEEN_FILE
    local_seen: dict = {}
    if local_path.exists():
        try:
            parsed = json.loads(local_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                local_seen = parsed
        except Exception:
            local_seen = {}

    merged = stage3_signals.merge_stage3_seen(local_seen, remote_seen)
    if merged != local_seen:
        _write_json_atomic(local_path, merged)
        log_fh.write(
            f"[sync] Loaded shared {STAGE3_SEEN_FILE} from origin/main "
            f"(initialized={merged.get('initialized')})\n"
        )
        log_fh.flush()
        return True
    return False


def main() -> int:
    LOGS_DIR.mkdir(exist_ok=True)
    # Single-owner visual auditor policy: Windows runner uses ready visual evidence and spends 0 visual API calls.
    os.environ.setdefault("TREND_RADAR_ALLOW_VISUAL_API", "0")
    py_exe = resolve_python()
    with open(LOG_PATH, "a", encoding="utf-8") as log_fh:
        log_fh.write(f"\n=== Trend Radar Daily Update {datetime.now().isoformat(timespec='seconds')} ===\n")
        # Safely import any channels discovered by GitHub Actions while PC was off (read-only git show; never touches code files)
        merge_cloud_channels_from_origin(log_fh)
        base_rotation_states = sync_cloud_rotation_states_from_origin(log_fh)
        sync_cloud_format_history_from_origin(log_fh)
        sync_cloud_stage3_seen_from_origin(log_fh)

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
        if os.environ.get("TREND_RADAR_ENABLE_TELEGRAM", "0").strip().lower() in ("1", "true", "yes"):
            run_step("telegram_alerts.py", [py_exe, str(BASE_DIR / "telegram_alerts.py")], log_fh)
            run_step("tg_channel_watcher.py", [py_exe, str(BASE_DIR / "tg_channel_watcher.py")], log_fh)
        else:
            log_fh.write("[daily_update] Auto Telegram alerts disabled by default (set TREND_RADAR_ENABLE_TELEGRAM=1 to enable).\n")
            log_fh.flush()
        if datetime.now().hour in (13, 14):
            run_step("evergreen.py", [py_exe, str(BASE_DIR / "evergreen.py")], log_fh)
        run_step("scan_report_gen.py", [py_exe, str(BASE_DIR / "scan_report_gen.py")], log_fh)
        final_rc = fetch_rc
        if fetch_rc == 0:
            sync_files = [f for f in DEFAULT_SYNC_FILES if (BASE_DIR / f).exists()]
            sync_rc = sync_data_to_github(sync_files, log_fh, base_rotation_states=base_rotation_states)
            if sync_rc != 0:
                final_rc = sync_rc
        log_fh.flush()
    # Persist final post-scan/post-sync status (OK/ERROR) into local scan_report.json without altering sync mechanism
    subprocess.run([py_exe, str(BASE_DIR / "scan_report_gen.py")], cwd=str(BASE_DIR), check=False)
    return final_rc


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
    parser.add_argument(
        "--cloud-mode",
        action="store_true",
        help="Print GitHub Actions outputs (mode, run_discovery, run_visual) based on recent Windows PC sync.",
    )
    parser.add_argument(
        "--event",
        default="schedule",
        help="GitHub Actions event name for --cloud-mode (e.g. schedule, workflow_dispatch).",
    )
    parser.add_argument(
        "--migrate-visual-history",
        action="store_true",
        help="Back up local Windows format_history_local.json and safely migrate it once to origin/main.",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    if args.migrate_visual_history:
        LOGS_DIR.mkdir(exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as log_fh:
            res = migrate_visual_history_to_cloud(BASE_DIR, log_fh=log_fh, push=True)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        raise SystemExit(0)
    if args.cloud_mode:
        decision = decide_cloud_run_mode(BASE_DIR, event_name=args.event)
        print(f"mode={decision['mode']}")
        print(f"run_discovery={'true' if decision['run_discovery'] else 'false'}")
        print(f"run_visual={'true' if decision['run_visual'] else 'false'}")
        print(f"pc_active={'true' if decision['pc_active'] else 'false'}")
        print(decision["reason"], file=sys.stderr)
        raise SystemExit(0)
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
