#!/usr/bin/env python3
"""Unified cross-platform (Windows & Ubuntu) 0-API regression test runner.

- Runs ALL tests/test_*.py and tests/test_*.js + index.html JS syntax check.
- Strips API/Telegram env vars in child processes so tests can NEVER spend quota or send Telegram messages.
- Verifies SHA-256 hashes of tracked live JSON databases before & after running and FAILS if any test writes to them.
- Exits non-zero if any single test or check fails.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = REPO_ROOT / "tests"

LIVE_DB_FILES = (
    "channels.json",
    "data.json",
    "predicted_niches.json",
    "stage3_signals.json",
    "scan_report.json",
    "rotation_state.json",
    "fast_rotation_state.json",
    "query_bank.json",
    "baby_breakouts.json",
    "monetization_cache.json",
    "rejected_cache.json",
    "early_radar.json",
    "evergreen_data.json",
    "signal_provenance_summary.json",
    "alerts_sent.json",
    "format_history_local.json",
)

STRIPPED_ENV_KEYS = (
    "YOUTUBE_API_KEY",
    "YOUTUBE_API_KEYS",
    "GEMINI_API_KEY",
    "SERPAPI_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
)


def _hash_live_dbs() -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in LIVE_DB_FILES:
        p = REPO_ROOT / rel
        if p.exists() and p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _safe_env() -> dict[str, str]:
    env = dict(os.environ)
    for k in STRIPPED_ENV_KEYS:
        env.pop(k, None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _check_index_html_syntax(env: dict[str, str]) -> tuple[bool, str]:
    index_path = REPO_ROOT / "index.html"
    html = index_path.read_text(encoding="utf-8")
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    if not scripts:
        return False, "No <script> tag found in index.html"
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write("\n;\n".join(scripts))
        tmp_js = tf.name
    try:
        r = subprocess.run(["node", "--check", tmp_js], env=env, capture_output=True, text=True)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout).strip()
        return True, f"OK ({len(scripts)} script block(s))"
    finally:
        Path(tmp_js).unlink(missing_ok=True)


def main() -> int:
    t0 = time.monotonic()
    env = _safe_env()
    before_hashes = _hash_live_dbs()

    py_tests = sorted(TESTS_DIR.glob("test_*.py"))
    js_tests = sorted(TESTS_DIR.glob("test_*.js"))

    results: list[tuple[str, bool, float, str]] = []

    # 1. index.html JS syntax check
    ts = time.monotonic()
    ok_syn, msg_syn = _check_index_html_syntax(env)
    results.append(("index.html (node --check)", ok_syn, time.monotonic() - ts, msg_syn))

    # 2. All Python tests
    for tf in py_tests:
        ts = time.monotonic()
        r = subprocess.run([sys.executable, str(tf)], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True)
        dt = time.monotonic() - ts
        ok = r.returncode == 0
        detail = "" if ok else ((r.stderr or "") + "\n" + (r.stdout or "")).strip()[-600:]
        results.append((tf.name, ok, dt, detail))

    # 3. All JS tests
    for tf in js_tests:
        ts = time.monotonic()
        r = subprocess.run(["node", str(tf)], cwd=str(REPO_ROOT), env=env, capture_output=True, text=True)
        dt = time.monotonic() - ts
        ok = r.returncode == 0
        detail = "" if ok else ((r.stderr or "") + "\n" + (r.stdout or "")).strip()[-600:]
        results.append((tf.name, ok, dt, detail))

    # 4. Verify ZERO live DB writes
    after_hashes = _hash_live_dbs()
    mutated = [k for k in set(before_hashes) | set(after_hashes) if before_hashes.get(k) != after_hashes.get(k)]
    db_ok = len(mutated) == 0
    results.append(("live_db_immutability_guard", db_ok, 0.0, "" if db_ok else f"Mutated DB files: {mutated}"))

    passed = sum(1 for _, ok, _, _ in results if ok)
    total = len(results)
    print(f"=== Trend Radar Unified Test Suite ({passed}/{total} passed in {time.monotonic() - t0:.2f}s) ===")
    for name, ok, dt, detail in results:
        tag = "PASS" if ok else "FAIL"
        print(f"  [{tag}] {name} ({dt:.2f}s)")
        if not ok and detail:
            for ln in detail.splitlines():
                print(f"         {ln}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
