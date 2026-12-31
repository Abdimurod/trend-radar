#!/usr/bin/env python3
"""Unified cross-platform (Windows & Ubuntu) isolated 0-API regression test runner.

Safety & isolation guarantees:
1. Copies the checkout into a temporary sandbox WITHOUT `.env`, `.git`, `locks/`, `logs/`, or `backups/`.
2. Runs all Python & JS tests inside the temporary sandbox so the real checkout and live DBs are never touched.
3. Injects `sitecustomize.py` via PYTHONPATH to hard-block real outbound network/Telegram calls and any
   non-temp/network `git push/fetch/pull/clone` (while allowing local bare Git repos created strictly inside
   TREND_RADAR_TEST_TMP for offline parallel-sync tests).
4. FAIL-FAST: If `offline_sandbox_guard_check` fails, immediately aborts with exit code 1 before running any tests.
5. Redirects writable caches/locks (`reliability.LOCKS_DIR`, `fetch.CACHE_PATH`, etc.) into temp directories.
6. Verifies before/after SHA-256 hashes of ALL JSON/cache/lock files in the real checkout and FAILS on any mutation.
7. Surfaces any unittest `expectedFailure` (XFAIL) explicitly as OPEN ISSUES in the summary report.
8. Exits non-zero if any single test, syntax check, or guard fails.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

STRIPPED_ENV_KEYS = (
    "YOUTUBE_API_KEY",
    "YOUTUBE_API_KEYS",
    "GEMINI_API_KEY",
    "SERPAPI_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "GH_TOKEN",
    "GITHUB_TOKEN",
)

SANDBOX_IGNORE_NAMES = {
    ".git",
    ".env",
    "locks",
    "logs",
    "backups",
    "__pycache__",
    ".pytest_cache",
    "node_modules",
    ".venv",
    "venv",
}

SITECUSTOMIZE_SRC = r'''"""Test-only offline guard injected via PYTHONPATH by tests/run_all_tests.py."""
from __future__ import annotations

import builtins
import http.client
import os
import re
import socket
import subprocess
import urllib.request
from pathlib import Path

_REAL_CREATE_CONN = socket.create_connection
_REAL_SOCK_CONNECT = socket.socket.connect
_REAL_HTTP_CONNECT = http.client.HTTPConnection.connect
_REAL_HTTPS_CONNECT = http.client.HTTPSConnection.connect
_REAL_URLOPEN = urllib.request.urlopen
_REAL_POPEN_INIT = subprocess.Popen.__init__
_REAL_IMPORT = builtins.__import__

_SANDBOX_TMP = Path(os.environ["TREND_RADAR_TEST_TMP"]).resolve()
_LOCKS_TMP = _SANDBOX_TMP / "locks"
_CACHE_TMP = _SANDBOX_TMP / "caches"
_LOCKS_TMP.mkdir(parents=True, exist_ok=True)
_CACHE_TMP.mkdir(parents=True, exist_ok=True)

_NET_URL_RE = re.compile(r"(https?://|ssh://|git://|ftp://|git@|[^/\\]+@[^/\\]+:)", re.I)


def _is_under_tmp(p: Path) -> bool:
    try:
        p.resolve().relative_to(_SANDBOX_TMP)
        return True
    except Exception:
        return False


def _find_git_config(start_dir: Path) -> Path | None:
    cur = start_dir.resolve()
    for candidate in (cur, *cur.parents):
        dot_git = candidate / ".git"
        if dot_git.is_dir():
            cfg = dot_git / "config"
            return cfg if cfg.exists() else None
        if dot_git.is_file():
            txt = dot_git.read_text(encoding="utf-8", errors="ignore").strip()
            if txt.lower().startswith("gitdir:"):
                gd = Path(txt.split(":", 1)[1].strip())
                if not gd.is_absolute():
                    gd = (candidate / gd).resolve()
                commondir = gd / "commondir"
                if commondir.exists():
                    cd = Path(commondir.read_text(encoding="utf-8", errors="ignore").strip())
                    if not cd.is_absolute():
                        cd = (gd / cd).resolve()
                    cfg = cd / "config"
                    if cfg.exists():
                        return cfg
                cfg = gd / "config"
                if cfg.exists():
                    return cfg
        if (candidate / "HEAD").is_file() and (candidate / "config").is_file():
            return candidate / "config"
    return None


def _remote_urls_all_local_tmp(repo_dir: Path) -> bool:
    cfg = _find_git_config(repo_dir)
    if cfg is None or not _is_under_tmp(cfg):
        return False
    text = cfg.read_text(encoding="utf-8", errors="ignore")
    urls = re.findall(r"^\s*url\s*=\s*(.+?)\s*$", text, re.M)
    if not urls:
        return False
    for u in urls:
        if _NET_URL_RE.search(u):
            return False
        raw = u[7:] if u.lower().startswith("file://") else u
        if not _is_under_tmp(Path(raw)):
            return False
    return True


def _blocked_net(*args, **kwargs):
    raise RuntimeError(f"OFFLINE TEST GUARD: outbound network call blocked ({args[:2]})")


def _guarded_popen_init(self, args, *pargs, **kwargs):
    tokens: list[str] = []
    if isinstance(args, (list, tuple)):
        tokens = [str(x) for x in args]
    elif isinstance(args, str):
        tokens = args.split()
    if tokens and Path(tokens[0]).stem.lower() == "git":
        lower_tokens = [t.lower() for t in tokens]
        bad_cmd = next((b for b in ("push", "fetch", "pull", "clone") if b in lower_tokens[1:]), None)
        if bad_cmd:
            # Always block any network URL argument
            for tok in tokens[1:]:
                if _NET_URL_RE.search(tok):
                    raise RuntimeError(f"OFFLINE TEST GUARD: network git {bad_cmd} blocked ({tok})")
            # Resolve effective working dir (-C or cwd)
            eff_cwd = Path(kwargs.get("cwd") or os.getcwd()).resolve()
            if "-c" in [t.lower() for t in tokens[1:]]:
                # Check uppercase -C specifically
                for i, t in enumerate(tokens[:-1]):
                    if t == "-C":
                        eff_cwd = Path(tokens[i + 1]).resolve()
            if not _is_under_tmp(eff_cwd):
                raise RuntimeError(f"OFFLINE TEST GUARD: non-temp git {bad_cmd} blocked (cwd={eff_cwd})")
            if bad_cmd == "clone":
                # All non-flag path args after 'clone' must be inside _SANDBOX_TMP
                idx = lower_tokens.index("clone")
                path_args = [t for t in tokens[idx + 1:] if not t.startswith("-")]
                if not path_args or not all(_is_under_tmp(eff_cwd / p) for p in path_args):
                    raise RuntimeError(f"OFFLINE TEST GUARD: git clone outside temp blocked ({path_args})")
            else:
                if not _remote_urls_all_local_tmp(eff_cwd):
                    raise RuntimeError(f"OFFLINE TEST GUARD: git {bad_cmd} remote not local temp (cwd={eff_cwd})")
    return _REAL_POPEN_INIT(self, args, *pargs, **kwargs)


socket.create_connection = _blocked_net  # type: ignore[assignment]
socket.socket.connect = _blocked_net  # type: ignore[assignment]
http.client.HTTPConnection.connect = _blocked_net  # type: ignore[assignment]
http.client.HTTPSConnection.connect = _blocked_net  # type: ignore[assignment]
urllib.request.urlopen = _blocked_net  # type: ignore[assignment]
subprocess.Popen.__init__ = _guarded_popen_init  # type: ignore[assignment]

_PATH_REDIRECTS = {
    "reliability": {"LOCKS_DIR": _LOCKS_TMP},
    "fetch": {"CACHE_PATH": _CACHE_TMP / "channel_cache.json"},
    "discover": {
        "REJECTED_CACHE_PATH": _CACHE_TMP / "rejected_cache.json",
        "MONETIZATION_CACHE_PATH": _CACHE_TMP / "monetization_cache.json",
    },
}


def _guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    mod = _REAL_IMPORT(name, globals, locals, fromlist, level)
    root_name = name.split(".")[0]
    if root_name in _PATH_REDIRECTS and hasattr(mod, "__file__"):
        for attr, target in _PATH_REDIRECTS[root_name].items():
            if hasattr(mod, attr):
                setattr(mod, attr, target)
    return mod


builtins.__import__ = _guarded_import  # type: ignore[assignment]
'''


def _snapshot_checkout_hashes(root: Path) -> dict[str, str]:
    """Hash ALL JSON/cache/lock files anywhere in the real checkout (excluding .git)."""
    hashes: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", "node_modules")]
        base = Path(dirpath)
        for fn in filenames:
            p = base / fn
            suf = p.suffix.lower()
            if suf in (".json", ".lock", ".cache") or fn.startswith(".env"):
                rel = p.relative_to(root).as_posix()
                hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return hashes


def _copy_to_sandbox(src: Path, dst: Path) -> None:
    def _ignore(directory: str, names: list[str]) -> set[str]:
        ignored = set()
        for n in names:
            if n in SANDBOX_IGNORE_NAMES or n.startswith(".env."):
                ignored.add(n)
        return ignored

    shutil.copytree(src, dst, ignore=_ignore)
    (dst / "logs").mkdir(exist_ok=True)
    (dst / "locks").mkdir(exist_ok=True)


def _safe_env(sandbox_repo: Path, guard_dir: Path, sandbox_tmp: Path) -> dict[str, str]:
    env = dict(os.environ)
    for k in STRIPPED_ENV_KEYS:
        env.pop(k, None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["TREND_RADAR_TEST_TMP"] = str(sandbox_tmp)
    prev_pp = env.get("PYTHONPATH", "")
    parts = [str(guard_dir), str(sandbox_repo)]
    if prev_pp:
        parts.append(prev_pp)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def _check_index_html_syntax(sandbox_repo: Path, env: dict[str, str]) -> tuple[bool, str]:
    index_path = sandbox_repo / "index.html"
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


def _check_offline_sandbox_guards(sandbox_repo: Path, env: dict[str, str]) -> tuple[bool, str]:
    probe = r"""
import os, socket, subprocess, urllib.request
from pathlib import Path
import reliability, fetch

assert not (Path.cwd() / ".env").exists(), ".env leaked into sandbox!"
tmp_root = Path(os.environ["TREND_RADAR_TEST_TMP"]).resolve()
assert str(Path(reliability.LOCKS_DIR).resolve()).startswith(str(tmp_root)), f"LOCKS_DIR not in temp: {reliability.LOCKS_DIR}"
assert str(Path(fetch.CACHE_PATH).resolve()).startswith(str(tmp_root)), f"CACHE_PATH not in temp: {fetch.CACHE_PATH}"

for label, fn in [
    ("urlopen", lambda: urllib.request.urlopen("https://api.telegram.org")),
    ("socket", lambda: socket.create_connection(("example.com", 443), timeout=1)),
    ("git_push_sandbox", lambda: subprocess.run(["git", "push", "origin", "main"])),
    ("git_push_https_in_tmp", lambda: subprocess.run(["git", "push", "https://github.com/Abdimurod/trend-radar.git", "main"], cwd=str(tmp_root))),
]:
    try:
        fn()
    except RuntimeError as e:
        assert "OFFLINE TEST GUARD" in str(e), f"Unexpected error for {label}: {e}"
    else:
        raise AssertionError(f"{label} was NOT blocked!")
print("OFFLINE_GUARDS_VERIFIED")
"""
    r = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=str(sandbox_repo),
        env=env,
        capture_output=True,
        text=True,
    )
    if r.returncode != 0 or "OFFLINE_GUARDS_VERIFIED" not in r.stdout:
        return False, ((r.stderr or "") + "\n" + (r.stdout or "")).strip()[-600:]
    return True, "OK (no .env, net/Telegram/network-git-push blocked, LOCKS_DIR & CACHE_PATH in temp)"


def _extract_xfails(output: str) -> list[str]:
    xfails: list[str] = []
    for ln in output.splitlines():
        if "... expected failure" in ln.lower():
            xfails.append(ln.strip())
    return xfails


def main() -> int:
    t0 = time.monotonic()
    before_hashes = _snapshot_checkout_hashes(REPO_ROOT)

    results: list[tuple[str, bool, float, str, list[str]]] = []
    open_issues: list[tuple[str, str]] = []

    with tempfile.TemporaryDirectory(prefix="trend_radar_ci_sandbox_") as td:
        td_path = Path(td)
        sandbox_repo = td_path / "repo"
        guard_dir = td_path / "guard"
        sandbox_tmp = td_path / "tmp"
        guard_dir.mkdir(parents=True, exist_ok=True)
        sandbox_tmp.mkdir(parents=True, exist_ok=True)
        (guard_dir / "sitecustomize.py").write_text(SITECUSTOMIZE_SRC, encoding="utf-8")

        _copy_to_sandbox(REPO_ROOT, sandbox_repo)
        env = _safe_env(sandbox_repo, guard_dir, sandbox_tmp)

        # 1. Offline & temp-redirection guard self-check (FAIL-FAST: abort immediately on failure!)
        ts = time.monotonic()
        ok_g, msg_g = _check_offline_sandbox_guards(sandbox_repo, env)
        results.append(("offline_sandbox_guard_check", ok_g, time.monotonic() - ts, msg_g, []))
        if not ok_g:
            print("=== ABORTED: Offline sandbox guard FAILED before test execution ===")
            print(f"  [FAIL] offline_sandbox_guard_check: {msg_g}")
            return 1

        # 2. index.html JS syntax check
        ts = time.monotonic()
        ok_syn, msg_syn = _check_index_html_syntax(sandbox_repo, env)
        results.append(("index.html (node --check)", ok_syn, time.monotonic() - ts, msg_syn, []))

        sandbox_tests = sandbox_repo / "tests"
        py_tests = sorted(sandbox_tests.glob("test_*.py"))
        js_tests = sorted(sandbox_tests.glob("test_*.js"))

        # 3. All Python tests inside isolated sandbox
        for tf in py_tests:
            ts = time.monotonic()
            r = subprocess.run(
                [sys.executable, str(tf)],
                cwd=str(sandbox_repo),
                env=env,
                capture_output=True,
                text=True,
            )
            dt = time.monotonic() - ts
            ok = r.returncode == 0
            combined = ((r.stderr or "") + "\n" + (r.stdout or "")).strip()
            xfails = _extract_xfails(combined)
            for xf in xfails:
                open_issues.append((tf.name, xf))
            detail = "" if ok else combined[-600:]
            results.append((tf.name, ok, dt, detail, xfails))

        # 4. All JS tests inside isolated sandbox
        for tf in js_tests:
            ts = time.monotonic()
            r = subprocess.run(
                ["node", str(tf)],
                cwd=str(sandbox_repo),
                env=env,
                capture_output=True,
                text=True,
            )
            dt = time.monotonic() - ts
            ok = r.returncode == 0
            detail = "" if ok else ((r.stderr or "") + "\n" + (r.stdout or "")).strip()[-600:]
            results.append((tf.name, ok, dt, detail, []))

    # 5. Verify ZERO live checkout JSON/cache/lock mutations (full SHA-256 before/after)
    after_hashes = _snapshot_checkout_hashes(REPO_ROOT)
    mutated = sorted(
        k for k in (set(before_hashes) | set(after_hashes)) if before_hashes.get(k) != after_hashes.get(k)
    )
    db_ok = len(mutated) == 0
    results.append((
        f"full_sha256_immutability_guard ({len(before_hashes)} files)",
        db_ok,
        0.0,
        "" if db_ok else f"Mutated/created/deleted files: {mutated}",
        [],
    ))

    passed = sum(1 for _, ok, _, _, _ in results if ok)
    total = len(results)
    print(f"=== Trend Radar Isolated Test Suite ({passed}/{total} passed in {time.monotonic() - t0:.2f}s) ===")
    for name, ok, dt, detail, xfails in results:
        if ok and xfails:
            tag = f"PASS | {len(xfails)} OPEN XFAIL"
        else:
            tag = "PASS" if ok else "FAIL"
        print(f"  [{tag}] {name} ({dt:.2f}s)")
        if not ok and detail:
            for ln in detail.splitlines():
                print(f"         {ln}")

    if open_issues:
        print(f"\n=== OPEN KNOWN ISSUES ({len(open_issues)} expectedFailure / XFAIL) ===")
        for fname, line in open_issues:
            print(f"  [OPEN ISSUE] {fname}: {line}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
