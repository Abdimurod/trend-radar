#!/usr/bin/env python3
"""NichePulse Public Telegram Niche-Channel Watcher.

Automatically reads public Telegram YouTube-niche channels (via https://t.me/s/<username>),
extracts newly posted YouTube channel/video links, audits them via NichePulse analyzer.py,
and forwards qualifying findings to @nichepulse_murod_bot (zero duplicates).
"""

from __future__ import annotations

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


def fetch_public_tg_posts(username: str) -> list[str]:
    url = f"https://t.me/s/{username}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as r:
            html = r.read().decode("utf-8", errors="ignore")
    except Exception:
        return []
    blocks = re.findall(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', html, re.S)
    cleaned = []
    for b in blocks[-15:]:
        txt = re.sub(r"<br\s*/?>", "\n", b)
        txt = re.sub(r"<[^>]+>", " ", txt)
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
    for ch in PUBLIC_TG_CHANNELS:
        posts = fetch_public_tg_posts(ch)
        for p in posts:
            for link in extract_yt_links(p):
                if link not in seen:
                    found_links.append((ch, link))

    sent_cnt = 0
    for src_ch, link in found_links[:4]:
        seen.add(link)
        try:
            d = analyzer.analyze_url(link)
            if not d.get("ok") or not d.get("faceless_ok"):
                continue
            m = d.get("market_audit") or {}
            msg = (
                f"📡 <b>TG CHANNEL FIND (from @{src_ch})</b>\n"
                f"🎯 <b>{d.get('title')}</b> ({d.get('handle')})\n"
                f"👥 {d.get('subscribers', 0):,} subs · 📅 {d.get('age_days', '-')}d · "
                f"{'✅ Monetized' if d.get('monetized') else '⚠️ No Ads'}\n"
                f"📊 Market Audit: <b>{m.get('overall_score', '-')}/100 ({m.get('verdict', '-')})</b>\n"
                f"🔗 {d.get('url')}\n"
                f"➕ <code>/add {d.get('handle') or d.get('url')}</code>"
            )
            if tg.send_tg(token, chat_id, msg):
                sent_cnt += 1
        except Exception:
            continue

    STATE_PATH.write_text(json.dumps(sorted(seen), indent=2), encoding="utf-8")
    print(f"TG Channel Watcher complete: scanned={len(PUBLIC_TG_CHANNELS)} channels | new_links={len(found_links)} | alerts_sent={sent_cnt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
