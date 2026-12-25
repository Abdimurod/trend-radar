#!/usr/bin/env python3
"""NichePulse Public Telegram Niche-Channel Watcher.

Automatically reads public Telegram YouTube-niche channels (via https://t.me/s/<username>),
extracts newly posted YouTube channel/video links AND text-only niche breakdowns
(e.g. @DailyYTNiches), audits them via NichePulse analyzer.py, and forwards ONLY
qualifying enterable niches/channels to @nichepulse_murod_bot (zero duplicates).
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import urllib.request
from pathlib import Path

import analyzer
import telegram_alerts as tg

BASE = Path(__file__).resolve().parent
STATE_PATH = BASE / "logs" / "tg_watched_seen.json"

PUBLIC_TG_CHANNELS = [
    "DailyYTNiches",
    "YouTubeAutomationSecret",
    "stepanets_youtube",
    "youtubeleaders",
    "blackquery",
    "youtubeautomation",
    "yt_niches",
]

# Strict enterability gates ("shartlarga to'g'ri kelsa ko'rsatsin")
MIN_OVERALL_SCORE = 55
MIN_ROOM_SCORE = 60
MIN_HITS_50K = 3
MIN_SAMPLE_SIZE = 10


def fetch_public_tg_posts(username: str) -> list[str]:
    url = f"https://t.me/s/{username}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as r:
            raw_html = r.read().decode("utf-8", errors="ignore")
    except Exception:
        return []
    blocks = re.findall(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', raw_html, re.S)
    cleaned = []
    for b in blocks[-15:]:
        txt = re.sub(r"<br\s*/?>", "\n", b)
        txt = re.sub(r"<[^>]+>", " ", txt)
        txt = html_lib.unescape(txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        if txt:
            cleaned.append(txt)
    return cleaned


def extract_yt_links(text: str) -> list[str]:
    urls = re.findall(r"https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/[^\s\"'<>]+", text)
    clean = []
    for u in urls:
        u = u.rstrip(".,);]")
        if u not in clean:
            clean.append(u)
    # Also extract channel names from "ChannelName has 9.78K subscribers" style posts
    for m in re.finditer(r"([A-Z][A-Za-z0-9 &'\-]{2,35})\s+has\s+[\d.,]+[KM]?\s+sub", text):
        name = m.group(1).strip()
        if name and name not in clean:
            clean.append(name)
    return clean


def extract_niche_query(text: str) -> str | None:
    """Extract a clean 3-6 word YouTube niche search query from text-only niche posts."""
    low = text.lower()
    # Must look like a niche/channel breakdown post, not a promo/article
    signals = ("subscriber", "total views", "rpm", "format:", "the channel creates", "exploring ", "niche")
    if sum(1 for s in signals if s in low) < 2:
        return None
    if "youtube.com" in low or "youtu.be" in low:
        return None

    patterns = [
        r"the channel (?:creates|makes|posts|focuses on|covers|tells|explores)\s+([^.!\n>]{10,85})",
        r"exploring\s+([^.!\n>]{10,75})",
        r"each upload explores\s+([^.!\n>]{8,70})",
        r"niche\s*[:\-]\s*([^.!\n>]{6,65})",
    ]
    raw_phrase = ""
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            raw_phrase = m.group(1).strip()
            break
    if not raw_phrase:
        return None

    # Clean filler words and trim to 5-6 meaningful words
    raw_phrase = re.split(r"\b(?:Format|Would they|You're welcome|Want our|DM )\b", raw_phrase, flags=re.I)[0]
    raw_phrase = re.sub(r"[^A-Za-z0-9\s\-']", " ", raw_phrase)
    words = [w for w in raw_phrase.split() if len(w) > 1]
    if len(words) < 2:
        return None
    return " ".join(words[:6]).strip()


def _post_id(src_ch: str, text: str) -> str:
    h = hashlib.sha1(f"{src_ch}:{text[:180]}".encode("utf-8", errors="ignore")).hexdigest()[:14]
    return f"post:{src_ch}:{h}"


def main() -> int:
    token, chat_id = tg.load_tg_config()
    if not token or not chat_id:
        print("Telegram watcher skipped: missing token/chat_id")
        return 0

    STATE_PATH.parent.mkdir(exist_ok=True)
    seen: set[str] = set()
    if STATE_PATH.exists():
        try:
            seen = set(json.loads(STATE_PATH.read_text(encoding="utf-8")))
        except Exception:
            seen = set()

    found_links: list[tuple[str, str]] = []
    found_niches: list[tuple[str, str, str]] = []  # (src_ch, post_key, niche_query)

    for ch in PUBLIC_TG_CHANNELS:
        posts = fetch_public_tg_posts(ch)
        for p in posts:
            links = extract_yt_links(p)
            if links:
                for link in links:
                    if link not in seen:
                        found_links.append((ch, link))
            else:
                pkey = _post_id(ch, p)
                if pkey not in seen:
                    q = extract_niche_query(p)
                    if q:
                        found_niches.append((ch, pkey, q))

    sent_cnt = 0

    # 1. Audit explicit YouTube channel/video links
    for src_ch, link in found_links[:4]:
        seen.add(link)
        try:
            d = analyzer.analyze_url(link)
            if not d.get("ok") or d.get("faceless_ok") is not True or d.get("faceless_status") != "CONFIRMED":
                continue
            m = d.get("market_audit") or {}
            score = int(m.get("overall_score") or 0)
            room = int(m.get("room_score") or 0)
            if score < MIN_OVERALL_SCORE or room < MIN_ROOM_SCORE:
                continue
            msg = (
                f"📡 <b>TG CHANNEL FIND (from @{src_ch})</b>\n"
                f"🎯 <b>{d.get('title')}</b> ({d.get('handle')})\n"
                f"👥 {d.get('subscribers', 0):,} subs · 📅 {d.get('age_days', '-')}d · "
                f"{'✅ Monetized' if d.get('monetized') else '⚠️ No Ads'}\n"
                f"📊 Market Audit: <b>{score}/100 ({m.get('verdict', '-')})</b> · Room {room}%\n"
                f"🔗 {d.get('url')}\n"
                f"➕ <code>/add {d.get('handle') or d.get('url')}</code>"
            )
            if tg.send_tg(token, chat_id, msg):
                sent_cnt += 1
        except Exception:
            continue

    # 2. Audit text-only niche posts (e.g. @DailyYTNiches) via 50-video Niche Analyzer
    for src_ch, pkey, query in found_niches[:3]:
        seen.add(pkey)
        try:
            res = analyzer.analyze_niche(query, lang_code="en")
            if not res.get("ok"):
                continue
            score = int(res.get("overall_score") or 0)
            room = int(res.get("room_score") or 0)
            hits50k = int(res.get("hits_50k") or 0)
            sample = int(res.get("sample_size") or 0)
            new_pct = int(res.get("new_channel_pct") or 0)
            if (
                sample < MIN_SAMPLE_SIZE
                or score < MIN_OVERALL_SCORE
                or room < MIN_ROOM_SCORE
                or hits50k < MIN_HITS_50K
            ):
                continue
            top_vids = res.get("top_videos") or []
            verified_top = None
            for tv in top_vids[:3]:
                tv_url = tv.get("url") or ""
                if not tv_url:
                    continue
                try:
                    vd = analyzer.analyze_url(tv_url)
                except Exception:
                    continue
                if vd.get("ok") and vd.get("faceless_ok") is True and vd.get("faceless_status") == "CONFIRMED":
                    verified_top = (tv, vd)
                    break
            if not verified_top:
                continue
            tv, vd = verified_top
            ex_line = f"\n🏆 Top (✅ Faceless verified): <b>{tv.get('channel')}</b> ({tv.get('views', 0):,} views) · {tv.get('url', '')}"
            msg = (
                f"📡 <b>TG NICHE VERIFIED (from @{src_ch})</b>\n"
                f"🔎 <b>{query}</b>\n"
                f"📊 Score: <b>{score}/100 ({res.get('verdict', '-')})</b>\n"
                f"🔥 50K+ Hits: <b>{hits50k}/{sample}</b> · 🚀 New &lt;6mo: <b>{new_pct}%</b> · 🟢 Open Room: <b>{room}%</b>"
                f"{ex_line}"
            )
            if tg.send_tg(token, chat_id, msg):
                sent_cnt += 1
        except Exception:
            continue

    try:
        tmp_path = STATE_PATH.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(sorted(seen), indent=2), encoding="utf-8")
        tmp_path.replace(STATE_PATH)
    except PermissionError:
        try:
            STATE_PATH.write_text(json.dumps(sorted(seen), indent=2), encoding="utf-8")
        except Exception as exc:
            print(f"TG Channel Watcher warning: could not persist seen state ({exc})")
    print(
        f"TG Channel Watcher complete: scanned={len(PUBLIC_TG_CHANNELS)} channels | "
        f"new_links={len(found_links)} | new_niches={len(found_niches)} | alerts_sent={sent_cnt}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
