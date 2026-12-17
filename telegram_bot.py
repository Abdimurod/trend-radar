#!/usr/bin/env python3
"""NichePulse Interactive Telegram Bot (@nichepulse_murod_bot).

Forward ANY Telegram post (with YouTube URL, @handle, or channel name) or send a link directly.
The bot automatically runs NichePulse analyzer.py and replies with:
  - Channel stats (Subs, Age, Monetization, Median, Avg length)
  - Market Audit (Score/100, Verdict, Demand, Openness, Same-Format Competitors)
  - Top 3 videos & Viewstats link
Send `/add <url or @handle>` to add any channel directly to NichePulse Radar.
"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

import analyzer
import telegram_alerts as tg

BASE = Path(__file__).resolve().parent
OFFSET_PATH = BASE / "logs" / "tg_bot_offset.txt"


def extract_target(text: str) -> str:
    if not text:
        return ""
    m_url = re.search(r"https?://(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/[^\s]+", text)
    if m_url:
        return m_url.group(0).rstrip(".,);]")
    m_handle = re.search(r"@[A-Za-z0-9_.-]{3,40}", text)
    if m_handle:
        return m_handle.group(0)
    # Try "ChannelName has X subscribers" pattern from forwarded niche posts
    m_has = re.search(r"([A-Z][A-Za-z0-9 &'\-]{2,35})\s+has\s+[\d.,]+[KM]?\s+sub", text)
    if m_has:
        return m_has.group(1).strip()
    first_line = text.strip().splitlines()[0].strip()
    return first_line[:60]


def format_audit_reply(d: dict) -> str:
    if not d.get("ok"):
        return f"❌ Audit failed: {d.get('error', 'Not found')}"
    mon = "✅ Monetized" if d.get("monetized") is True else ("⚠️ No Ads" if d.get("monetized") is False else "❓ Unknown")
    face = "✅ Faceless" if d.get("faceless_ok") else "❌ Not Faceless"
    avg_m = round((d.get("avg_duration_sec") or 0) / 60, 1)
    m = d.get("market_audit") or {}
    score = m.get("overall_score", "-")
    verdict = m.get("verdict", "-")
    v_icon = "🟢" if isinstance(score, int) and score >= 65 else ("🟡" if isinstance(score, int) and score >= 45 else "🔴")
    handle = d.get("handle") or ""
    vs_path = handle if handle.startswith("@") else f"channel/{d.get('channel_id', '')}"

    lines = [
        f"🎯 <b>{d.get('title')}</b> ({handle})",
        f"{face} · {mon} · ⏱️ {avg_m}m avg ({d.get('long_form_pct', 0)}% 8m+)",
        f"👥 {d.get('subscribers', 0):,} subs · 📅 {d.get('age_days', '-')}d old · 🎬 {d.get('video_count', 0)} vids · 📊 Median {d.get('median_views', 0):,}",
    ]
    if m.get("sample_videos"):
        lines.append(
            f"\n{v_icon} <b>Market Audit ({m.get('topic', '')}): {score}/100 · {verdict}</b>\n"
            f"🔥 Demand: {m.get('demand_score', 0)}/100 ({m.get('hits_50k', 0)}/{m.get('sample_videos', 0)} hits 50K+)\n"
            f"🟢 Openness: {m.get('openness_score', 0)}/100 ({m.get('small_ch_pct', 0)}% &lt;50K ch)"
        )
    vids = (d.get("top_videos") or [])[:3]
    if vids:
        lines.append("\n<b>Top Videos:</b>")
        for i, v in enumerate(vids, 1):
            lines.append(f"{i}. {v.get('views', 0):,}v ({round((v.get('duration') or 0)/60, 1)}m) — {v.get('title', '')[:55]}")
    lines.append(f"\n🔗 YouTube: {d.get('url')}")
    lines.append(f"📈 Viewstats: https://www.viewstats.com/{vs_path}")
    lines.append(f"➕ Radar ga qo'shish: <code>/add {handle or d.get('url')}</code>")
    return "\n".join(lines)


def handle_message(token: str, allowed_chat: str, msg: dict) -> None:
    chat_id = str(msg.get("chat", {}).get("id", ""))
    if not chat_id or (allowed_chat and chat_id != allowed_chat):
        return
    raw_text = (msg.get("text") or msg.get("caption") or "").strip()
    if not raw_text:
        return
    if raw_text.startswith("/start"):
        tg.send_tg(
            token,
            chat_id,
            "👋 <b>NichePulse Bot tayyor!</b>\n\n"
            "Menga istalgan YouTube kanal/video linkini yuboring yoki Telegram kanallardagi nisha postini <b>Forward</b> qiling — 5 soniyada to'liq audit qilib beraman.\n"
            "Radar bazasiga qo'shish uchun: <code>/add @handle</code>",
        )
        return

    if raw_text.startswith("/add "):
        target = extract_target(raw_text[5:].strip())
        tg.send_tg(token, chat_id, f"⏳ Bazaga qo'shilmoqda: <b>{target}</b>...")
        try:
            d = analyzer.analyze_url(target)
            if not d.get("ok"):
                tg.send_tg(token, chat_id, f"❌ Topilmadi: {d.get('error')}")
                return
            payload = json.dumps({
                "name": d["title"],
                "handle": d["handle"],
                "channel_id": d["channel_id"],
                "category": "Micro-Niches",
                "language": "English",
            }).encode("utf-8")
            req = urllib.request.Request(
                "http://127.0.0.1:8080/api/add-channel",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                res = json.loads(r.read().decode("utf-8"))
            if res.get("ok"):
                tg.send_tg(token, chat_id, f"✅ <b>{d['title']}</b> NichePulse Radar bazasiga qo'shildi!")
            else:
                tg.send_tg(token, chat_id, f"⚠️ {res.get('error', 'Already in radar')}")
        except Exception as exc:
            tg.send_tg(token, chat_id, f"❌ Xatolik: {exc}")
        return

    target = extract_target(raw_text)
    if not target:
        return
    tg.send_tg(token, chat_id, f"🔍 Audit qilinmoqda: <b>{target}</b>...")
    try:
        d = analyzer.analyze_url(target)
        tg.send_tg(token, chat_id, format_audit_reply(d))
    except Exception as exc:
        tg.send_tg(token, chat_id, f"❌ Xatolik: {exc}")


def main() -> int:
    token, allowed_chat = tg.load_tg_config()
    if not token:
        print("No TELEGRAM_BOT_TOKEN in .env")
        return 1
    OFFSET_PATH.parent.mkdir(exist_ok=True)
    offset = 0
    if OFFSET_PATH.exists():
        try:
            offset = int(OFFSET_PATH.read_text(encoding="utf-8").strip() or "0")
        except Exception:
            offset = 0

    while True:
        try:
            url = f"https://api.telegram.org/bot{token}/getUpdates?timeout=25&offset={offset}"
            with urllib.request.urlopen(url, timeout=35) as r:
                data = json.loads(r.read().decode("utf-8"))
            for upd in data.get("result", []):
                uid = int(upd.get("update_id", 0))
                offset = max(offset, uid + 1)
                OFFSET_PATH.write_text(str(offset), encoding="utf-8")
                msg = upd.get("message") or upd.get("channel_post")
                if msg:
                    handle_message(token, allowed_chat, msg)
        except Exception:
            time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
