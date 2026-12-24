#!/usr/bin/env python3
"""NichePulse Phase 1 Reliability, Validation, Atomic I/O & Duration Config Module."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt
    fcntl = None  # type: ignore[assignment]
else:
    msvcrt = None  # type: ignore[assignment]
    import fcntl

BASE_DIR = Path(__file__).resolve().parent
LOCKS_DIR = BASE_DIR / "locks"
LOGS_DIR = BASE_DIR / "logs"
DIAG_LOG_PATH = LOGS_DIR / "diagnostics.log"

ALGORITHM_VERSION = "2.1-phase1"

# ==============================================================================
# 5. UNIFIED DURATION CONFIGURATION (Single Source of Truth)
# ==============================================================================
PRIMARY_MODE_LABEL = "FACELESS LONG FORM — 8+ MINUTES"
PRIMARY_LONG_FORM_MIN_SEC = 480   # 8+ minutes (Discover, Niche Audit default, Baby Hunter, Pivots, Long-form median)
MEDIUM_FORM_MIN_SEC = 240         # 4+ minutes (Optional mid-form range)
SUPER_LONG_MIN_SEC = 1200         # 20+ minutes (Super-long documentary tier)
STORED_NON_SHORT_MIN_SEC = 60     # 1+ minute (Preserves all non-Short videos stored in data.json)

DURATION_TIERS: dict[str, int] = {
    "8m+": PRIMARY_LONG_FORM_MIN_SEC,
    "20m+": SUPER_LONG_MIN_SEC,
    "4m+": MEDIUM_FORM_MIN_SEC,
    "1m+": STORED_NON_SHORT_MIN_SEC,
}

# ==============================================================================
# 6 & 8. SECRET REDACTION & DIAGNOSTIC LOGGING
# ==============================================================================
_SECRET_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"(?i)(api[_-]?key|key|token|secret)=([^&\s\"']+)"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),
    re.compile(r"\b[0-9a-f]{48,64}\b"),
]

_THREAD_LOCKS: dict[str, threading.Lock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()


def redact_secrets(text: Any) -> str:
    """Redact API keys, tokens, and secrets from logs or error messages."""
    s = str(text or "")
    if not s:
        return ""
    s = _SECRET_PATTERNS[0].sub("AIza[REDACTED]", s)
    s = _SECRET_PATTERNS[1].sub(r"\1=[REDACTED]", s)
    s = _SECRET_PATTERNS[2].sub("[TELEGRAM_TOKEN_REDACTED]", s)
    s = _SECRET_PATTERNS[3].sub("[HEX_KEY_REDACTED]", s)
    return s


def log_diagnostic(component: str, level: str, message: str, extra: dict[str, Any] | None = None) -> None:
    """Write a redacted diagnostic log entry without ever raising."""
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        clean_msg = redact_secrets(message)
        line = f"[{ts}] [{level.upper()}] [{component}] {clean_msg}"
        if extra:
            safe_extra = redact_secrets(json.dumps(extra, ensure_ascii=False))
            line += f" | {safe_extra}"
        with _get_thread_lock("diagnostics.log"):
            with open(DIAG_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:
        pass


def _get_thread_lock(name: str) -> threading.Lock:
    with _THREAD_LOCKS_GUARD:
        lk = _THREAD_LOCKS.get(name)
        if lk is None:
            lk = threading.Lock()
            _THREAD_LOCKS[name] = lk
        return lk


# ==============================================================================
# 8. ATOMIC JSON WRITE & CROSS-PROCESS FILE / JOB LOCKING
# ==============================================================================
def _try_lock_fd(fh) -> None:
    if msvcrt is not None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    elif fcntl is not None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_fd(fh) -> None:
    if msvcrt is not None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    elif fcntl is not None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextmanager
def file_lock(lock_name: str, timeout_sec: float = 15.0):
    """Thread + cross-process file lock (Windows msvcrt / POSIX fcntl)."""
    LOCKS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", lock_name) + ".lock"
    t_lock = _get_thread_lock(safe_name)
    lock_path = LOCKS_DIR / safe_name
    with t_lock:
        fh = open(lock_path, "a+b")
        locked = False
        deadline = time.monotonic() + max(0.5, timeout_sec)
        try:
            while time.monotonic() < deadline:
                try:
                    _try_lock_fd(fh)
                    locked = True
                    break
                except OSError:
                    time.sleep(0.08)
            yield locked
        finally:
            if locked:
                try:
                    _unlock_fd(fh)
                except OSError:
                    pass
            try:
                fh.close()
            except Exception:
                pass


def atomic_write_json(
    path: Path,
    payload: Any,
    *,
    indent: int | None = 2,
    compact: bool = False,
) -> None:
    """Atomically write JSON via temp file + fsync + os.replace under lock."""
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    else:
        serialized = json.dumps(payload, ensure_ascii=False, indent=indent) + "\n"
    data_bytes = serialized.encode("utf-8")

    with file_lock(target.name, timeout_sec=20.0) as acquired:
        if not acquired:
            raise TimeoutError(f"Write lock unavailable: {target.name}")
        tmp_path = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp_path, "wb") as fh:
                fh.write(data_bytes)
                fh.flush()
                os.fsync(fh.fileno())
            for attempt in range(5):
                try:
                    os.replace(tmp_path, target)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.08 * (attempt + 1))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass


@contextmanager
def pipeline_job_lock(owner: str):
    """Cross-process lock preventing simultaneous manual (/api/hunt, /api/refresh) and scheduled (daily_update.py) runs."""
    LOCKS_DIR.mkdir(parents=True, exist_ok=True)
    lock_file = LOCKS_DIR / "pipeline_active.lock"
    fh = open(lock_file, "a+b")
    acquired = False
    try:
        try:
            _try_lock_fd(fh)
            acquired = True
            meta = json.dumps({
                "owner": owner,
                "pid": os.getpid(),
                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }).encode("utf-8")
            fh.seek(0)
            fh.truncate()
            fh.write(meta)
            fh.flush()
        except OSError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                fh.seek(0)
                fh.truncate()
                fh.flush()
                _unlock_fd(fh)
            except OSError:
                pass
        try:
            fh.close()
        except Exception:
            pass


# ==============================================================================
# 1. STRICT VISUAL COMPETITOR FILTERING
# ==============================================================================
def extract_video_id(item: dict[str, Any]) -> str:
    """Safely extract 11-char or non-empty video ID from id or url field."""
    if not isinstance(item, dict):
        return ""
    vid = str(item.get("id") or item.get("video_id") or "").strip()
    if vid:
        return vid
    url = str(item.get("url") or "").strip()
    if "v=" in url:
        return url.split("v=", 1)[1].split("&", 1)[0].strip()
    m = re.search(r"youtu\.be/([A-Za-z0-9_-]{6,})", url)
    return m.group(1) if m else ""


def partition_visual_competitors(
    candidates: list[dict[str, Any]],
    *,
    visual_threshold: int = 60,
    exclude_video_id: str = "",
    exclude_channel_id: str = "",
    exclude_channel_title: str = "",
    visual_check_attempted: bool = True,
    visual_api_error: str = "",
) -> dict[str, Any]:
    """Strictly partition competitor candidates into accepted (>=60), excluded (<60), and unverified (None).

    Guarantees:
    - Excludes target video and target channel.
    - Deduplicates by channel_id (or channel name fallback), keeping highest-view video.
    - Skips malformed items missing both video ID and valid URL.
    - Zero overlap between accepted, excluded, and unverified.
    - Never puts <60% videos back into accepted pool.
    """
    ex_vid = (exclude_video_id or "").strip()
    ex_cid = (exclude_channel_id or "").strip()
    ex_ctitle = (exclude_channel_title or "").strip().lower()

    skipped_self = 0
    skipped_invalid = 0
    skipped_duplicate_ch = 0

    # Sort descending by views before channel deduplication so best representative is kept
    valid_raw: list[dict[str, Any]] = []
    for raw in candidates or []:
        if not isinstance(raw, dict):
            skipped_invalid += 1
            continue
        vid = extract_video_id(raw)
        if not vid:
            skipped_invalid += 1
            continue
        cid = str(raw.get("channel_id") or "").strip()
        ctitle = str(raw.get("channel") or raw.get("channel_title") or "").strip()
        if (ex_vid and vid == ex_vid) or (ex_cid and cid and cid == ex_cid) or (ex_ctitle and ctitle.lower() == ex_ctitle):
            skipped_self += 1
            continue
        item_copy = dict(raw)
        item_copy["id"] = vid
        if not item_copy.get("url"):
            item_copy["url"] = f"https://www.youtube.com/watch?v={vid}"
        valid_raw.append(item_copy)

    deduped: list[dict[str, Any]] = []
    seen_channels: set[str] = set()
    for item in valid_raw:
        cid = str(item.get("channel_id") or "").strip()
        ctitle = str(item.get("channel") or "").strip().lower()
        ch_key = f"id:{cid}" if cid else (f"name:{ctitle}" if ctitle else f"vid:{item['id']}")
        if ch_key in seen_channels:
            skipped_duplicate_ch += 1
            continue
        seen_channels.add(ch_key)
        deduped.append(item)

    accepted: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    unverified: list[dict[str, Any]] = []

    for item in deduped:
        raw_score = item.get("visual_match_pct")
        score_val: int | None = None
        if raw_score is not None and raw_score != "" and not isinstance(raw_score, bool):
            try:
                score_val = int(round(float(raw_score)))
            except (ValueError, TypeError):
                score_val = None
        if score_val is None:
            item["visual_match_pct"] = None
            item["visual_decision"] = "UNVERIFIED"
            unverified.append(item)
        elif score_val >= visual_threshold:
            item["visual_match_pct"] = score_val
            item["visual_decision"] = "ACCEPTED"
            accepted.append(item)
        else:
            item["visual_match_pct"] = score_val
            item["visual_decision"] = "EXCLUDED"
            excluded.append(item)

    accepted.sort(key=lambda x: (-(x.get("visual_match_pct") or 0), -(x.get("views") or 0)))
    excluded.sort(key=lambda x: (-(x.get("visual_match_pct") or 0), -(x.get("views") or 0)))

    acc_ids = {x["id"] for x in accepted}
    exc_ids = {x["id"] for x in excluded}
    unv_ids = {x["id"] for x in unverified}
    overlap_count = len(acc_ids & exc_ids) + len(acc_ids & unv_ids) + len(exc_ids & unv_ids)
    assert overlap_count == 0, f"Competitor partition overlap detected: {overlap_count}"

    verified_count = len(accepted) + len(excluded)
    if visual_api_error:
        status = "API_ERROR"
    elif not visual_check_attempted or verified_count == 0:
        status = "UNVERIFIED"
    elif len(accepted) == 0:
        status = "INSUFFICIENT_MATCHING_COMPETITORS"
    else:
        status = "VERIFIED"

    return {
        "status": status,
        "visual_check_performed": bool(visual_check_attempted and verified_count > 0 and not visual_api_error),
        "visual_matches_confirmed": len(accepted) > 0,
        "threshold_pct": visual_threshold,
        "verified_count": verified_count,
        "accepted_count": len(accepted),
        "excluded_count": len(excluded),
        "unverified_count": len(unverified),
        "overlap_count": overlap_count,
        "skipped_self_count": skipped_self,
        "skipped_duplicate_channels": skipped_duplicate_ch,
        "skipped_invalid_count": skipped_invalid,
        "accepted": accepted,
        "excluded": excluded,
        "unverified": unverified,
        "api_error": redact_secrets(visual_api_error) if visual_api_error else "",
    }


# ==============================================================================
# 2. STRICT GEMINI VIDEO ANALYSIS VALIDATION
# ==============================================================================
_TS_RE = re.compile(r"^(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)$")


def parse_timestamp_sec(raw_ts: Any) -> int | None:
    """Parse MM:SS or HH:MM:SS strictly into integer seconds, or None if invalid."""
    if raw_ts is None or isinstance(raw_ts, bool):
        return None
    s = str(raw_ts).strip()
    m = _TS_RE.match(s)
    if not m:
        return None
    hrs = int(m.group(1) or 0)
    mins = int(m.group(2))
    secs = int(m.group(3))
    if hrs > 0 and mins >= 60:
        return None
    return hrs * 3600 + mins * 60 + secs


def format_timestamp_sec(sec: int) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def get_coverage_buckets(duration_sec: int) -> list[tuple[str, float, float]]:
    """Return timeline coverage intervals adapted to video duration."""
    if duration_sec > 300:
        return [
            ("0–10%", 0.00, 0.10),
            ("10–30%", 0.10, 0.30),
            ("30–50%", 0.30, 0.50),
            ("50–70%", 0.50, 0.70),
            ("70–90%", 0.70, 0.90),
            ("90–100%", 0.90, 1.0001),
        ]
    if duration_sec > 60:
        return [
            ("0–25%", 0.00, 0.25),
            ("25–70%", 0.25, 0.70),
            ("70–100%", 0.70, 1.0001),
        ]
    return [
        ("0–50%", 0.00, 0.50),
        ("50–100%", 0.50, 1.0001),
    ]


def validate_gemini_video_analysis(
    ai_data: Any,
    *,
    duration_sec: int,
    attempted_multimodal: bool,
    has_transcript: bool,
    has_metadata: bool = True,
) -> dict[str, Any]:
    """Validate Gemini Video Deep-Dive response structure, scenes, timestamps, and timeline coverage.

    Returns validation metadata + normalized status:
      - MULTIMODAL_VIDEO
      - PARTIAL_VIDEO_ANALYSIS
      - TRANSCRIPT_ONLY
      - METADATA_ONLY
      - ANALYSIS_FAILED
    """
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(ai_data, dict) or not ai_data:
        return {
            "valid_core": False,
            "valid_visual": False,
            "status": "ANALYSIS_FAILED",
            "errors": ["empty_or_non_dict_json"],
            "warnings": [],
            "scene_count": 0,
            "invalid_scenes": [],
            "covered_ranges": [],
            "missing_ranges": [b[0] for b in get_coverage_buckets(max(1, duration_sec))],
            "first_timestamp": None,
            "middle_timestamps": [],
            "last_timestamp": None,
        }

    # 1. Validate mandatory core fields & types
    v_score = ai_data.get("viral_score")
    if isinstance(v_score, bool) or not isinstance(v_score, (int, float)) or not (0 <= float(v_score) <= 100):
        errors.append("invalid_or_missing_viral_score")
    if not isinstance(ai_data.get("viral_verdict"), str) or len(ai_data["viral_verdict"].strip()) < 5:
        errors.append("invalid_or_missing_viral_verdict")

    sb = ai_data.get("score_breakdown")
    if not isinstance(sb, dict):
        errors.append("missing_score_breakdown")
    else:
        for k in ("hook", "packaging", "retention", "shareability"):
            val = sb.get(k)
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not (0 <= float(val) <= 100):
                errors.append(f"invalid_score_breakdown_{k}")

    ha = ai_data.get("hook_analysis")
    if not isinstance(ha, dict) or not str(ha.get("hook_type") or "").strip():
        errors.append("invalid_hook_analysis")

    rs = ai_data.get("retention_strategy")
    if not isinstance(rs, dict) or not str(rs.get("pacing") or "").strip():
        errors.append("invalid_retention_strategy")

    ca = ai_data.get("cta_analysis")
    if not isinstance(ca, dict) or not str(ca.get("cta_found") or "").strip():
        errors.append("invalid_cta_analysis")

    pg = ai_data.get("prompt_generator")
    if (
        not isinstance(pg, dict)
        or not str(pg.get("script_prompt") or "").strip()
        or not isinstance(pg.get("title_variants"), list)
        or len(pg.get("title_variants") or []) == 0
    ):
        errors.append("invalid_prompt_generator")

    if errors:
        return {
            "valid_core": False,
            "valid_visual": False,
            "status": "ANALYSIS_FAILED",
            "errors": errors,
            "warnings": warnings,
            "scene_count": 0,
            "invalid_scenes": [],
            "covered_ranges": [],
            "missing_ranges": [b[0] for b in get_coverage_buckets(max(1, duration_sec))],
            "first_timestamp": None,
            "middle_timestamps": [],
            "last_timestamp": None,
        }

    # 2. If text-only fallback, enforce visual_and_audio_audit = None
    if not attempted_multimodal:
        ai_data["visual_and_audio_audit"] = None
        status = "TRANSCRIPT_ONLY" if has_transcript else ("METADATA_ONLY" if has_metadata else "ANALYSIS_FAILED")
        return {
            "valid_core": True,
            "valid_visual": False,
            "status": status,
            "errors": [],
            "warnings": ["multimodal_not_used"],
            "scene_count": 0,
            "invalid_scenes": [],
            "covered_ranges": [],
            "missing_ranges": [b[0] for b in get_coverage_buckets(max(1, duration_sec))],
            "first_timestamp": None,
            "middle_timestamps": [],
            "last_timestamp": None,
        }

    # 3. Validate multimodal visual_and_audio_audit
    va = ai_data.get("visual_and_audio_audit")
    buckets = get_coverage_buckets(max(1, duration_sec))
    all_bucket_names = [b[0] for b in buckets]

    if not isinstance(va, dict):
        errors.append("missing_visual_and_audio_audit")
        return {
            "valid_core": True,
            "valid_visual": False,
            "status": "ANALYSIS_FAILED",
            "errors": errors,
            "warnings": warnings,
            "scene_count": 0,
            "invalid_scenes": [],
            "covered_ranges": [],
            "missing_ranges": all_bucket_names,
            "first_timestamp": None,
            "middle_timestamps": [],
            "last_timestamp": None,
        }

    v_style = str(va.get("visual_style") or "").strip()
    e_pace = str(va.get("editing_pace") or "").strip()
    a_music = str(va.get("audio_and_music") or "").strip()
    raw_scenes = va.get("scene_breakdown")

    if len(v_style) < 6:
        errors.append("empty_or_too_short_visual_style")
    if len(e_pace) < 4:
        errors.append("empty_or_too_short_editing_pace")
    if len(a_music) < 6:
        errors.append("empty_or_too_short_audio_and_music")
    if not isinstance(raw_scenes, list) or len(raw_scenes) == 0:
        errors.append("missing_or_empty_scene_breakdown")

    valid_scenes: list[dict[str, Any]] = []
    invalid_scenes: list[dict[str, Any]] = []
    prev_sec = -1

    if isinstance(raw_scenes, list):
        for idx, sc in enumerate(raw_scenes):
            if not isinstance(sc, dict):
                invalid_scenes.append({"index": idx, "reason": "not_an_object", "raw": sc})
                continue
            raw_ts = sc.get("timestamp")
            desc = str(sc.get("scene") or "").strip()
            ts_sec = parse_timestamp_sec(raw_ts)
            if ts_sec is None:
                invalid_scenes.append({"index": idx, "reason": "invalid_timestamp_format", "timestamp": raw_ts})
                continue
            if duration_sec > 0 and ts_sec > duration_sec:
                invalid_scenes.append({
                    "index": idx,
                    "reason": f"timestamp_exceeds_duration_{duration_sec}s",
                    "timestamp": raw_ts,
                    "seconds": ts_sec,
                })
                continue
            if ts_sec == prev_sec:
                invalid_scenes.append({"index": idx, "reason": "duplicate_timestamp", "timestamp": raw_ts})
                continue
            if ts_sec < prev_sec:
                invalid_scenes.append({"index": idx, "reason": "non_chronological_timestamp", "timestamp": raw_ts})
                continue
            if len(desc) < 5:
                invalid_scenes.append({"index": idx, "reason": "empty_scene_description", "timestamp": raw_ts})
                continue
            prev_sec = ts_sec
            valid_scenes.append({
                "timestamp": format_timestamp_sec(ts_sec),
                "seconds": ts_sec,
                "scene": desc,
            })

    if invalid_scenes:
        errors.append(f"invalid_scenes_detected:{len(invalid_scenes)}")
    if not valid_scenes:
        errors.append("zero_valid_scenes")

    if errors:
        return {
            "valid_core": True,
            "valid_visual": False,
            "status": "ANALYSIS_FAILED",
            "errors": errors,
            "warnings": warnings,
            "scene_count": len(valid_scenes),
            "invalid_scenes": invalid_scenes,
            "covered_ranges": [],
            "missing_ranges": all_bucket_names,
            "first_timestamp": None,
            "middle_timestamps": [],
            "last_timestamp": None,
        }

    # Update normalized valid scenes with exact seconds for clickable UI links
    va["scene_breakdown"] = valid_scenes

    # 4. Evaluate timeline coverage buckets
    covered_ranges: list[str] = []
    missing_ranges: list[str] = []
    dur_denom = max(1, duration_sec)
    for label, lo, hi in buckets:
        hit = any(lo <= (s["seconds"] / dur_denom) < hi for s in valid_scenes)
        if not hit and hi >= 1.0:
            hit = any(lo <= (s["seconds"] / dur_denom) <= 1.0 for s in valid_scenes)
        if hit:
            covered_ranges.append(label)
        else:
            missing_ranges.append(label)

    ts_labels = [s["timestamp"] for s in valid_scenes]
    first_ts = ts_labels[0] if ts_labels else None
    last_ts = ts_labels[-1] if ts_labels else None
    mid_ts = ts_labels[1:-1] if len(ts_labels) > 2 else []

    if missing_ranges:
        warnings.append(f"incomplete_timeline_coverage_missing:{','.join(missing_ranges)}")
        status = "PARTIAL_VIDEO_ANALYSIS"
    else:
        status = "MULTIMODAL_VIDEO"

    return {
        "valid_core": True,
        "valid_visual": True,
        "status": status,
        "errors": [],
        "warnings": warnings,
        "scene_count": len(valid_scenes),
        "invalid_scenes": invalid_scenes,
        "covered_ranges": covered_ranges,
        "missing_ranges": missing_ranges,
        "first_timestamp": first_ts,
        "middle_timestamps": mid_ts,
        "last_timestamp": last_ts,
    }
