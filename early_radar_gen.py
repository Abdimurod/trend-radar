"""Standalone Early Radar generator (0 external API calls).

Runs BEFORE signal_provenance.py, stage3_signals.py, and telegram_alerts.py
so Stage 3 filters the CURRENT scan's Early signals without truncating at 30.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import telegram_alerts as ta


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def generate(data: dict[str, Any], out_path: str | Path) -> dict[str, Any]:
    videos = data.get("videos") or []
    early_signals = ta.detect_early_signals(videos)
    clusters = ta.detect_niche_clusters(videos)
    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "early_count": len(early_signals),
        "cluster_count": len(clusters),
        # Store ALL early signals (NO [:30] truncation) so Stage 3 sees the full set
        "early_signals": early_signals,
        "niche_clusters": clusters,
    }
    _atomic_write_json(Path(out_path), payload)
    return payload


def main(base_dir: str | Path | None = None) -> int:
    base = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    data_p = base / "data.json"
    if not data_p.exists():
        print("early_radar_gen skipped: data.json not found")
        return 0
    data = json.loads(data_p.read_text(encoding="utf-8"))
    out = generate(data, base / "early_radar.json")
    print(f"Early Radar generated: early={out['early_count']} | clusters={out['cluster_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
