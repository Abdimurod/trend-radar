#!/usr/bin/env python3
r"""NichePulse 24/7 Telegram Signal Alerts.

Sends instant, zero-duplicate Telegram alerts when NichePulse detects:
  - EARLY Breakout videos (<=7d old, <=5,000 subs, >=3,000 views/day, 8+ min, faceless)
  - NEW NICHE CLUSTER (2+ distinct young channels hitting the same topic within 7-14 days)
  - Brand-new Baby Breakout channels (<=35d old, 8+ min, 50K+ views)
  - High-confidence Pivot Breakouts (sniper_score >= 90, 10x+ outlier, Monetized)

Setup in D:\MRDM2N\YT\trend-radar\.env:
  TELEGRAM_BOT_TOKEN=123456:ABC...
  TELEGRAM_CHAT_ID=123456789
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
SENT_PATH = BASE / "alerts_sent.json"
EARLY_OUT_PATH = BASE / "early_radar.json"

CLUSTER_STOPWORDS = {
    "the", "and", "for", "with", "from", "into", "that", "this", "your", "have",
    "has", "are", "was", "were", "what", "when", "where", "why", "how", "who",
    "about", "after", "before", "over", "under", "never", "every", "most", "more",
    "full", "documentary", "explained", "story", "stories", "history", "video",
    "real", "true", "truth", "life", "people", "world", "years", "year", "days",
    "day", "part", "episode", "inside", "happened", "nobody", "reason", "collapsed",
    "not", "her", "his", "him", "she", "own", "old", "new", "man", "woman", "girl",
    "boy", "they", "their", "them", "our", "out", "but", "just", "one", "two", "got",
    "did", "will", "can", "all", "get", "make", "made", "only", "even", "ever",
    "back", "still", "like", "know", "knowing", "found", "turns", "watch", "until",
    "you", "these", "those", "must", "best", "top", "solve", "geniuses", "things",
}


def _extract_sent_videos(sent: set[str]) -> set[str]:
    """Extract all YouTube video IDs already alerted under ANY signal type."""
    vids: set[str] = set()
    for k in sent:
        if k.startswith(("vid:", "early:", "pivot:", "baby_vid:")):
            vid = k.split(":", 1)[1].strip()
            if vid:
                vids.add(vid)
    return vids


def _extract_sent_baby_videos(sent: set[str]) -> set[str]:
    """Extract YouTube video IDs already sent specifically as confirmed Baby alerts."""
    vids: set[str] = set()
    for k in sent:
        if k.startswith("baby_vid:"):
            vid = k.split(":", 1)[1].strip()
            if vid:
                vids.add(vid)
    return vids


def _topic_phrases(title: str) -> list[str]:
    words = [w for w in re.findall(r"[a-z]{3,}", (title or "").lower()) if w not in CLUSTER_STOPWORDS]
    phrases: list[str] = []
    for a, b in zip(words, words[1:]):
        if a != b:
            phrases.append(f"{a} {b}")
    return list(dict.fromkeys(phrases))


import faceless_filter

NON_FACELESS_RE = faceless_filter.NON_FACELESS_RE


def _is_faceless_candidate(v: dict) -> bool:
    return faceless_filter.is_allowed(v)


def _detect_format_tag(title: str) -> str:
    try:
        from niche_predictor import detect_format_tag
        return detect_format_tag(title)
    except Exception:
        return "Long-Form Explainer"


def detect_early_signals(videos: list[dict]) -> list[dict]:
    """Detect <=7d old, <=5,000 sub, >=3,000 views/day, 8+ min faceless videos across all 22 languages."""
    legacy_cids = faceless_filter.screen_legacy_police_channels(videos)
    signals: list[dict] = []
    for v in videos:
        dur = int(v.get("duration") or 0)
        age = v.get("age_days")
        subs = int(v.get("channel_subs") or 0)
        vpd = float(v.get("views_per_day") or 0)
        lang = str(v.get("language") or "Unknown")
        if dur < 480 or age is None or not (0 <= int(age) <= 7):
            continue
        if not (0 < subs <= 5000) or vpd < 3000:
            continue
        if not _is_faceless_candidate(v) or faceless_filter.is_legacy_police_or_bodycam(v, legacy_channel_ids=legacy_cids):
            continue
        f_res = faceless_filter.classify_faceless(v)
        signals.append({
            "faceless_status": f_res["status"],
            "faceless_reason": f_res["reason"],
            "faceless_source": v.get("faceless_source") or f_res["source"],
            "video_id": v.get("id"),
            "title": v.get("title") or "",
            "url": v.get("url") or f"https://www.youtube.com/watch?v={v.get('id')}",
            "channel_id": v.get("channel_id") or "",
            "channel_name": v.get("channel_name") or "",
            "language": lang,
            "category": v.get("category") or "",
            "format_tag": _detect_format_tag(v.get("title") or ""),
            "channel_age_days": v.get("channel_age_days"),
            "subs": subs,
            "age_days": int(age),
            "duration_min": round(dur / 60.0, 1),
            "views": int(v.get("view_count") or 0),
            "views_per_day": round(vpd),
            "multiplier": round(float(v.get("multiplier_8m") or v.get("multiplier") or 0), 2),
        })
    signals.sort(key=lambda x: (x["views_per_day"], -x["subs"]), reverse=True)
    return signals


def detect_niche_clusters(videos: list[dict]) -> list[dict]:
    """Detect topics where 2+ distinct young faceless channels (<=90d old, <=10k subs) break out in the SAME format within 7-14 days."""
    legacy_cids = faceless_filter.screen_legacy_police_channels(videos)
    groups: dict[tuple[str, str, str], dict[str, dict]] = defaultdict(dict)
    for v in videos:
        dur = int(v.get("duration") or 0)
        age = v.get("age_days")
        ch_age = v.get("channel_age_days")
        subs = int(v.get("channel_subs") or 0)
        vpd = float(v.get("views_per_day") or 0)
        lang = str(v.get("language") or "")
        cid = str(v.get("channel_id") or "")
        cat = str(v.get("category") or "Micro-Niches")
        if not cid or lang != "English" or cat == "AI Drama" or dur < 480 or age is None or not (0 <= int(age) <= 14):
            continue
        if ch_age is None or not (0 <= int(ch_age) <= 90):
            continue
        if not (0 < subs <= 10000) or vpd < 1000:
            continue
        if not _is_faceless_candidate(v) or faceless_filter.is_legacy_police_or_bodycam(v, legacy_channel_ids=legacy_cids):
            continue
        fmt_tag = _detect_format_tag(v.get("title") or "")
        for phrase in _topic_phrases(v.get("title") or ""):
            key = (cat, fmt_tag, phrase)
            cur = groups[key].get(cid)
            if cur is None or vpd > float(cur.get("views_per_day") or 0):
                groups[key][cid] = v

    clusters: list[dict] = []
    seen_video_sets: set[tuple[str, ...]] = set()
    seen_lead_vids: set[str] = set()
    for (cat, fmt_tag, phrase), by_ch in sorted(groups.items(), key=lambda kv: (-len(kv[1]), -sum(float(x.get("views_per_day") or 0) for x in kv[1].values()))):
        if len(by_ch) < 2:
            continue
        vids = sorted(by_ch.values(), key=lambda x: float(x.get("views_per_day") or 0), reverse=True)
        vid_sig = tuple(sorted(str(x.get("id") or "") for x in vids))
        lead_vid = str(vids[0].get("id") or "")
        if vid_sig in seen_video_sets or (lead_vid and lead_vid in seen_lead_vids):
            continue
        seen_video_sets.add(vid_sig)
        if lead_vid:
            seen_lead_vids.add(lead_vid)
        clusters.append({
            "label": "NEW NICHE CLUSTER",
            "category": cat,
            "format_tag": fmt_tag,
            "phrase": phrase,
            "channel_count": len(by_ch),
            "avg_views_per_day": round(sum(float(x.get("views_per_day") or 0) for x in vids) / len(vids)),
            "channels": [x.get("channel_name") or "" for x in vids[:5]],
            "examples": [
                {
                    "video_id": x.get("id"),
                    "title": x.get("title") or "",
                    "channel_name": x.get("channel_name") or "",
                    "channel_age_days": int(x.get("channel_age_days") or 0),
                    "subs": int(x.get("channel_subs") or 0),
                    "age_days": int(x.get("age_days") or 0),
                    "views_per_day": round(float(x.get("views_per_day") or 0)),
                    "url": x.get("url") or f"https://www.youtube.com/watch?v={x.get('id')}",
                }
                for x in vids[:3]
            ],
        })
    return clusters[:20]


def load_tg_config() -> tuple[str, str]:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    env_p = BASE / ".env"
    if (not token or not chat_id) and env_p.exists():
        for line in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.split("#", 1)[0].strip().strip('"').strip("'")
            if k == "TELEGRAM_BOT_TOKEN" and not token:
                token = v
            elif k == "TELEGRAM_CHAT_ID" and not chat_id:
                chat_id = v
    return token, chat_id


def send_tg(token: str, chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "false",
    }).encode("utf-8")
    try:
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status == 200
    except Exception:
        return False


def main() -> int:
    token, chat_id = load_tg_config()
    if not token or not chat_id:
        print("Telegram alerts skipped: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env")
        return 0

    sent: set[str] = set()
    if SENT_PATH.exists():
        try:
            sent = set(json.loads(SENT_PATH.read_text(encoding="utf-8")))
        except Exception:
            sent = set()
    sent_videos: set[str] = _extract_sent_videos(sent)
    sent_baby_videos: set[str] = _extract_sent_baby_videos(sent)
    seen_vids_this_run: set[str] = set(sent_videos)
    seen_baby_vids_this_run: set[str] = set(sent_baby_videos)

    new_alerts: list[tuple[str, str]] = []
    queue_path = BASE / "logs" / "telegram_queue.json"
    pending_queue: list[dict] = []
    if queue_path.exists():
        try:
            qraw = json.loads(queue_path.read_text(encoding="utf-8"))
            if isinstance(qraw, list):
                pending_queue = [x for x in qraw if isinstance(x, dict) and x.get("key") and x.get("msg")]
        except Exception:
            pending_queue = []

    # Fail CLOSED: if stage3_signals.json is missing or corrupt, send 0 unverified alerts!
    stage3_allowed_early: set[str] = set()
    stage3_allowed_baby: set[str] = set()
    stage3_active_baby_vids: dict[str, set[str]] = {}
    stage3_active_baby_by_pair: dict[tuple[str, str], dict] = {}
    s3_ok = False
    s3_p = BASE / "stage3_signals.json"
    if s3_p.exists():
        try:
            s3 = json.loads(s3_p.read_text(encoding="utf-8"))
            eb_active = ((s3.get("tracks") or {}).get("early_baby") or {}).get("active") or []
            stage3_allowed_early = {str(x.get("video_id")) for x in eb_active if x.get("kind") == "early_video" and x.get("video_id")}
            for x in eb_active:
                if x.get("kind") == "baby_channel" and x.get("channel_id"):
                    if str(x.get("faceless_status") or "").upper() != faceless_filter.STATUS_CONFIRMED:
                        continue
                    cid_s = str(x.get("channel_id"))
                    vid_s = str(x.get("video_id") or x.get("top_video_id") or "")
                    stage3_allowed_baby.add(cid_s)
                    if vid_s:
                        stage3_active_baby_vids.setdefault(cid_s, set()).add(vid_s)
                        stage3_active_baby_by_pair[(cid_s, vid_s)] = x
            s3_ok = True
        except Exception:
            s3_ok = False

    if not s3_ok:
        print("Telegram alerts skipped: stage3_signals.json missing or unreadable (fail closed)")
        return 0

    # Load real multi-frame visual audit evidence by exact video_id (0 extra API calls)
    visual_by_id: dict[str, dict] = {}
    fmt_hist_path = BASE / "format_history_local.json"
    if fmt_hist_path.exists():
        try:
            fh = json.loads(fmt_hist_path.read_text(encoding="utf-8"))
            for row in (fh.get("history") or []) + (fh.get("rows") or []):
                if isinstance(row, dict) and row.get("id") and row.get("model"):
                    visual_by_id[str(row["id"])] = row
        except Exception:
            pass

    def _vid_id_from_url(url: str) -> str:
        m = re.search(r"(?:v=|youtu\.be/)([\w-]{11})", url or "")
        return m.group(1) if m else ""

    def _extract_vid_from_msg(msg: str) -> str:
        for ln in (msg or "").splitlines():
            clean_ln = re.sub(r"<[^>]+>", "", ln).strip()
            if clean_ln.startswith("🔗 "):
                return _vid_id_from_url(clean_ln[2:].strip())
        return _vid_id_from_url(msg or "")

    # Read pre-computed early_radar.json (generated by early_radar_gen.py BEFORE Stage 3!).
    # Filter ALL signals by Stage 3 FIRST, then apply the 5-per-run send cap with queue persistence.
    def _is_baby_visually_confirmed(vid_id: str) -> bool:
        vis = visual_by_id.get(vid_id)
        return bool(
            vis
            and vis.get("model")
            and faceless_filter.classify_faceless(vis)["status"] == faceless_filter.STATUS_CONFIRMED
        )

    # 1. Build genuinely sendable Baby alerts FIRST (both queued and newly qualified) so ONLY
    #    actually sendable Baby alerts displace EARLY/Cluster alerts for the same video.
    baby_alerts: list[tuple[str, str]] = []
    sendable_baby_vids: set[str] = set()
    for qitem in pending_queue:
        qk = str(qitem["key"])
        qmsg = str(qitem["msg"])
        if not qk.startswith("baby:") or qk in sent:
            continue
        q_cid = qk.split(":", 1)[1]
        qvid = _extract_vid_from_msg(qmsg)
        if not qvid or (q_cid, qvid) not in stage3_active_baby_by_pair:
            continue
        if qvid in seen_baby_vids_this_run or not _is_baby_visually_confirmed(qvid):
            continue
        sendable_baby_vids.add(qvid)

    # Prefer unified 22-language baby_early_22lang from predicted_niches.json.
    # When explicitly present as [], do NOT fall back to the legacy 35-day baby_breakouts.json list!
    pred_p = BASE / "predicted_niches.json"
    pred_data_cache = json.loads(pred_p.read_text(encoding="utf-8")) if pred_p.exists() else {}
    baby_22 = pred_data_cache.get("baby_early_22lang")
    if isinstance(baby_22, list):
        for b in baby_22:
            ch_id = str(b.get("channel_id") or "")
            b_vid = str(b.get("video_id") or _vid_id_from_url(b.get("url") or ""))
            if (ch_id, b_vid) not in stage3_active_baby_by_pair or faceless_filter.is_legacy_police_or_bodycam(b):
                continue
            ch_age = b.get("channel_age_days")
            v_age = b.get("age_days")
            views = int(b.get("view_count") or 0)
            vel_7d = float(b.get("views_7d_velocity") or 0)
            if ch_age is None or not (0 <= int(ch_age) <= 30):
                continue
            if v_age is None or not (0 <= int(v_age) <= 7):
                continue
            if views < 25000 and vel_7d < 5000:
                continue
            if not _is_baby_visually_confirmed(b_vid):
                continue
            key = f"baby:{ch_id}"
            # Confirmed Baby is NEVER dropped by an earlier non-Baby (early/cluster/pivot) alert for the same video!
            if key in sent or (b_vid and b_vid in seen_baby_vids_this_run):
                continue
            if b_vid:
                seen_baby_vids_this_run.add(b_vid)
                seen_vids_this_run.add(b_vid)
                sendable_baby_vids.add(b_vid)
            sparse_tag = " · EARLY (1-4v)" if b.get("early_sparse_catalog") else ""
            msg = (
                f"🚀 <b>NEW BABY BREAKOUT ({ch_age}d ch · {v_age}d vid · {b.get('language', 'Unknown')}{sparse_tag})</b>\n"
                f"<b>{b.get('channel_name')}</b> · {int(b.get('subs') or 0):,} subs · {int(b.get('video_count') or 0)} vids\n"
                f"🔥 <b>{views:,} views</b> ({int(vel_7d):,}/d · {b.get('duration_min')}m) · ⚡ {b.get('format_label', 'Long-Form')}\n"
                f"🎬 {b.get('title')}\n"
                f"🔗 {b.get('url')}"
            )
            baby_alerts.append((key, msg))
    else:
        baby_p = BASE / "baby_breakouts.json"
        if baby_p.exists():
            bdata = json.loads(baby_p.read_text(encoding="utf-8"))
            for b in bdata.get("channels", []):
                ch_id = str(b.get("channel_id") or "")
                b_vid = str(b.get("top_video_id") or b.get("video_id") or _vid_id_from_url(b.get("top_video_url") or ""))
                if (ch_id, b_vid) not in stage3_active_baby_by_pair:
                    continue
                if not _is_baby_visually_confirmed(b_vid):
                    continue
                key = f"baby:{ch_id}"
                if key in sent or (b_vid and b_vid in seen_baby_vids_this_run):
                    continue
                if (b.get("top_video_views") or 0) >= 25000 and (b.get("age_days") or 99) <= 30:
                    if b_vid:
                        seen_baby_vids_this_run.add(b_vid)
                        seen_vids_this_run.add(b_vid)
                        sendable_baby_vids.add(b_vid)
                    msg = (
                        f"🚀 <b>NEW BABY BREAKOUT ({b.get('age_days')}d old)</b>\n"
                        f"<b>{b.get('channel_name')}</b> · {b.get('subs'):,} subs · {b.get('video_count')} vids\n"
                        f"🔥 <b>{b.get('top_video_views'):,} views</b> ({b.get('top_video_min')}m) · ⚡ {b.get('format_signal', 'Long-Form')}\n"
                        f"🎬 {b.get('top_video_title')}\n"
                        f"🔗 {b.get('top_video_url')}"
                    )
                    baby_alerts.append((key, msg))

    # 2. Build EARLY and Cluster alerts (displaced ONLY if a genuinely sendable Baby exists for that video)
    if EARLY_OUT_PATH.exists():
        try:
            edata = json.loads(EARLY_OUT_PATH.read_text(encoding="utf-8"))
        except Exception:
            edata = {}
        for e in edata.get("early_signals") or []:
            vid_id = str(e.get("video_id") or "")
            if vid_id not in stage3_allowed_early:
                continue
            key = f"early:{vid_id}"
            if key in sent or (vid_id and (vid_id in seen_vids_this_run or vid_id in sendable_baby_vids)):
                continue
            if vid_id:
                seen_vids_this_run.add(vid_id)
            msg = (
                f"⚡ <b>EARLY ({e.get('age_days')}d · {e.get('subs'):,} subs)</b>\n"
                f"<b>{e.get('channel_name')}</b> · {e.get('category')}\n"
                f"🔥 <b>{e.get('views_per_day'):,} views/day</b> ({e.get('views'):,} total · {e.get('duration_min')}m)\n"
                f"🎬 {e.get('title')}\n"
                f"🔗 {e.get('url')}"
            )
            new_alerts.append((key, msg))

        # Restore verified NEW NICHE CLUSTER alerts (non-legacy, young channels, strong velocity)
        for c in edata.get("niche_clusters") or []:
            cat = str(c.get("category") or "")
            if cat in ("Bodycam", "AI Drama"):
                continue
            ch_cnt = int(c.get("channel_count") or 0)
            avg_vpd = float(c.get("avg_views_per_day") or 0)
            examples = c.get("examples") or []
            if ch_cnt < 2 or avg_vpd < 1000 or not examples:
                continue
            if any((ex.get("channel_age_days") or 999) > 90 for ex in examples):
                continue
            phrase = str(c.get("phrase") or "").strip()
            if not phrase or NON_FACELESS_RE.search(f"{cat} {phrase} {' '.join(c.get('channels') or [])}"):
                continue
            key = f"cluster:{cat}:{phrase}"
            ex0 = examples[0]
            ex0_vid = str(ex0.get("video_id") or _vid_id_from_url(ex0.get("url") or ""))
            if key in sent or (ex0_vid and (ex0_vid in seen_vids_this_run or ex0_vid in sendable_baby_vids)):
                continue
            if ex0_vid:
                seen_vids_this_run.add(ex0_vid)
            ch_list = ", ".join((c.get("channels") or [])[:3])
            msg = (
                f"🧩 <b>NEW NICHE CLUSTER ({ch_cnt} young channels · {cat})</b>\n"
                f"Topic: <b>{phrase}</b> · avg <b>{int(avg_vpd):,} views/day</b>\n"
                f"Channels: {ch_list}\n"
                f"🎬 {ex0.get('title', phrase)}\n"
                f"🔗 {ex0.get('url', '')}"
            )
            new_alerts.append((key, msg))

    new_alerts.extend(baby_alerts)

    # Merge existing queue + newly qualified Stage 3 alerts (dedup by key AND video ID, preserving confirmed Baby)
    # Re-validate queued Baby alerts against CURRENT Stage 3 active list & exact video_id!
    combined_alerts: list[tuple[str, str]] = []
    seen_q_keys: set[str] = set()
    seen_q_vids: set[str] = set(sent_videos)
    seen_q_baby_vids: set[str] = set(sent_baby_videos)
    for qitem in pending_queue:
        qk = str(qitem["key"])
        qmsg = str(qitem["msg"])
        qvid = _extract_vid_from_msg(qmsg)
        if qk in sent or qk in seen_q_keys:
            continue
        if qk.startswith("baby:"):
            q_cid = qk.split(":", 1)[1]
            if not qvid or (q_cid, qvid) not in stage3_active_baby_by_pair:
                continue
            if qvid in seen_q_baby_vids:
                continue
            vis_q = visual_by_id.get(qvid)
            if vis_q and faceless_filter.classify_faceless(vis_q)["status"] == faceless_filter.STATUS_REJECTED:
                continue
            seen_q_baby_vids.add(qvid)
            seen_q_vids.add(qvid)
        else:
            if qvid and (qvid in seen_q_vids or qvid in sendable_baby_vids):
                continue
            if qvid:
                seen_q_vids.add(qvid)
        seen_q_keys.add(qk)
        combined_alerts.append((qk, qmsg))
    for k, m in new_alerts:
        if k in sent or k in seen_q_keys:
            continue
        mvid = _extract_vid_from_msg(m)
        if k.startswith("baby:"):
            if mvid and mvid in seen_q_baby_vids:
                continue
            if mvid:
                seen_q_baby_vids.add(mvid)
                seen_q_vids.add(mvid)
        else:
            if mvid and mvid in seen_q_vids:
                continue
            if mvid:
                seen_q_vids.add(mvid)
        seen_q_keys.add(k)
        combined_alerts.append((k, m))
    new_alerts = combined_alerts

    pred_p = BASE / "predicted_niches.json"
    if pred_p.exists():
        pdata = json.loads(pred_p.read_text(encoding="utf-8"))
        for p in pdata.get("pivot_breakouts", []):
            if faceless_filter.is_legacy_police_or_bodycam(p):
                continue
            p_vid = str(p.get("video_id") or _vid_id_from_url(p.get("url") or ""))
            key = f"pivot:{p_vid}"
            if key in sent or key in seen_q_keys or (p_vid and p_vid in seen_q_vids):
                continue
            if (p.get("sniper_score") or 0) >= 90 and (p.get("outlier") or 0) >= 10 and p.get("monetized"):
                seen_q_keys.add(key)
                if p_vid:
                    seen_q_vids.add(p_vid)
                msg = (
                    f"🔄 <b>PIVOT BREAKOUT ({p.get('outlier')}x · $ Monetized)</b>\n"
                    f"<b>{p.get('channel_name')}</b> ({p.get('subscribers'):,} subs)\n"
                    f"🔥 <b>{p.get('views'):,} views</b> ({p.get('duration_min')}m) · 🎯 {p.get('sniper_score')}/100\n"
                    f"🎬 {p.get('title')}\n"
                    f"🔗 {p.get('url')}"
                )
                new_alerts.append((key, msg))

    sent_now = 0
    face_cache_path = BASE / "logs" / "faceless_alert_cache.json"
    today_str = datetime.now().strftime("%Y-%m-%d")
    face_cache: dict = {}
    if face_cache_path.exists():
        try:
            face_cache = json.loads(face_cache_path.read_text(encoding="utf-8"))
        except Exception:
            face_cache = {}
    if face_cache.get("_date") != today_str:
        face_cache["_date"] = today_str
        face_cache["_used"] = 0

    import discover
    gkey = discover.load_gemini_key()

    def verify_faceless_for_alert(alert_key: str, meta: dict) -> tuple[bool, str]:
        nonlocal face_cache
        cache_id = meta.get("cache_id") or alert_key
        vid_id = str(meta.get("video_id") or "")

        # 0. Baby alerts require exact (channel_id, video_id) match in live CONFIRMED Stage3 + real video visual audit.
        #    NEVER confirm Baby via thumbnail audit or face_cache!
        if alert_key.startswith("baby:"):
            b_cid = alert_key.split(":", 1)[1]
            if not vid_id or (b_cid, vid_id) not in stage3_active_baby_by_pair:
                return False, "REJECTED"
            vis = visual_by_id.get(vid_id)
            if vis and vis.get("model"):
                v_st = faceless_filter.classify_faceless(vis)["status"]
                if v_st == faceless_filter.STATUS_CONFIRMED:
                    return True, "CONFIRMED"
                if v_st == faceless_filter.STATUS_REJECTED:
                    return False, "REJECTED"
            s3_item = stage3_active_baby_by_pair.get((b_cid, vid_id))
            if s3_item and s3_item.get("model"):
                s_st = faceless_filter.classify_faceless(s3_item)["status"]
                if s_st == faceless_filter.STATUS_CONFIRMED:
                    return True, "CONFIRMED"
                if s_st == faceless_filter.STATUS_REJECTED:
                    return False, "REJECTED"
            return False, "UNVERIFIED"

        cached = face_cache.get(cache_id)
        if isinstance(cached, dict) and cached.get("status") in ("CONFIRMED", "REJECTED"):
            return cached["status"] == "CONFIRMED", cached["status"]
        # Fast regex gate first (0 API cost)
        blob = f"{meta.get('name', '')} {meta.get('title', '')}"
        if NON_FACELESS_RE.search(blob):
            face_cache[cache_id] = {"status": "REJECTED", "date": today_str}
            return False, "REJECTED"
        if not gkey or int(face_cache.get("_used") or 0) >= 10:
            return False, "UNVERIFIED"
        sample_vids = meta.get("sample_vids") or []
        if not sample_vids:
            return False, "INSUFFICIENT_DATA"
        face_cache["_used"] = int(face_cache.get("_used") or 0) + 1
        res = discover.ai_audit_faceless_channel(
            {
                "name": meta.get("name", ""),
                "language": "English",
                "category": meta.get("category", ""),
                "sample_vids": sample_vids,
            },
            gkey,
        )
        status = str(res.get("status") or "UNVERIFIED").upper()
        if status in ("CONFIRMED", "REJECTED"):
            face_cache[cache_id] = {"status": status, "date": today_str}
            return status == "CONFIRMED", status
        return False, status

    remaining_queue: list[dict] = []
    for idx, (key, msg) in enumerate(new_alerts):
        if sent_now >= 5:
            q_entry = {"key": key, "msg": msg}
            q_vid = _extract_vid_from_msg(msg)
            if q_vid:
                q_entry["video_id"] = q_vid
            remaining_queue.append(q_entry)
            continue
        # Build lightweight metadata for faceless verification from alert text
        title_line = ""
        name_line = ""
        url_line = ""
        for ln in msg.splitlines():
            clean_ln = re.sub(r"<[^>]+>", "", ln).strip()
            if clean_ln.startswith("🎬 "):
                title_line = clean_ln[2:].strip()
            elif clean_ln.startswith("🔗 "):
                url_line = clean_ln[2:].strip()
            elif not name_line and "·" in clean_ln and not clean_ln.startswith(("⚡", "🧩", "🚀", "🔄", "🔥", "Topic:")):
                name_line = clean_ln.split("·")[0].strip()
        vid_id = _vid_id_from_url(url_line)
        if key.startswith("baby:"):
            if vid_id and vid_id in sent_baby_videos:
                continue
        elif vid_id and vid_id in sent_videos:
            continue
        sample_vids = [(vid_id, title_line)] if vid_id else []
        ok_face, face_status = verify_faceless_for_alert(
            key,
            {"cache_id": vid_id or key, "video_id": vid_id, "name": name_line, "title": title_line, "sample_vids": sample_vids},
        )
        if not ok_face:
            if face_status in ("API_ERROR", "UNVERIFIED"):
                q_entry = {"key": key, "msg": msg}
                if vid_id:
                    q_entry["video_id"] = vid_id
                remaining_queue.append(q_entry)
            continue
        if send_tg(token, chat_id, msg + "\n✅ Faceless verified"):
            sent.add(key)
            if vid_id:
                sent.add(f"vid:{vid_id}")
                sent_videos.add(vid_id)
                if key.startswith("baby:"):
                    sent.add(f"baby_vid:{vid_id}")
                    sent_baby_videos.add(vid_id)
            sent_now += 1
        else:
            q_entry = {"key": key, "msg": msg}
            if vid_id:
                q_entry["video_id"] = vid_id
            remaining_queue.append(q_entry)
    try:
        face_cache_path.parent.mkdir(exist_ok=True)
        face_cache_path.write_text(json.dumps(face_cache, indent=2), encoding="utf-8")
        queue_path.parent.mkdir(exist_ok=True)
        queue_path.write_text(json.dumps(remaining_queue, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass

    SENT_PATH.write_text(json.dumps(sorted(sent), indent=2), encoding="utf-8")
    print(f"Telegram alerts sent: {sent_now} | queued={len(remaining_queue)} (total tracked sent={len(sent)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
