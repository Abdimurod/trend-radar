#!/usr/bin/env python3
"""Zero-dependency HTTP server for the YouTube Trend Radar dashboard."""

from __future__ import annotations

import argparse
import functools
import json
import subprocess
import sys
import threading
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import analyzer

BASE_DIR = Path(__file__).resolve().parent

JOB_LOCK = threading.Lock()
JOB_STATE: dict[str, Any] = {
    "running": False,
    "job": None,
    "message": "",
    "last_exit_code": None,
}

HUNT_CATEGORIES = (
    "Micro-Niches,Finance & Business,True Crime,Disasters,AI Drama,AI Sci-Fi & Fantasy,"
    "Science & Space,Psychology & Behavior,Object & Brand Histories,Military & Geopolitics"
)


def _run_job_thread(job_name: str, commands: list[list[str]]) -> None:
    """Execute one or more Trend Radar commands sequentially in the background."""
    exit_code = 0
    msg = ""
    try:
        for idx, cmd in enumerate(commands, start=1):
            label = Path(cmd[1]).name if len(cmd) > 1 else cmd[0]
            with JOB_LOCK:
                JOB_STATE["message"] = f"Running {label} ({idx}/{len(commands)})..."
            proc = subprocess.run(
                cmd,
                cwd=str(BASE_DIR),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            exit_code = proc.returncode
            lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
            err_lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
            msg = lines[-1] if lines else (err_lines[-1] if err_lines else f"{label} exited {exit_code}")
            if exit_code != 0:
                break
    except Exception as exc:
        exit_code = 1
        msg = str(exc)
    finally:
        with JOB_LOCK:
            JOB_STATE["running"] = False
            JOB_STATE["last_exit_code"] = exit_code
            JOB_STATE["message"] = msg


def start_background_job(job_name: str, commands: list[list[str]]) -> tuple[bool, dict[str, Any]]:
    """Start a background job if none is currently running."""
    with JOB_LOCK:
        if JOB_STATE["running"]:
            return False, dict(JOB_STATE)
        JOB_STATE["running"] = True
        JOB_STATE["job"] = job_name
        JOB_STATE["message"] = f"Starting {job_name}..."
        JOB_STATE["last_exit_code"] = None
    thread = threading.Thread(target=_run_job_thread, args=(job_name, commands), daemon=True)
    thread.start()
    with JOB_LOCK:
        return True, dict(JOB_STATE)


class TrendRadarHandler(SimpleHTTPRequestHandler):
    """Serve static assets and trigger local Trend Radar jobs via /api/*."""

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def end_headers(self) -> None:
        if self.path.split("?", 1)[0].endswith("data.json"):
            self.send_header("Cache-Control", "no-store, must-revalidate")
        super().end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        if route == "/api/status":
            with JOB_LOCK:
                snapshot = dict(JOB_STATE)
            self._send_json(200, snapshot)
            return
        if route == "/api/analyze-niche":
            qs = urllib.parse.parse_qs(parsed.query)
            q_str = (qs.get("q") or [""])[0]
            lang_code = (qs.get("lang") or ["en"])[0]
            try:
                result = analyzer.analyze_niche(q_str, lang_code)
                self._send_json(200 if result.get("ok") else 400, result)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return
        if route == "/api/analyze":
            qs = urllib.parse.parse_qs(parsed.query)
            target_url = (qs.get("url") or [""])[0]
            try:
                result = analyzer.analyze_url(target_url)
                self._send_json(200 if result.get("ok") else 400, result)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return
        super().do_GET()

    def do_POST(self) -> None:
        route = self.path.split("?", 1)[0]
        py_exe = str(Path(sys.executable).with_name("python.exe"))
        if not Path(py_exe).exists():
            py_exe = sys.executable
        if route == "/api/add-channel":
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                payload = json.loads(raw_body)
                cid = (payload.get("channel_id") or "").strip()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Missing channel_id"})
                    return
                ch_path = BASE_DIR / "channels.json"
                channels = json.loads(ch_path.read_text(encoding="utf-8"))
                if any(c.get("channel_id") == cid for c in channels):
                    self._send_json(200, {"ok": True, "already_exists": True})
                    return
                entry = {
                    "name": payload.get("title") or cid,
                    "handle": payload.get("handle") or f"@{cid}",
                    "category": payload.get("category") or "Micro-Niches",
                    "language": payload.get("language") or "English",
                    "country": payload.get("country") or "US",
                    "channel_id": cid,
                }
                channels.append(entry)
                ch_path.write_text(json.dumps(channels, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                start_background_job("refresh", [[py_exe, str(BASE_DIR / "fetch.py")]])
                self._send_json(200, {"ok": True, "added": entry})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return
        if route == "/api/refresh":
            started, state = start_background_job(
                "refresh",
                [[py_exe, str(BASE_DIR / "fetch.py")]],
            )
            self._send_json(202 if started else 409, state)
            return
        if route == "/api/hunt":
            started, state = start_background_job(
                "hunt",
                [
                    [
                        py_exe,
                        str(BASE_DIR / "discover.py"),
                        "--rotate",
                        "50",
                        "--days",
                        "45",
                        "--max-subs",
                        "35000",
                        "--min-views-per-sub",
                        "5.0",
                        "--max-seed-views",
                        "1000000",
                        "--min-duration",
                        "480",
                    ],
                    [py_exe, str(BASE_DIR / "fetch.py")],
                ],
            )
            self._send_json(202 if started else 409, state)
            return
        self._send_json(404, {"error": "Not found"})


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the YouTube Trend Radar dashboard.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="Bind port (default: 8080)")
    args = parser.parse_args()

    logs_dir = BASE_DIR / "logs"
    logs_dir.mkdir(exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log_file = open(logs_dir / "server.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file

    handler = functools.partial(TrendRadarHandler, directory=str(BASE_DIR))
    try:
        server = ThreadingHTTPServer((args.host, args.port), handler)
    except OSError as exc:
        print(f"Port {args.port} already in use or unavailable ({exc}); exiting cleanly.")
        return
    print(f"YouTube Trend Radar running at http://{args.host}:{args.port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
