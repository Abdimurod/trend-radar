#!/usr/bin/env python3
"""Zero-dependency HTTP server for the YouTube Trend Radar dashboard."""

from __future__ import annotations

import argparse
import functools
import json
import os
import subprocess
import sys
import threading
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import analyzer
import reliability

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
    """Execute one or more Trend Radar commands sequentially under cross-process pipeline lock."""
    exit_code = 0
    msg = ""
    with reliability.pipeline_job_lock(f"server:{job_name}") as acquired:
        if not acquired:
            with JOB_LOCK:
                JOB_STATE["running"] = False
                JOB_STATE["last_exit_code"] = 409
                JOB_STATE["message"] = "Another scheduled or manual Trend Radar update is currently active."
            return
        try:
            for idx, cmd in enumerate(commands, start=1):
                label = Path(cmd[1]).name if len(cmd) > 1 else cmd[0]
                with JOB_LOCK:
                    JOB_STATE["message"] = f"Running {label} ({idx}/{len(commands)})..."
                si = None
                if hasattr(subprocess, "STARTUPINFO"):
                    si = subprocess.STARTUPINFO()
                    si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
                    si.wShowWindow = 0
                env = os.environ.copy()
                env["PYTHONIOENCODING"] = "utf-8"
                env["PYTHONUTF8"] = "1"
                proc = subprocess.run(
                    cmd,
                    cwd=str(BASE_DIR),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    startupinfo=si,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                exit_code = proc.returncode
                lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
                err_lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
                raw_msg = lines[-1] if lines else (err_lines[-1] if err_lines else f"{label} exited {exit_code}")
                msg = reliability.redact_secrets(raw_msg)
                if exit_code != 0:
                    break
        except Exception as exc:
            exit_code = 1
            msg = reliability.redact_secrets(str(exc))
            reliability.log_diagnostic("server.job_thread", "ERROR", f"Job {job_name} error: {msg}")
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


PUBLIC_STATIC_FILES = {
    "index.html",
    "manifest.json",
    "data.json",
    "evergreen_data.json",
    "baby_breakouts.json",
    "predicted_niches.json",
    "stage3_signals.json",
    "signal_provenance_summary.json",
    "scan_report.json",
}
PUBLIC_ASSET_EXTS = {".png", ".jpg", ".jpeg", ".svg", ".ico", ".webp", ".css", ".js"}


def _is_allowed_static_path(raw_path: str) -> bool:
    """Strict allowlist for static HTTP requests — blocks .env, .py, dotfiles, and traversal."""
    decoded = urllib.parse.unquote(urllib.parse.urlparse(raw_path).path)
    if decoded in ("", "/"):
        return True
    if "\\" in decoded or "\x00" in decoded:
        return False
    rel = decoded.lstrip("/")
    parts = Path(rel).parts
    if not parts or any(p.startswith(".") or p in ("..", "__pycache__", "scratch", "logs") for p in parts):
        return False
    try:
        resolved = (BASE_DIR / rel).resolve()
        resolved.relative_to(BASE_DIR.resolve())
    except Exception:
        return False
    name = resolved.name.lower()
    if name in PUBLIC_STATIC_FILES:
        return len(parts) == 1
    if resolved.suffix.lower() in PUBLIC_ASSET_EXTS and len(parts) == 1:
        return True
    return False


class TrendRadarHandler(SimpleHTTPRequestHandler):
    """Serve allowlisted static assets and trigger local Trend Radar jobs via /api/*."""

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _allow_request(self, *, write=False):
        origin = self.headers.get("Origin")
        expected = "http://" + self.headers.get("Host", "")
        if ((origin and origin.lower() != expected.lower())
                or self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")
                or (write and self.headers.get("X-NichePulse") != "1")):
            self.send_error(403, "Same-origin dashboard request required")
            return False
        return True

    def do_OPTIONS(self) -> None:
        if self._allow_request():
            self.send_response(204)
            self.end_headers()

    def do_HEAD(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/status":
            if self._allow_request():
                self.send_response(200)
                self.end_headers()
            return
        if parsed.path.startswith("/api/") or not _is_allowed_static_path(parsed.path):
            self.send_error(403, "Forbidden")
            return
        super().do_HEAD()

    def end_headers(self) -> None:
        if not self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        route = parsed.path
        if route.startswith("/api/") and not self._allow_request():
            return
        if route == "/api/status":
            with JOB_LOCK:
                snapshot = dict(JOB_STATE)
            self._send_json(200, snapshot)
            return
        if route == "/api/analyze-niche":
            qs = urllib.parse.parse_qs(parsed.query)
            q_str = (qs.get("q") or [""])[0]
            lang_code = (qs.get("lang") or ["en"])[0]
            raw_min_dur = (qs.get("min_dur") or [str(reliability.PRIMARY_LONG_FORM_MIN_SEC)])[0]
            try:
                min_dur = int(raw_min_dur)
            except (ValueError, TypeError):
                min_dur = reliability.PRIMARY_LONG_FORM_MIN_SEC
            try:
                result = analyzer.analyze_niche(q_str, lang_code, min_duration_sec=min_dur)
                self._send_json(200 if result.get("ok") else 400, result)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": reliability.redact_secrets(str(exc))})
            return
        if route == "/api/analyze":
            qs = urllib.parse.parse_qs(parsed.query)
            target_url = (qs.get("url") or [""])[0]
            try:
                result = analyzer.analyze_url(target_url)
                self._send_json(200 if result.get("ok") else 400, result)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": reliability.redact_secrets(str(exc))})
            return
        if route == "/api/video-deep-dive":
            qs = urllib.parse.parse_qs(parsed.query)
            target_url = (qs.get("url") or [""])[0]
            try:
                result = analyzer.analyze_video_deep_dive(target_url)
                self._send_json(200 if result.get("ok") else 400, result)
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": reliability.redact_secrets(str(exc))})
            return
        if route == "/api/history":
            try:
                items = analyzer.load_history()
                self._send_json(200, {"ok": True, "items": items})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": reliability.redact_secrets(str(exc))})
            return
        if not _is_allowed_static_path(route):
            self.send_error(403, "Forbidden")
            return
        super().do_GET()

    def do_POST(self) -> None:
        if not self._allow_request(write=True):
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = -1
        if not 0 <= length <= 65536:
            self.send_error(400, "Invalid body length")
            return
        route = self.path.split("?", 1)[0]
        py_exe = str(Path(sys.executable).with_name("pythonw.exe"))
        if not Path(py_exe).exists():
            py_exe = sys.executable
        if route == "/api/history/delete":
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                payload = json.loads(raw_body)
                entry_id = str(payload.get("id") or "").strip()
                if not entry_id:
                    self._send_json(400, {"ok": False, "error": "Missing id"})
                    return
                deleted = analyzer.delete_history_entry(entry_id)
                self._send_json(200, {"ok": True, "deleted": deleted})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return
        if route == "/api/add-channel":
            try:
                length = int(self.headers.get("Content-Length") or "0")
                raw_body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
                payload = json.loads(raw_body)
                cid = (payload.get("channel_id") or "").strip()
                if not cid:
                    self._send_json(400, {"ok": False, "error": "Missing channel_id"})
                    return
                with reliability.pipeline_job_lock("add-channel") as acquired:
                    if not acquired:
                        self._send_json(409, {"ok": False, "error": "Update in progress. Retry shortly."})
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
                    reliability.atomic_write_json(ch_path, channels)
                start_background_job("refresh", [[py_exe, str(BASE_DIR / "fetch.py")]])
                self._send_json(200, {"ok": True, "added": entry})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": reliability.redact_secrets(str(exc))})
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
