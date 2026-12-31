#!/usr/bin/env python3
"""Offline 0-API tests for shared visual audit history, single-owner cloud visual auditor,
PC-off / PC-on / parallel scan sync, 429/503 persistence, 12/day quota, and anti-empty-overwrite guard."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import daily_update as du
import format_scan as fs


def _tmp_root() -> str | None:
    return os.environ.get("TREND_RADAR_TEST_TMP") or None


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    run_env = dict(os.environ)
    if env:
        run_env.update(env)
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        env=run_env,
        check=True,
        capture_output=True,
        text=True,
    )


def _make_video(vid: str, cid: str, *, age_days: int = 2, views: int = 40000, today: date | None = None) -> dict:
    d = (today or date.today()) - timedelta(days=age_days)
    return {
        "id": vid,
        "channel_id": cid,
        "channel_name": f"Ch_{cid}",
        "title": f"Ancient Aqueduct Blueprint {vid}",
        "category": "History",
        "language": "English",
        "published_at": f"{d.isoformat()}T10:00:00Z",
        "age_days": age_days,
        "duration": 720,
        "view_count": views,
        "views_per_day": round(views / max(age_days, 1), 1),
        "views_per_sub": 12.0,
        "multiplier": 4.0,
        "channel_subs": 2000,
    }


def _make_concrete_result(vid: str, cid: str, *, today_str: str) -> dict:
    return {
        "id": vid,
        "cid": cid,
        "field": "History",
        "model": "gemini-flash-lite-latest",
        "date": today_str,
        "published": today_str,
        "age_days": 2,
        "old": False,
        "host": "none",
        "layout": "single",
        "visual": "animation",
        "audio": "narration",
        "device": "explanation",
        "topic": f"Roman aqueduct engineering {vid}",
        "visual_style": "isometric parchment 3D terrain blueprint with red contour arrows",
        "storytelling_mechanic": "chronological blueprint breakdown with cutaway diagram callouts",
        "format_name": "3D Blueprint Atlas",
        "opening": "Opens on dark parchment 3D isometric terrain map with glowing red aqueduct line",
        "middle": "Midpoint zooms into cutaway cross-section diagram showing water gravity slope",
    }


class TestSharedVisualHistory(unittest.TestCase):
    def test_single_owner_policy_windows_uses_ready_evidence_with_zero_api(self) -> None:
        """Windows (non-GitHub Actions) spends 0 visual API calls and returns ready evidence
        without clearing queue or overwriting format_history_local.json."""
        today = date.today()
        today_str = today.isoformat()
        existing_state = {
            "date": today_str,
            "history": [_make_concrete_result("VID_READY_1", "UC_R1", today_str=today_str)],
            "checked_ids": ["VID_READY_1"],
            "rows": [_make_concrete_result("VID_READY_1", "UC_R1", today_str=today_str)],
            "references": [],
            "queue": [{"id": "VID_PENDING_2", "old": False, "queued_date": today_str}],
            "pending": True,
            "attempts_date": today_str,
            "attempts_used": 4,
            "attempts_limit": 12,
            "stopped_reason": "HTTP 503",
            "retry_after": time.time() + 3600,
            "recovery_used": False,
        }
        data = {"videos": [_make_video("VID_PENDING_2", "UC_P2", today=today)]}

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            td_path = Path(td)
            fh_path = td_path / "format_history_local.json"
            fh_path.write_text(json.dumps(existing_state), encoding="utf-8")
            before_bytes = fh_path.read_bytes()

            clean_env = {
                k: v for k, v in os.environ.items()
                if k not in ("GITHUB_ACTIONS", "TREND_RADAR_ALLOW_VISUAL_API")
            }
            with mock.patch.dict(os.environ, clean_env, clear=True):
                self.assertFalse(fs.is_visual_api_allowed())
                with mock.patch.object(fs, "inspect", side_effect=AssertionError("Windows MUST NOT call visual API!")):
                    res = fs.scan(data, td_path, today=today)

            self.assertEqual(res["attempts_used"], 4)
            self.assertEqual(res["stopped_reason"], "HTTP 503")
            self.assertEqual(res["checked_ids"], ["VID_READY_1"])
            self.assertEqual([q["id"] for q in res["queue"]], ["VID_PENDING_2"])
            self.assertEqual(len(res["history"]), 1)
            # Disk file was not wiped or mutated by Windows read-only consumer
            self.assertEqual(fh_path.read_bytes(), before_bytes)

        # GitHub Actions IS allowed by default
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}, clear=False):
            os.environ.pop("TREND_RADAR_ALLOW_VISUAL_API", None)
            self.assertTrue(fs.is_visual_api_allowed())

        # Explicit TREND_RADAR_ALLOW_VISUAL_API=0 overrides even GITHUB_ACTIONS=true
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true", "TREND_RADAR_ALLOW_VISUAL_API": "0"}, clear=False):
            self.assertFalse(fs.is_visual_api_allowed())

    def test_cloud_mode_pc_on_vs_pc_off_and_workflow_contract(self) -> None:
        """PC-on (<3.5h since local sync) -> visual_only (no duplicate cloud discovery);
        PC-off (>3.5h or no local sync) -> full (cloud discovery + visual audit);
        workflow_dispatch -> full."""
        wf_text = (REPO_ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        self.assertIn('TREND_RADAR_ENABLE_TELEGRAM: "0"', wf_text)
        self.assertIn('TREND_RADAR_ALLOW_VISUAL_API: "1"', wf_text)
        self.assertIn("python daily_update.py --cloud-mode", wf_text)
        self.assertIn("python format_scan.py", wf_text)
        self.assertIn("format_history_local.json", wf_text)
        self.assertNotIn("telegram_alerts.py", wf_text)

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            _git(repo, "init", "--initial-branch=main")
            _git(repo, "config", "user.name", "Test")
            _git(repo, "config", "user.email", "test@example.com")

            # 1) No local sync commits yet -> PC-off -> full
            (repo / "channels.json").write_text("[]", encoding="utf-8")
            _git(repo, "add", "channels.json")
            _git(repo, "commit", "-m", "chore: initial commit")
            now_ts = int(time.time())
            dec_init = du.decide_cloud_run_mode(repo, event_name="schedule", now_epoch=now_ts)
            self.assertEqual(dec_init["mode"], "full")
            self.assertTrue(dec_init["run_discovery"])
            self.assertTrue(dec_init["run_visual"])

            # 2) Recent Windows local sync (1 hour ago) -> PC-on -> visual_only
            one_hour_ago = now_ts - 3600
            (repo / "channels.json").write_text('[{"id":"UC_PC1"}]', encoding="utf-8")
            _git(repo, "add", "channels.json")
            _git(
                repo,
                "commit",
                "-m",
                du.DEFAULT_SYNC_COMMIT_MESSAGE,
                env={"GIT_AUTHOR_DATE": f"{one_hour_ago} +0000", "GIT_COMMITTER_DATE": f"{one_hour_ago} +0000"},
            )
            # Even after a cloud visual-only commit 10 min ago, PC is STILL considered active
            ten_min_ago = now_ts - 600
            (repo / "format_history_local.json").write_text('{"checked_ids":["V1"]}', encoding="utf-8")
            _git(repo, "add", "format_history_local.json")
            _git(
                repo,
                "commit",
                "-m",
                "chore: cloud visual audit update [skip ci]",
                env={"GIT_AUTHOR_DATE": f"{ten_min_ago} +0000", "GIT_COMMITTER_DATE": f"{ten_min_ago} +0000"},
            )
            dec_pc_on = du.decide_cloud_run_mode(repo, event_name="schedule", now_epoch=now_ts)
            self.assertEqual(dec_pc_on["mode"], "visual_only")
            self.assertFalse(dec_pc_on["run_discovery"])
            self.assertTrue(dec_pc_on["run_visual"])
            self.assertTrue(dec_pc_on["pc_active"])

            # 3) 5 hours later (PC-off) -> full (discovery + visual)
            dec_pc_off = du.decide_cloud_run_mode(repo, event_name="schedule", now_epoch=now_ts + 5 * 3600)
            self.assertEqual(dec_pc_off["mode"], "full")
            self.assertTrue(dec_pc_off["run_discovery"])
            self.assertTrue(dec_pc_off["run_visual"])
            self.assertFalse(dec_pc_off["pc_active"])

            # 4) Manual workflow_dispatch always runs full even when PC is active
            dec_manual = du.decide_cloud_run_mode(repo, event_name="workflow_dispatch", now_epoch=now_ts)
            self.assertEqual(dec_manual["mode"], "full")
            self.assertTrue(dec_manual["run_discovery"])
            self.assertTrue(dec_manual["run_visual"])

    def test_parallel_pc_and_cloud_sync_preserves_shared_visual_history(self) -> None:
        """Parallel PC discovery push + Cloud visual audit push against a local bare Git repo
        preserves both channels and shared visual history (history, checked_ids, queue, attempts, 429/503)."""
        today_str = date.today().isoformat()
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            root = Path(td)
            bare = root / "origin.git"
            pc = root / "pc"
            cloud = root / "cloud"
            bare.mkdir()
            _git(bare, "init", "--bare", "--initial-branch=main")

            # Seed initial repo
            seed = root / "seed"
            seed.mkdir()
            _git(seed, "init", "--initial-branch=main")
            _git(seed, "config", "user.name", "Seed")
            _git(seed, "config", "user.email", "seed@example.com")
            _git(seed, "remote", "add", "origin", str(bare))
            (seed / "channels.json").write_text(json.dumps([{"id": "UC_BASE"}]), encoding="utf-8")
            (seed / "format_history_local.json").write_text(json.dumps({
                "date": today_str,
                "history": [_make_concrete_result("VID_SEED", "UC_BASE", today_str=today_str)],
                "checked_ids": ["VID_SEED"],
                "rows": [],
                "references": [],
                "queue": [{"id": "VID_Q1", "old": False, "queued_date": today_str}, {"id": "VID_Q2", "old": False, "queued_date": today_str}],
                "pending": True,
                "attempts_date": today_str,
                "attempts_used": 1,
                "attempts_limit": 12,
                "stopped_reason": None,
                "recovery_used": False,
            }), encoding="utf-8")
            _git(seed, "add", "channels.json", "format_history_local.json")
            _git(seed, "commit", "-m", "seed")
            _git(seed, "push", "origin", "main")

            _git(root, "clone", str(bare), str(pc))
            _git(root, "clone", str(bare), str(cloud))
            for clone in (pc, cloud):
                _git(clone, "config", "user.name", "Bot")
                _git(clone, "config", "user.email", "bot@example.com")

            # Cloud finishes VID_Q1, hits HTTP 429 on VID_Q2 (keeps VID_Q2 in queue, attempts_used=3), and pushes!
            cloud_fh = {
                "date": today_str,
                "history": [
                    _make_concrete_result("VID_SEED", "UC_BASE", today_str=today_str),
                    _make_concrete_result("VID_Q1", "UC_C1", today_str=today_str),
                ],
                "checked_ids": ["VID_Q1", "VID_SEED"],
                "rows": [_make_concrete_result("VID_Q1", "UC_C1", today_str=today_str)],
                "references": [],
                "queue": [{"id": "VID_Q2", "old": False, "queued_date": today_str}],
                "pending": False,
                "attempts_date": today_str,
                "attempts_used": 3,
                "attempts_limit": 12,
                "stopped_reason": "HTTP 429",
                "recovery_used": False,
            }
            (cloud / "format_history_local.json").write_text(json.dumps(cloud_fh), encoding="utf-8")
            log_cloud = io.StringIO()
            rc_cloud = du.sync_data_to_github(
                ["format_history_local.json"],
                log_cloud,
                commit_message="chore: cloud visual audit update [skip ci]",
                base_dir=cloud,
            )
            self.assertEqual(rc_cloud, 0, log_cloud.getvalue())

            # Meanwhile PC (which started BEFORE cloud pushed!) discovers UC_PC_NEW and syncs with its stale local format_history_local.json!
            (pc / "channels.json").write_text(json.dumps([{"id": "UC_BASE"}, {"id": "UC_PC_NEW"}]), encoding="utf-8")
            log_pc = io.StringIO()
            rc_pc = du.sync_data_to_github(
                ["channels.json", "format_history_local.json"],
                log_pc,
                commit_message=du.DEFAULT_SYNC_COMMIT_MESSAGE,
                base_dir=pc,
            )
            self.assertEqual(rc_pc, 0, log_pc.getvalue())

            # Verify PC writeback AND origin/main BOTH have UC_PC_NEW + Cloud's VID_Q1 + HTTP 429 + VID_Q2 queue (and NOT VID_Q1 in queue!)
            pc_fh_after = json.loads((pc / "format_history_local.json").read_text(encoding="utf-8"))
            self.assertEqual(pc_fh_after["checked_ids"], ["VID_Q1", "VID_SEED"])
            self.assertEqual([q["id"] for q in pc_fh_after["queue"]], ["VID_Q2"])
            self.assertEqual(pc_fh_after["attempts_used"], 3)
            self.assertEqual(pc_fh_after["stopped_reason"], "HTTP 429")
            self.assertEqual({h["id"] for h in pc_fh_after["history"]}, {"VID_SEED", "VID_Q1"})

            # Also verify startup sync_cloud_format_history_from_origin loads remote state into a fresh PC clone
            pc_fresh = root / "pc_fresh"
            _git(root, "clone", str(bare), str(pc_fresh))
            (pc_fresh / "format_history_local.json").unlink()
            log_fresh = io.StringIO()
            loaded = du.sync_cloud_format_history_from_origin(log_fresh, repo_dir=pc_fresh)
            self.assertTrue(loaded)
            fresh_fh = json.loads((pc_fresh / "format_history_local.json").read_text(encoding="utf-8"))
            self.assertEqual(fresh_fh["checked_ids"], ["VID_Q1", "VID_SEED"])
            self.assertEqual(fresh_fh["stopped_reason"], "HTTP 429")

    def test_429_and_503_preserve_queue_and_halt_without_rechecking(self) -> None:
        """HTTP 429 and HTTP 503 stop immediately, preserve failed + remaining items in queue,
        do NOT add failed ID to checked_ids, and block extra calls on same-day re-run."""
        today = date.today()
        today_str = today.isoformat()
        v1 = _make_video("VID_OK_01", "UC_1", today=today)
        v2 = _make_video("VID_429_02", "UC_2", today=today)
        v3 = _make_video("VID_REM_03", "UC_3", today=today)
        data = {"videos": [v1, v2, v3]}

        for err_code in (429, 503):
            with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
                td_path = Path(td)
                called_urls: list[str] = []

                def _fake_gemini(model: str, body: bytes, key: str, _err=err_code) -> dict:
                    called_urls.append(model)
                    if len(called_urls) == 1:
                        payload = {
                            "host": "none",
                            "layout": "single",
                            "visual": "animation",
                            "audio": "narration",
                            "device": "explanation",
                            "startSec": 10,
                            "midSec": 360,
                            "topic": "Roman aqueduct blueprint",
                            "visual_style": "isometric parchment 3D terrain blueprint with red contour arrows",
                            "storytelling_mechanic": "chronological blueprint breakdown with cutaway diagram callouts",
                            "format_name": "3D Blueprint Atlas",
                            "novelty_note": "Combines isometric parchment terrain with cutaway hydraulic diagrams",
                            "opening": "Opens on dark parchment 3D isometric terrain map with glowing red aqueduct line",
                            "middle": "Midpoint zooms into cutaway cross-section diagram showing water gravity slope",
                            "sound": "Calm documentary voiceover with subtle parchment rustle and low ambient strings",
                        }
                        return {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
                    raise urllib.error.HTTPError("https://generativelanguage.googleapis.com", _err, f"HTTP {_err}", {}, None)

                res1 = fs.scan(data, td_path, today=today, key="fake-key", gemini_call=_fake_gemini, allow_api=True)

                self.assertEqual(res1["stopped_reason"], f"HTTP {err_code}")
                self.assertEqual(res1["attempts_used"], 2)
                self.assertEqual(len(res1["checked_ids"]), 1)
                q_ids = [q["id"] for q in res1["queue"]]
                self.assertEqual(len(q_ids), 2)
                self.assertNotIn(res1["checked_ids"][0], q_ids)
                if err_code == 503:
                    self.assertGreater(float(res1.get("retry_after") or 0), time.time())

                # Same-day re-run MUST make 0 additional API calls
                calls_before = len(called_urls)
                res2 = fs.scan(data, td_path, today=today, key="fake-key", gemini_call=_fake_gemini, allow_api=True)
                self.assertEqual(len(called_urls), calls_before)
                self.assertEqual(res2["stopped_reason"], f"HTTP {err_code}")
                self.assertEqual(len(res2["queue"]), 2)

    def test_daily_quota_12_strict_and_never_rechecks_same_id(self) -> None:
        """Across multiple runs on the same day, total attempts never exceed 12 and no ID is checked twice."""
        today = date.today()
        videos = [_make_video(f"VID_Q_{i:02d}", f"UC_{i:02d}", age_days=2, views=60000 - i * 1000, today=today) for i in range(18)]
        data = {"videos": videos}

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            td_path = Path(td)
            inspected_ids: list[str] = []

            def _fake_inspect(v, api_key, *, can_attempt, record_attempt, gemini_call=None):
                if not can_attempt():
                    return {"id": v["id"], "field": v["category"]}, "daily_limit"
                record_attempt()
                inspected_ids.append(v["id"])
                return _make_concrete_result(v["id"], v["channel_id"], today_str=today.isoformat()), None

            with mock.patch.object(fs, "inspect", side_effect=_fake_inspect):
                # Run 1 (max 8 new recent per choose batch)
                r1 = fs.scan(data, td_path, today=today, key="fake-key", allow_api=True)
                self.assertLessEqual(r1["attempts_used"], fs.MAX_DAILY_ATTEMPTS)
                # Force pending=True to simulate a second cloud cycle on the same day picking remaining candidates
                fh_p = td_path / "format_history_local.json"
                st = json.loads(fh_p.read_text(encoding="utf-8"))
                st["pending"] = True
                fh_p.write_text(json.dumps(st), encoding="utf-8")

                r2 = fs.scan(data, td_path, today=today, key="fake-key", allow_api=True)
                self.assertEqual(r2["attempts_used"], fs.MAX_DAILY_ATTEMPTS)
                # Run 3 on same day MUST make 0 additional attempts
                r3 = fs.scan(data, td_path, today=today, key="fake-key", allow_api=True)
                self.assertEqual(r3["attempts_used"], fs.MAX_DAILY_ATTEMPTS)
                self.assertEqual(r3["stopped_reason"], "daily_limit")

            # Strict cap: never > 12 attempts, and every inspected ID is unique
            self.assertEqual(len(inspected_ids), fs.MAX_DAILY_ATTEMPTS)
            self.assertEqual(len(set(inspected_ids)), len(inspected_ids))

    def test_anti_empty_json_overwrite_guard(self) -> None:
        """Empty JSON must NEVER overwrite existing visual audit evidence on disk or during remote merge."""
        today_str = date.today().isoformat()
        rich_state = {
            "date": today_str,
            "history": [_make_concrete_result("VID_KEEP_1", "UC_K1", today_str=today_str)],
            "checked_ids": ["VID_KEEP_1"],
            "rows": [_make_concrete_result("VID_KEEP_1", "UC_K1", today_str=today_str)],
            "references": [],
            "queue": [{"id": "VID_KEEP_Q", "old": False, "queued_date": today_str}],
            "pending": True,
            "attempts_date": today_str,
            "attempts_used": 5,
            "attempts_limit": 12,
            "stopped_reason": "HTTP 429",
            "recovery_used": False,
        }

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            td_path = Path(td)
            fh_path = td_path / "format_history_local.json"
            fh_path.write_text(json.dumps(rich_state), encoding="utf-8")

            # 1) _safe_write_format_history refuses empty {} overwrite
            fs._safe_write_format_history(fh_path, {})
            after_empty = json.loads(fh_path.read_text(encoding="utf-8"))
            self.assertEqual(after_empty["checked_ids"], ["VID_KEEP_1"])
            self.assertEqual(after_empty["attempts_used"], 5)
            self.assertEqual(after_empty["stopped_reason"], "HTTP 429")

            # 2) _safe_write_format_history refuses partial payload that wipes history/checked_ids
            fs._safe_write_format_history(fh_path, {"date": today_str, "history": [], "checked_ids": [], "attempts_used": 5})
            after_wipe = json.loads(fh_path.read_text(encoding="utf-8"))
            self.assertEqual(after_wipe["checked_ids"], ["VID_KEEP_1"])
            self.assertEqual(len(after_wipe["history"]), 1)

            # 3) merge_json_with_remote never lets empty local {} wipe rich remote evidence
            empty_local = td_path / "empty_local.json"
            remote_rich = td_path / "remote_rich.json"
            dst = td_path / "merged_dst.json"
            empty_local.write_text("{}", encoding="utf-8")
            remote_rich.write_text(json.dumps(rich_state), encoding="utf-8")
            du.merge_json_with_remote("format_history_local.json", empty_local, remote_rich, dst, io.StringIO())
            merged = json.loads(dst.read_text(encoding="utf-8"))
            self.assertEqual(merged["checked_ids"], ["VID_KEEP_1"])
            self.assertEqual(merged["attempts_used"], 5)
            self.assertEqual(merged["stopped_reason"], "HTTP 429")
            self.assertEqual([q["id"] for q in merged["queue"]], ["VID_KEEP_Q"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
