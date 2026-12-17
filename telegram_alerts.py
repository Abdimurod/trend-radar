#!/usr/bin/env python3
"""NichePulse 24/7 Telegram Signal Alerts.

Sends instant, zero-duplicate Telegram alerts when NichePulse detects:
  - Brand-new Baby Breakout channels (<=35d old, 8+ min, 50K+ views)
  - High-confidence Pivot Breakouts (sniper_score >= 90, 10x+ outlier, Monetized)

Setup in D:\MRDM2N\YT\trend-radar\.env:
  TELEGRAM_BOT_TOKEN=123456:ABC...
  TELEGRAM_CHAT_ID=123456789
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
SENT_PATH = BASE / "alerts_sent.json"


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

    new_alerts: list[tuple[str, str]] = []

    baby_p = BASE / "baby_breakouts.json"
    if baby_p.exists():
        bdata = json.loads(baby_p.read_text(encoding="utf-8"))
        for b in bdata.get("channels", []):
            key = f"baby:{b.get('channel_id')}"
            if key in sent:
                continue
            if (b.get("top_video_views") or 0) >= 50000 and (b.get("age_days") or 99) <= 35:
                msg = (
                    f"🚀 <b>NEW BABY BREAKOUT ({b.get('age_days')}d old)</b>\n"
                    f"<b>{b.get('channel_name')}</b> · {b.get('subs'):,} subs · {b.get('video_count')} vids\n"
                    f"🔥 <b>{b.get('top_video_views'):,} views</b> ({b.get('top_video_min')}m) · ⚡ {b.get('format_signal', 'Long-Form')}\n"
                    f"🎬 {b.get('top_video_title')}\n"
                    f"🔗 {b.get('top_video_url')}"
                )
                new_alerts.append((key, msg))

    pred_p = BASE / "predicted_niches.json"
    if pred_p.exists():
        pdata = json.loads(pred_p.read_text(encoding="utf-8"))
        for p in pdata.get("pivot_breakouts", []):
            key = f"pivot:{p.get('video_id')}"
            if key in sent:
                continue
            if (p.get("sniper_score") or 0) >= 90 and (p.get("outlier") or 0) >= 10 and p.get("monetized"):
                msg = (
                    f"🔄 <b>PIVOT BREAKOUT ({p.get('outlier')}x · $ Monetized)</b>\n"
                    f"<b>{p.get('channel_name')}</b> ({p.get('subscribers'):,} subs)\n"
                    f"🔥 <b>{p.get('views'):,} views</b> ({p.get('duration_min')}m) · 🎯 {p.get('sniper_score')}/100\n"
                    f"🎬 {p.get('title')}\n"
                    f"🔗 {p.get('url')}"
                )
                new_alerts.append((key, msg))

    sent_now = 0
    for key, msg in new_alerts[:5]:
        if send_tg(token, chat_id, msg):
            sent.add(key)
            sent_now += 1

    SENT_PATH.write_text(json.dumps(sorted(sent), indent=2), encoding="utf-8")
    print(f"Telegram alerts sent: {sent_now} (total tracked sent={len(sent)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
