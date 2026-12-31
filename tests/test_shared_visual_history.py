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

    def test_adversarial_unmigrated_cloud_blocks_api_and_migration_preserves_all_state(self) -> None:
        """Adversarial 1: Cloud MUST spend 0 visual API until Windows history is migrated;
        one-time migration backs up with SHA-256, preserves old evidence + today's attempts
        under single UTC day boundary, refuses empty JSON, and unlocks remaining cloud quota."""
        utc_day = fs.utc_today()
        utc_day_str = utc_day.isoformat()
        v1 = _make_video("VID_NEW_MIG1", "UC_M1", today=utc_day)
        data = {"videos": [v1]}

        # 1a. Cloud without migrated history -> FAIL CLOSED (0 API calls)
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            td_path = Path(td)
            # Case A: file missing completely
            with mock.patch.dict(
                os.environ,
                {"GITHUB_ACTIONS": "true", "TREND_RADAR_ALLOW_VISUAL_API": "1", "TREND_RADAR_REQUIRE_MIGRATED_HISTORY": "1"},
                clear=False,
            ):
                with mock.patch.object(fs, "inspect", side_effect=AssertionError("Unmigrated cloud MUST NOT call visual API!")):
                    r_missing = fs.scan(data, td_path, today=utc_day, require_migrated=True, allow_api=True)
            self.assertEqual(r_missing["stopped_reason"], "awaiting_history_migration")
            self.assertFalse((td_path / "format_history_local.json").exists())

            # Case B: file exists but shared_history_migrated is missing/False
            (td_path / "format_history_local.json").write_text(json.dumps({
                "date": utc_day_str,
                "history": [],
                "checked_ids": ["VID_OLD"],
                "attempts_date": utc_day_str,
                "attempts_used": 2,
            }), encoding="utf-8")
            with mock.patch.object(fs, "inspect", side_effect=AssertionError("Unmigrated cloud MUST NOT call visual API!")):
                r_unmig = fs.scan(data, td_path, today=utc_day, require_migrated=True, allow_api=True)
            self.assertEqual(r_unmig["stopped_reason"], "awaiting_history_migration")

        # 1b. One-time safe migration from Windows to bare origin/main + refusal on empty JSON
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            root = Path(td)
            bare = root / "origin.git"
            pc = root / "pc"
            bare.mkdir()
            _git(bare, "init", "--bare", "--initial-branch=main")

            seed = root / "seed"
            seed.mkdir()
            _git(seed, "init", "--initial-branch=main")
            _git(seed, "config", "user.name", "Seed")
            _git(seed, "config", "user.email", "seed@example.com")
            _git(seed, "remote", "add", "origin", str(bare))
            (seed / "channels.json").write_text("[]", encoding="utf-8")
            _git(seed, "add", "channels.json")
            _git(seed, "commit", "-m", "seed")
            _git(seed, "push", "origin", "main")

            _git(root, "clone", str(bare), str(pc))
            _git(pc, "config", "user.name", "PC")
            _git(pc, "config", "user.email", "pc@example.com")

            # Empty JSON must be rejected by migration
            (pc / "format_history_local.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                du.migrate_visual_history_to_cloud(pc, push=True)

            # Simulate Windows UTC+5 ahead-of-UTC date with 7 attempts already used today + old evidence
            ahead_date_str = (utc_day + timedelta(days=1)).isoformat()
            win_fh = {
                "date": ahead_date_str,
                "history": [_make_concrete_result("VID_WIN_OLD", "UC_WO", today_str=utc_day_str)],
                "checked_ids": ["VID_WIN_OLD"],
                "rows": [],
                "references": [],
                "queue": [{"id": "VID_NEW_MIG1", "old": False, "queued_date": utc_day_str}],
                "pending": True,
                "attempts_date": ahead_date_str,
                "attempts_used": 7,
                "attempts_limit": 12,
                "stopped_reason": None,
                "recovery_used": False,
            }
            (pc / "format_history_local.json").write_text(json.dumps(win_fh), encoding="utf-8")
            mig_res = du.migrate_visual_history_to_cloud(pc, push=True)
            self.assertTrue(mig_res["ok"])
            self.assertTrue(mig_res["pushed"])
            self.assertTrue(mig_res["shared_history_migrated"])
            self.assertEqual(mig_res["attempts_date"], utc_day_str)
            self.assertEqual(mig_res["attempts_used"], 7)
            self.assertTrue(Path(str(mig_res["backup_path"])).exists())

            # Cloud clones migrated origin/main -> now allowed, and sees 7 attempts used (only 5 left, NEVER 12!)
            cloud = root / "cloud"
            _git(root, "clone", str(bare), str(cloud))
            cloud_fh = json.loads((cloud / "format_history_local.json").read_text(encoding="utf-8"))
            self.assertTrue(fs.is_history_migrated(cloud_fh))
            self.assertEqual(cloud_fh["attempts_used"], 7)
            self.assertEqual(cloud_fh["attempts_date"], utc_day_str)
            self.assertEqual(cloud_fh["checked_ids"], ["VID_WIN_OLD"])

            videos_10 = [_make_video(f"VID_POST_{i}", f"UC_P{i}", age_days=2, views=70000 - i * 1000, today=utc_day) for i in range(10)]
            inspected: list[str] = []

            def _fake_inspect(v, api_key, *, can_attempt, record_attempt, gemini_call=None):
                if not can_attempt():
                    return {"id": v["id"], "field": v["category"]}, "daily_limit"
                record_attempt()
                inspected.append(v["id"])
                return _make_concrete_result(v["id"], v["channel_id"], today_str=utc_day_str), None

            with mock.patch.object(fs, "inspect", side_effect=_fake_inspect):
                r_cloud = fs.scan(
                    {"videos": videos_10},
                    cloud,
                    today=utc_day,
                    key="fake-key",
                    allow_api=True,
                    require_migrated=True,
                )
            self.assertEqual(len(inspected), 5)
            self.assertEqual(r_cloud["attempts_used"], 12)
            self.assertTrue(fs.is_history_migrated(r_cloud))

    def test_adversarial_visual_only_recomputes_baby_niche_explorer_stage3_with_zero_extra_api(self) -> None:
        """Adversarial 2: Cloud visual_only recomputes Baby, Niche Explorer & Stage3 from new
        visual evidence with 0 extra API calls, preserving prior non-visual sections."""
        import analyzer
        import discover
        import niche_predictor as npred
        import stage3_signals as s3

        wf_text = (REPO_ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        self.assertIn("python niche_predictor.py --recompute-visual-only", wf_text)
        self.assertIn("python stage3_signals.py", wf_text)
        self.assertIn("format_history_local.json predicted_niches.json stage3_signals.json stage3_seen.json", wf_text)
        self.assertIn('TREND_RADAR_REQUIRE_MIGRATED_HISTORY: "1"', wf_text)
        self.assertIn('TREND_RADAR_PERSIST_QUOTA_TO_GITHUB: "1"', wf_text)

        today = fs.utc_today()
        today_str = today.isoformat()
        pub_iso = (today - timedelta(days=2)).isoformat() + "T10:00:00Z"
        created_iso = (today - timedelta(days=8)).isoformat() + "T10:00:00Z"

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            td_path = Path(td)
            (td_path / "logs").mkdir()
            (td_path / "data.json").write_text(json.dumps({
                "generated_at": f"{today_str}T10:00:00+00:00",
                "channels": [
                    {"id": "UC_BABY_V1", "name": "Aqueduct Lab", "category": "History", "language": "English", "subs": 800, "video_count": 2, "created_at": created_iso},
                ],
                "videos": [
                    {
                        "id": "VID_BABY_V1",
                        "channel_id": "UC_BABY_V1",
                        "channel_name": "Aqueduct Lab",
                        "title": "How Roman Aqueducts Defied Gravity",
                        "category": "History",
                        "language": "English",
                        "published_at": pub_iso,
                        "channel_created_at": created_iso,
                        "channel_age_days": 8,
                        "channel_subs": 800,
                        "video_count": 2,
                        "age_days": 2,
                        "duration": 720,
                        "view_count": 90000,
                        "views_per_day": 45000.0,
                        "views_7d_velocity": 45000.0,
                        "views_per_sub": 112.5,
                        "multiplier": 10.0,
                    },
                    # Old-channel 15x breakout that WOULD trigger Gemini query extractor + analyzer.analyze_niche in full mode!
                    {
                        "id": "VID_OLD_BRK1",
                        "channel_id": "UC_OLD_CH1",
                        "channel_name": "Old Breakout Channel",
                        "title": "Why Medieval Castles Had Secret Spiral Stairs",
                        "category": "History",
                        "language": "English",
                        "published_at": pub_iso,
                        "channel_age_days": 400,
                        "channel_subs": 50000,
                        "video_count": 80,
                        "age_days": 5,
                        "duration": 900,
                        "view_count": 300000,
                        "views_per_day": 60000.0,
                        "multiplier": 15.0,
                    },
                ],
            }), encoding="utf-8")
            (td_path / "baby_breakouts.json").write_text(json.dumps({"channels": []}), encoding="utf-8")
            (td_path / "early_radar.json").write_text(json.dumps({"early_signals": [], "niche_clusters": []}), encoding="utf-8")
            # Prior predicted_niches.json had UNVERIFIED baby + existing verified_recommendations & concepts
            (td_path / "predicted_niches.json").write_text(json.dumps({
                "updated_at": f"{today_str}T08:00:00+00:00",
                "summary": {"verified_recommendations": 1, "predicted_niches": 1, "pivot_breakouts": 0, "baby_early_22lang_30d": 1},
                "verified_recommendations": [{"id": "KEEP_REC_1"}],
                "predicted_niches": [{"id": "KEEP_PRED_1"}],
                "old_channel_breakouts": [],
                "baby_early_22lang": [{"video_id": "VID_BABY_V1", "channel_id": "UC_BABY_V1", "faceless_status": "UNVERIFIED"}],
                "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
                "emerging": {"date": today_str, "rows": [], "concepts": {"status": "ok", "ideas": [{"title": "KEEP_CONCEPT"}]}},
            }), encoding="utf-8")
            # Fresh visual audit evidence confirms VID_BABY_V1 as faceless (host=none)
            (td_path / "format_history_local.json").write_text(json.dumps({
                "date": today_str,
                "shared_history_migrated": True,
                "history": [_make_concrete_result("VID_BABY_V1", "UC_BABY_V1", today_str=today_str)],
                "checked_ids": ["VID_BABY_V1"],
                "rows": [_make_concrete_result("VID_BABY_V1", "UC_BABY_V1", today_str=today_str)],
                "references": [],
                "queue": [],
                "attempts_date": today_str,
                "attempts_used": 1,
                "attempts_limit": 12,
                "stopped_reason": None,
            }), encoding="utf-8")

            # Seed initialized shared stage3_seen.json so new confirmed visual evidence surfaces as active
            (td_path / "stage3_seen.json").write_text(json.dumps({
                "version": 2,
                "initialized": True,
                "updated_at": today_str,
                "tracks": {},
            }), encoding="utf-8")

            # Mock REAL API keys present in env AND assert 0 calls to Gemini query extractor, analyzer.analyze_niche, urlopen, format_scan
            real_keys_env = {
                "GEMINI_API_KEY": "real-gemini-key-mock",
                "YOUTUBE_API_KEY": "real-youtube-key-mock",
                "SERPAPI_KEY": "real-serpapi-key-mock",
            }
            with mock.patch.dict(os.environ, real_keys_env, clear=False), \
                 mock.patch.object(discover, "load_gemini_key", side_effect=AssertionError("visual_only MUST NOT call Gemini query extractor!")), \
                 mock.patch.object(analyzer, "analyze_niche", side_effect=AssertionError("visual_only MUST NOT call analyzer.analyze_niche()!")), \
                 mock.patch.object(fs, "scan", side_effect=AssertionError("visual_only recompute MUST NOT call format_scan.scan!")), \
                 mock.patch.object(fs, "inspect", side_effect=AssertionError("visual_only recompute MUST NOT call visual API!")):
                rc_np = npred.main(["--recompute-visual-only"], base_dir=td_path)
                self.assertEqual(rc_np, 0)
                rc_s3 = s3.main(base_dir=td_path)
                self.assertEqual(rc_s3, 0)

            pred_after = json.loads((td_path / "predicted_niches.json").read_text(encoding="utf-8"))
            # Non-visual sections preserved
            self.assertEqual(pred_after["verified_recommendations"], [{"id": "KEEP_REC_1"}])
            self.assertEqual(pred_after["emerging"]["concepts"]["ideas"][0]["title"], "KEEP_CONCEPT")
            # Baby recomputed as CONFIRMED from new visual evidence
            babies = pred_after["baby_early_22lang"]
            self.assertEqual(len(babies), 1)
            self.assertEqual(babies[0]["video_id"], "VID_BABY_V1")
            self.assertEqual(babies[0]["faceless_status"], "CONFIRMED")
            self.assertEqual(babies[0]["faceless_source"], "vision_audit")
            # Niche Explorer recomputed
            self.assertIn("niche_explorer", pred_after)
            self.assertEqual(pred_after["summary"]["baby_early_22lang_30d"], 1)
            self.assertEqual(pred_after["emerging"]["formats"]["attempts_used"], 1)

            # Stage3 recomputed with CONFIRMED baby_channel in active track
            s3_after = json.loads((td_path / "stage3_signals.json").read_text(encoding="utf-8"))
            active_babies = [
                x for x in s3_after["tracks"]["early_baby"]["active"]
                if x.get("kind") == "baby_channel" and x.get("video_id") == "VID_BABY_V1"
            ]
            self.assertEqual(len(active_babies), 1)
            self.assertEqual(active_babies[0]["faceless_status"], "CONFIRMED")

    def test_adversarial_pre_attempt_quota_push_failure_and_mid_run_crash_never_reopen_12(self) -> None:
        """Adversarial 3:
        (a) If pre-attempt GitHub quota push fails, 0 Gemini API calls are made (fail-closed).
        (b) If runner crashes MID-API-call after quota reservation pushed to GitHub, the next
            runner sees the reserved attempt on origin/main and NEVER reopens 12 fresh attempts."""
        utc_day = fs.utc_today()
        utc_day_str = utc_day.isoformat()

        # 3a. Push failure -> fail-closed BEFORE Gemini API call
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            td_path = Path(td)
            (td_path / "format_history_local.json").write_text(json.dumps({
                "date": utc_day_str,
                "shared_history_migrated": True,
                "history": [],
                "checked_ids": [],
                "rows": [],
                "references": [],
                "queue": [],
                "pending": True,
                "attempts_date": utc_day_str,
                "attempts_used": 3,
                "attempts_limit": 12,
                "stopped_reason": None,
            }), encoding="utf-8")
            api_calls = 0

            def _forbidden_gemini(model, body, key):
                nonlocal api_calls
                api_calls += 1
                raise AssertionError("Gemini API MUST NOT be called when quota push fails!")

            v1 = _make_video("VID_FAILPUSH1", "UC_FP1", today=utc_day)
            res = fs.scan(
                {"videos": [v1]},
                td_path,
                today=utc_day,
                key="fake-key",
                gemini_call=_forbidden_gemini,
                allow_api=True,
                require_migrated=True,
                persist_quota_hook=lambda _snap: False,
            )
            self.assertEqual(api_calls, 0)
            self.assertEqual(res["stopped_reason"], "quota_sync_failed")
            self.assertEqual(res["attempts_used"], 3)
            self.assertEqual([q["id"] for q in res["queue"]], ["VID_FAILPUSH1"])
            self.assertEqual(res["checked_ids"], [])

        # 3b. Runner 1 crashes mid-API-call AFTER pre-attempt quota push -> Runner 2 only gets remaining quota!
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            root = Path(td)
            bare = root / "origin.git"
            runner1 = root / "runner1"
            runner2 = root / "runner2"
            bare.mkdir()
            _git(bare, "init", "--bare", "--initial-branch=main")

            seed = root / "seed"
            seed.mkdir()
            _git(seed, "init", "--initial-branch=main")
            _git(seed, "config", "user.name", "Seed")
            _git(seed, "config", "user.email", "seed@example.com")
            _git(seed, "remote", "add", "origin", str(bare))
            (seed / "format_history_local.json").write_text(json.dumps({
                "date": utc_day_str,
                "shared_history_migrated": True,
                "history": [],
                "checked_ids": [],
                "rows": [],
                "references": [],
                "queue": [],
                "pending": True,
                "attempts_date": utc_day_str,
                "attempts_used": 9,
                "attempts_limit": 12,
                "stopped_reason": None,
            }), encoding="utf-8")
            _git(seed, "add", "format_history_local.json")
            _git(seed, "commit", "-m", "seed quota=9")
            _git(seed, "push", "origin", "main")

            _git(root, "clone", str(bare), str(runner1))
            _git(runner1, "config", "user.name", "CloudBot")
            _git(runner1, "config", "user.email", "bot@example.com")

            videos = [_make_video(f"VID_CR_{i}", f"UC_CR_{i}", age_days=2, views=60000 - i * 1000, today=utc_day) for i in range(6)]

            class _RunnerCrash(BaseException):
                pass

            def _crashing_gemini(model, body, key):
                raise _RunnerCrash("Simulated SIGKILL during Gemini call after quota push!")

            with self.assertRaises(_RunnerCrash):
                fs.scan(
                    {"videos": videos},
                    runner1,
                    today=utc_day,
                    key="fake-key",
                    gemini_call=_crashing_gemini,
                    allow_api=True,
                    require_migrated=True,
                    persist_quota_hook=lambda _snap: du.persist_visual_quota_to_github(runner1, today_str=utc_day_str),
                )

            # Runner 2 starts fresh from origin/main after Runner 1 died:
            # GitHub MUST already have attempts_used=10, so Runner 2 can make AT MOST 2 calls (11, 12)!
            _git(root, "clone", str(bare), str(runner2))
            _git(runner2, "config", "user.name", "CloudBot")
            _git(runner2, "config", "user.email", "bot@example.com")
            r2_initial = json.loads((runner2 / "format_history_local.json").read_text(encoding="utf-8"))
            self.assertEqual(r2_initial["attempts_used"], 10)

            r2_calls: list[str] = []

            def _ok_gemini(model, body, key):
                r2_calls.append(model)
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

            r2_res = fs.scan(
                {"videos": videos},
                runner2,
                today=utc_day,
                key="fake-key",
                gemini_call=_ok_gemini,
                allow_api=True,
                require_migrated=True,
                persist_quota_hook=lambda _snap: du.persist_visual_quota_to_github(runner2, today_str=utc_day_str),
            )
            self.assertEqual(len(r2_calls), 2)
            self.assertEqual(r2_res["attempts_used"], 12)
            self.assertEqual(r2_res["stopped_reason"], "daily_limit")

    def test_adversarial_stage3_shared_seen_no_baseline_reset_on_fresh_cloud_runner(self) -> None:
        """Fresh cloud runner (no logs/ directory) uses shared stage3_seen.json from origin/main,
        remembers prior seen evidence without baseline reset, and preserves Windows + Cloud history."""
        import stage3_signals as s3

        today = fs.utc_today()
        today_str = today.isoformat()
        pub_iso = (today - timedelta(days=2)).isoformat() + "T10:00:00Z"
        created_iso = (today - timedelta(days=8)).isoformat() + "T10:00:00Z"

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            root = Path(td)
            bare = root / "origin.git"
            win_repo = root / "win"
            fresh_cloud = root / "fresh_cloud"
            bare.mkdir()
            _git(bare, "init", "--bare", "--initial-branch=main")

            seed = root / "seed"
            seed.mkdir()
            _git(seed, "init", "--initial-branch=main")
            _git(seed, "config", "user.name", "Seed")
            _git(seed, "config", "user.email", "seed@example.com")
            _git(seed, "remote", "add", "origin", str(bare))
            (seed / "data.json").write_text(json.dumps({
                "generated_at": f"{today_str}T10:00:00+00:00",
                "channels": [
                    {"id": "UC_SEEN_1", "name": "Old Seen", "category": "History", "language": "English", "subs": 700, "video_count": 2, "created_at": created_iso},
                    {"id": "UC_NEW_2", "name": "New Confirmed", "category": "History", "language": "English", "subs": 800, "video_count": 2, "created_at": created_iso},
                ],
                "videos": [
                    {"id": "VID_SEEN_1", "channel_id": "UC_SEEN_1", "channel_name": "Old Seen", "title": "Seen Video", "category": "History", "language": "English", "published_at": pub_iso, "channel_created_at": created_iso, "channel_age_days": 8, "channel_subs": 700, "video_count": 2, "age_days": 2, "duration": 720, "view_count": 80000, "views_per_day": 40000.0, "views_7d_velocity": 40000.0, "views_per_sub": 114.0, "multiplier": 9.0},
                    {"id": "VID_NEW_2", "channel_id": "UC_NEW_2", "channel_name": "New Confirmed", "title": "New Video", "category": "History", "language": "English", "published_at": pub_iso, "channel_created_at": created_iso, "channel_age_days": 8, "channel_subs": 800, "video_count": 2, "age_days": 2, "duration": 720, "view_count": 95000, "views_per_day": 47500.0, "views_7d_velocity": 47500.0, "views_per_sub": 118.0, "multiplier": 10.0},
                ],
            }), encoding="utf-8")
            (seed / "early_radar.json").write_text(json.dumps({"early_signals": [], "niche_clusters": []}), encoding="utf-8")
            (seed / "baby_breakouts.json").write_text(json.dumps({"channels": []}), encoding="utf-8")
            (seed / "predicted_niches.json").write_text(json.dumps({
                "updated_at": f"{today_str}T10:00:00+00:00",
                "data_generated_at": f"{today_str}T10:00:00+00:00",
                "baby_early_22lang": [
                    {"video_id": "VID_SEEN_1", "channel_id": "UC_SEEN_1", "channel_name": "Old Seen", "title": "Seen Video", "category": "History", "language": "English", "subs": 700, "video_count": 2, "view_count": 80000, "views_7d_velocity": 40000.0, "duration_min": 12, "channel_age_days": 8, "age_days": 2, "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none"},
                ],
                "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
            }), encoding="utf-8")
            _git(seed, "add", ".")
            _git(seed, "commit", "-m", "seed")
            _git(seed, "push", "origin", "main")

            # Windows runs Stage 3 (baseline seeds VID_SEEN_1) and syncs stage3_seen.json to origin/main
            _git(root, "clone", str(bare), str(win_repo))
            _git(win_repo, "config", "user.name", "PC")
            _git(win_repo, "config", "user.email", "pc@example.com")
            self.assertEqual(s3.main(base_dir=win_repo), 0)
            s3_win = json.loads((win_repo / "stage3_signals.json").read_text(encoding="utf-8"))
            self.assertTrue(s3_win["baseline_seeded_this_run"])
            self.assertTrue((win_repo / "stage3_seen.json").exists())
            rc_push = du.sync_data_to_github(["stage3_seen.json", "stage3_signals.json"], io.StringIO(), base_dir=win_repo)
            self.assertEqual(rc_push, 0)

            # Brand-new Cloud runner clones origin/main (NO logs/ directory exists!)
            _git(root, "clone", str(bare), str(fresh_cloud))
            self.assertFalse((fresh_cloud / "logs").exists())
            # Cloud adds new confirmed visual evidence for VID_NEW_2
            pred_c = json.loads((fresh_cloud / "predicted_niches.json").read_text(encoding="utf-8"))
            pred_c["baby_early_22lang"].append({
                "video_id": "VID_NEW_2", "channel_id": "UC_NEW_2", "channel_name": "New Confirmed",
                "title": "New Video", "category": "History", "language": "English",
                "subs": 800, "video_count": 2, "view_count": 95000, "views_7d_velocity": 47500.0,
                "duration_min": 12, "channel_age_days": 8, "age_days": 2,
                "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none",
            })
            (fresh_cloud / "predicted_niches.json").write_text(json.dumps(pred_c), encoding="utf-8")
            self.assertEqual(s3.main(base_dir=fresh_cloud), 0)

            s3_cloud = json.loads((fresh_cloud / "stage3_signals.json").read_text(encoding="utf-8"))
            # MUST NOT reset to baseline on fresh cloud runner!
            self.assertFalse(s3_cloud["baseline_seeded_this_run"])
            # VID_SEEN_1 stays remembered (archived/seen), while VID_NEW_2 surfaces as active!
            active_vids = {x.get("video_id") for x in s3_cloud["tracks"]["early_baby"]["active"]}
            self.assertIn("VID_NEW_2", active_vids)
            self.assertNotIn("VID_SEEN_1", active_vids)

            # Non-destructive merge preserves both Windows and Cloud seen history
            merged_seen = s3.merge_stage3_seen(
                {"version": 2, "initialized": True, "tracks": {"early_baby": {"baby:UC_WIN": {"sig": "a", "last_seen": today_str}}}},
                {"version": 2, "initialized": True, "tracks": {"early_baby": {"baby:UC_CLD": {"sig": "b", "last_seen": today_str}}}},
            )
            self.assertTrue(merged_seen["initialized"])
            self.assertIn("baby:UC_WIN", merged_seen["tracks"]["early_baby"])
            self.assertIn("baby:UC_CLD", merged_seen["tracks"]["early_baby"])

    def test_adversarial_parallel_windows_push_does_not_get_overwritten_by_stale_cloud_visual_only(self) -> None:
        """During Cloud visual_only, if Windows pushes a newer data.json + signals in parallel,
        Cloud MUST NOT overwrite newer Windows signals with stale-data signals; instead Cloud
        recomputes on fresh origin/main data.json + merged visual evidence with 0 API calls."""
        import analyzer
        import discover

        today = fs.utc_today()
        today_str = today.isoformat()
        pub_iso = (today - timedelta(days=2)).isoformat() + "T10:00:00Z"
        created_iso = (today - timedelta(days=8)).isoformat() + "T10:00:00Z"
        t1 = f"{today_str}T10:00:00+00:00"
        t2 = f"{today_str}T12:00:00+00:00"
        t3_later_stale = f"{today_str}T12:05:00+00:00"

        v_old = {
            "id": "VID_OLD_B1", "channel_id": "UC_OLD_B1", "channel_name": "Old Baby",
            "title": "How Ancient Aqueducts Worked", "category": "History", "language": "English",
            "published_at": pub_iso, "channel_created_at": created_iso, "channel_age_days": 8,
            "channel_subs": 800, "video_count": 2, "age_days": 2, "duration": 720,
            "view_count": 85000, "views_per_day": 42500.0, "views_7d_velocity": 42500.0,
            "views_per_sub": 106.0, "multiplier": 9.0,
        }
        v_win_new = {
            "id": "VID_WIN_NEW2", "channel_id": "UC_WIN_NEW2", "channel_name": "Fresh PC Baby",
            "title": "Deep Sea Trench Engineering Mystery", "category": "Science", "language": "English",
            "published_at": pub_iso, "channel_created_at": created_iso, "channel_age_days": 7,
            "channel_subs": 900, "video_count": 2, "age_days": 2, "duration": 780,
            "view_count": 95000, "views_per_day": 47500.0, "views_7d_velocity": 47500.0,
            "views_per_sub": 105.0, "multiplier": 11.0,
        }

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            root = Path(td)
            bare = root / "origin.git"
            pc = root / "pc"
            cloud = root / "cloud"
            bare.mkdir()
            _git(bare, "init", "--bare", "--initial-branch=main")

            # Seed T1 state on origin/main
            seed = root / "seed"
            seed.mkdir()
            _git(seed, "init", "--initial-branch=main")
            _git(seed, "config", "user.name", "Seed")
            _git(seed, "config", "user.email", "seed@example.com")
            _git(seed, "remote", "add", "origin", str(bare))
            (seed / "data.json").write_text(json.dumps({
                "generated_at": t1,
                "channels": [{"id": "UC_OLD_B1", "name": "Old Baby", "category": "History", "language": "English", "subs": 800, "video_count": 2, "created_at": created_iso}],
                "videos": [v_old],
            }), encoding="utf-8")
            (seed / "baby_breakouts.json").write_text(json.dumps({"channels": []}), encoding="utf-8")
            (seed / "early_radar.json").write_text(json.dumps({"early_signals": [], "niche_clusters": []}), encoding="utf-8")
            (seed / "stage3_seen.json").write_text(json.dumps({"version": 2, "initialized": True, "updated_at": today_str, "tracks": {}}), encoding="utf-8")
            (seed / "format_history_local.json").write_text(json.dumps({
                "date": today_str, "shared_history_migrated": True, "history": [], "checked_ids": [],
                "rows": [], "references": [], "queue": [], "attempts_date": today_str, "attempts_used": 0, "attempts_limit": 12,
            }), encoding="utf-8")
            (seed / "predicted_niches.json").write_text(json.dumps({
                "updated_at": t1, "data_generated_at": t1, "verified_recommendations": [{"id": "OLD_REC"}],
                "predicted_niches": [], "old_channel_breakouts": [], "baby_early_22lang": [], "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
            }), encoding="utf-8")
            (seed / "stage3_signals.json").write_text(json.dumps({
                "updated_at": t1, "data_generated_at": t1, "tracks": {},
            }), encoding="utf-8")
            _git(seed, "add", ".")
            _git(seed, "commit", "-m", "seed T1")
            _git(seed, "push", "origin", "main")

            _git(root, "clone", str(bare), str(pc))
            _git(root, "clone", str(bare), str(cloud))
            for c in (pc, cloud):
                _git(c, "config", "user.name", "Bot")
                _git(c, "config", "user.email", "bot@example.com")

            # Parallel PC run at T2 pushes newer data.json (with VID_WIN_NEW2) + fresh predicted_niches (PC_FRESH_REC)
            (pc / "data.json").write_text(json.dumps({
                "generated_at": t2,
                "channels": [
                    {"id": "UC_OLD_B1", "name": "Old Baby", "category": "History", "language": "English", "subs": 800, "video_count": 2, "created_at": created_iso},
                    {"id": "UC_WIN_NEW2", "name": "Fresh PC Baby", "category": "Science", "language": "English", "subs": 900, "video_count": 2, "created_at": created_iso},
                ],
                "videos": [v_old, v_win_new],
            }), encoding="utf-8")
            (pc / "predicted_niches.json").write_text(json.dumps({
                "updated_at": t2, "data_generated_at": t2, "verified_recommendations": [{"id": "PC_FRESH_REC"}],
                "predicted_niches": [], "old_channel_breakouts": [], "baby_early_22lang": [], "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
            }), encoding="utf-8")
            (pc / "stage3_signals.json").write_text(json.dumps({
                "updated_at": t2, "data_generated_at": t2, "tracks": {},
            }), encoding="utf-8")
            rc_pc = du.sync_data_to_github(["data.json", "predicted_niches.json", "stage3_signals.json"], io.StringIO(), base_dir=pc)
            self.assertEqual(rc_pc, 0)

            # Meanwhile Cloud (still holding STALE T1 data.json!) finishes visual audit confirming VID_OLD_B1
            # and writes a STALE-data predicted_niches.json with LATER updated_at (T3 > T2)!
            (cloud / "format_history_local.json").write_text(json.dumps({
                "date": today_str,
                "shared_history_migrated": True,
                "history": [_make_concrete_result("VID_OLD_B1", "UC_OLD_B1", today_str=today_str)],
                "checked_ids": ["VID_OLD_B1"],
                "rows": [_make_concrete_result("VID_OLD_B1", "UC_OLD_B1", today_str=today_str)],
                "references": [],
                "queue": [],
                "attempts_date": today_str,
                "attempts_used": 1,
                "attempts_limit": 12,
                "stopped_reason": None,
            }), encoding="utf-8")
            (cloud / "predicted_niches.json").write_text(json.dumps({
                "updated_at": t3_later_stale, "data_generated_at": t1, "verified_recommendations": [{"id": "OLD_REC"}],
                "predicted_niches": [], "old_channel_breakouts": [], "baby_early_22lang": [], "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
            }), encoding="utf-8")
            (cloud / "stage3_signals.json").write_text(json.dumps({
                "updated_at": t3_later_stale, "data_generated_at": t1, "tracks": {},
            }), encoding="utf-8")

            # Cloud pushes visual_only outputs with 0 extra API allowed
            with mock.patch.object(discover, "load_gemini_key", side_effect=AssertionError("Recompute MUST NOT call Gemini!")), \
                 mock.patch.object(analyzer, "analyze_niche", side_effect=AssertionError("Recompute MUST NOT call analyzer!")):
                rc_cloud = du.sync_data_to_github(
                    ["format_history_local.json", "predicted_niches.json", "stage3_signals.json", "stage3_seen.json"],
                    io.StringIO(),
                    commit_message="chore: cloud visual audit update [skip ci]",
                    base_dir=cloud,
                )
            self.assertEqual(rc_cloud, 0)

            # Inspect final origin/main state
            verify = root / "verify"
            _git(root, "clone", str(bare), str(verify))
            final_pred = json.loads((verify / "predicted_niches.json").read_text(encoding="utf-8"))
            final_s3 = json.loads((verify / "stage3_signals.json").read_text(encoding="utf-8"))

            # 1) Built from NEW T2 data.json (NOT stale T1!) and preserves Windows' PC_FRESH_REC
            self.assertEqual(final_pred["data_generated_at"], t2)
            self.assertEqual(final_pred["verified_recommendations"], [{"id": "PC_FRESH_REC"}])
            # 2) Contains BOTH Windows' fresh VID_WIN_NEW2 AND Cloud's newly CONFIRMED VID_OLD_B1!
            by_vid = {b["video_id"]: b for b in final_pred["baby_early_22lang"]}
            self.assertIn("VID_WIN_NEW2", by_vid)
            self.assertIn("VID_OLD_B1", by_vid)
            self.assertEqual(by_vid["VID_OLD_B1"]["faceless_status"], "CONFIRMED")
            self.assertEqual(by_vid["VID_OLD_B1"]["faceless_source"], "vision_audit")
            # 3) Stage 3 also built on T2 data.json with VID_OLD_B1 CONFIRMED in active track and NO baseline reset!
            self.assertEqual(final_s3["data_generated_at"], t2)
            self.assertFalse(final_s3["baseline_seeded_this_run"])
            s3_active_vids = {x.get("video_id") for x in final_s3["tracks"]["early_baby"]["active"]}
            self.assertIn("VID_OLD_B1", s3_active_vids)

    def test_bug1_merge_json_bidirectional_data_generated_at_precedence(self) -> None:
        """Bug 1 proof: data_generated_at must take bidirectional precedence over updated_at.
        Local data T2 > remote data T1 MUST keep T2 even when remote updated_at T3 > T2.
        updated_at is used ONLY when data_generated_at is equal or absent on both sides."""
        t1 = "2026-12-31T10:00:00+00:00"
        t2 = "2026-12-31T12:00:00+00:00"
        t3 = "2026-12-31T12:30:00+00:00"
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            p = Path(td)
            # Case A: local data_generated_at (T2) > remote data_generated_at (T1), remote updated_at (T3) > T2 -> MUST keep LOCAL T2
            loc_a = p / "loc_a.json"
            rem_a = p / "rem_a.json"
            dst_a = p / "dst_a.json"
            loc_a.write_text(json.dumps({"data_generated_at": t2, "updated_at": t2, "marker": "LOCAL_T2"}), encoding="utf-8")
            rem_a.write_text(json.dumps({"data_generated_at": t1, "updated_at": t3, "marker": "REMOTE_STALE_T1"}), encoding="utf-8")
            du.merge_json_with_remote("predicted_niches.json", loc_a, rem_a, dst_a, io.StringIO())
            out_a = json.loads(dst_a.read_text(encoding="utf-8"))
            self.assertEqual(out_a["marker"], "LOCAL_T2")
            self.assertEqual(out_a["data_generated_at"], t2)

            # Case B: equal data_generated_at (T2 == T2), remote updated_at (T3) > local updated_at (T2) -> remote T3 wins
            loc_b = p / "loc_b.json"
            rem_b = p / "rem_b.json"
            dst_b = p / "dst_b.json"
            loc_b.write_text(json.dumps({"data_generated_at": t2, "updated_at": t2, "marker": "LOCAL_T2"}), encoding="utf-8")
            rem_b.write_text(json.dumps({"data_generated_at": t2, "updated_at": t3, "marker": "REMOTE_T2_NEWER_UPD"}), encoding="utf-8")
            du.merge_json_with_remote("predicted_niches.json", loc_b, rem_b, dst_b, io.StringIO())
            out_b = json.loads(dst_b.read_text(encoding="utf-8"))
            self.assertEqual(out_b["marker"], "REMOTE_T2_NEWER_UPD")

            # Case C: neither has data_generated_at -> updated_at decides
            loc_c = p / "loc_c.json"
            rem_c = p / "rem_c.json"
            dst_c = p / "dst_c.json"
            loc_c.write_text(json.dumps({"updated_at": t2, "marker": "LOCAL_NO_DATA_TS"}), encoding="utf-8")
            rem_c.write_text(json.dumps({"updated_at": t3, "marker": "REMOTE_NO_DATA_TS"}), encoding="utf-8")
            du.merge_json_with_remote("predicted_niches.json", loc_c, rem_c, dst_c, io.StringIO())
            out_c = json.loads(dst_c.read_text(encoding="utf-8"))
            self.assertEqual(out_c["marker"], "REMOTE_NO_DATA_TS")

    def test_bug2_stage3_seen_revision_merge_and_one_time_legacy_migration(self) -> None:
        """Bug 2 proof: merge_stage3_seen must NEVER compare signature hashes lexicographically;
        it must compare by (rev, updated_at), never let an old signature overwrite a newer one,
        suppress unchanged signals, and migrate legacy logs/stage3_seen.json strictly ONCE."""
        import stage3_signals as s3

        t1 = "2026-12-31T08:00:00+00:00"
        t2 = "2026-12-31T12:00:00+00:00"
        # Lexicographically: "ffff..." > "0000...", but "0000..." is NEWER (rev=2, t2)!
        old_state = {
            "version": 2,
            "initialized": True,
            "updated_at": t1,
            "tracks": {"early_baby": {"baby:UC_X": {"sig": "ffffffffffff_old", "rev": 1, "updated_at": t1}}},
        }
        new_state = {
            "version": 2,
            "initialized": True,
            "updated_at": t2,
            "tracks": {"early_baby": {"baby:UC_X": {"sig": "000000000001_new", "rev": 2, "updated_at": t2}}},
        }
        # Test both merge directions AND bare-string legacy vs versioned entry
        m1 = s3.merge_stage3_seen(old_state, new_state)
        m2 = s3.merge_stage3_seen(new_state, old_state)
        self.assertEqual(m1["tracks"]["early_baby"]["baby:UC_X"]["sig"], "000000000001_new")
        self.assertEqual(m2["tracks"]["early_baby"]["baby:UC_X"]["sig"], "000000000001_new")

        legacy_bare = {
            "version": 2,
            "initialized": True,
            "updated_at": t1,
            "tracks": {"early_baby": {"baby:UC_X": "ffffffffffff_legacy_bare"}},
        }
        m3 = s3.merge_stage3_seen(legacy_bare, new_state)
        m4 = s3.merge_stage3_seen(new_state, legacy_bare)
        self.assertEqual(m3["tracks"]["early_baby"]["baby:UC_X"]["sig"], "000000000001_new")
        self.assertEqual(m4["tracks"]["early_baby"]["baby:UC_X"]["sig"], "000000000001_new")

        # Legacy logs/stage3_seen.json must migrate STRICTLY ONCE and never overwrite newer sig on run 2
        today = fs.utc_today()
        today_str = today.isoformat()
        pub_iso = (today - timedelta(days=2)).isoformat() + "T10:00:00Z"
        created_iso = (today - timedelta(days=8)).isoformat() + "T10:00:00Z"
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            base = Path(td)
            (base / "logs").mkdir()
            (base / "data.json").write_text(json.dumps({
                "generated_at": f"{today_str}T10:00:00+00:00",
                "channels": [{"id": "UC_LEG1", "name": "Leg", "category": "History", "language": "English", "subs": 700, "video_count": 2, "created_at": created_iso}],
                "videos": [{"id": "VID_LEG1", "channel_id": "UC_LEG1", "channel_name": "Leg", "title": "Leg Vid", "category": "History", "language": "English", "published_at": pub_iso, "channel_created_at": created_iso, "channel_age_days": 8, "channel_subs": 700, "video_count": 2, "age_days": 2, "duration": 720, "view_count": 80000, "views_per_day": 40000.0, "views_7d_velocity": 40000.0, "views_per_sub": 114.0, "multiplier": 9.0}],
            }), encoding="utf-8")
            (base / "early_radar.json").write_text(json.dumps({"early_signals": [], "niche_clusters": []}), encoding="utf-8")
            (base / "baby_breakouts.json").write_text(json.dumps({"channels": []}), encoding="utf-8")
            (base / "predicted_niches.json").write_text(json.dumps({
                "updated_at": f"{today_str}T10:00:00+00:00",
                "data_generated_at": f"{today_str}T10:00:00+00:00",
                "baby_early_22lang": [{"video_id": "VID_LEG1", "channel_id": "UC_LEG1", "channel_name": "Leg", "title": "Leg Vid", "category": "History", "language": "English", "subs": 700, "video_count": 2, "view_count": 80000, "views_7d_velocity": 40000.0, "duration_min": 12, "channel_age_days": 8, "age_days": 2, "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none"}],
                "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
            }), encoding="utf-8")
            # Stale legacy file with lexicographically high hash "ffff..."
            (base / "logs" / "stage3_seen.json").write_text(json.dumps({
                "version": 2,
                "initialized": True,
                "updated_at": t1,
                "tracks": {"early_baby": {"baby:UC_LEG1": "ffffffffffff_stale_legacy"}},
            }), encoding="utf-8")

            # Run 1: migrates legacy once, sees updated evidence -> stores structured entry with rev >= 1 & legacy_logs_migrated=True
            self.assertEqual(s3.main(base_dir=base), 0)
            seen_after_1 = json.loads((base / "stage3_seen.json").read_text(encoding="utf-8"))
            self.assertTrue(seen_after_1.get("legacy_logs_migrated"))
            entry_1 = seen_after_1["tracks"]["early_baby"]["baby:UC_LEG1"]
            self.assertIsInstance(entry_1, dict)
            self.assertIn("sig", entry_1)
            self.assertIn("rev", entry_1)
            self.assertIn("updated_at", entry_1)

            # Mutate legacy file with an even higher lexicographic hash "zzzz..." -> Run 2 MUST ignore legacy (already migrated!)
            # AND unchanged signal MUST be suppressed (not repeated)!
            (base / "logs" / "stage3_seen.json").write_text(json.dumps({
                "version": 2,
                "initialized": True,
                "updated_at": "2099-01-01T00:00:00+00:00",
                "tracks": {"early_baby": {"baby:UC_LEG1": "zzzzzzzzzzzz_must_be_ignored"}},
            }), encoding="utf-8")
            self.assertEqual(s3.main(base_dir=base), 0)
            s3_after_2 = json.loads((base / "stage3_signals.json").read_text(encoding="utf-8"))
            seen_after_2 = json.loads((base / "stage3_seen.json").read_text(encoding="utf-8"))
            self.assertEqual(seen_after_2["tracks"]["early_baby"]["baby:UC_LEG1"]["sig"], entry_1["sig"])
            self.assertEqual(s3_after_2["tracks"]["early_baby"]["active_count"], 0)
            self.assertEqual(s3_after_2["tracks"]["early_baby"]["suppressed_unchanged"], 1)

    def test_bug3_parallel_visual_only_recompute_and_push_retry_preserve_active_signal(self) -> None:
        """Bug 3 proof: When Cloud visual_only runs stage3_signals.main() locally (writing newly active
        VID_OLD_B1 into local stage3_seen.json) BEFORE syncing, and then hits a parallel Windows T2 push
        (and even a push retry!), the second recompute MUST use the last successfully synced origin/main
        seen state as its base so VID_OLD_B1 stays ACTIVE (NOT dropped as previously_shown)."""
        import niche_predictor as npred
        import stage3_signals as s3

        today = fs.utc_today()
        today_str = today.isoformat()
        pub_iso = (today - timedelta(days=2)).isoformat() + "T10:00:00Z"
        created_iso = (today - timedelta(days=8)).isoformat() + "T10:00:00Z"
        t1 = f"{today_str}T10:00:00+00:00"
        t2 = f"{today_str}T12:00:00+00:00"

        v_old = {
            "id": "VID_OLD_B1", "channel_id": "UC_OLD_B1", "channel_name": "Old Baby",
            "title": "How Ancient Aqueducts Worked", "category": "History", "language": "English",
            "published_at": pub_iso, "channel_created_at": created_iso, "channel_age_days": 8,
            "channel_subs": 800, "video_count": 2, "age_days": 2, "duration": 720,
            "view_count": 85000, "views_per_day": 42500.0, "views_7d_velocity": 42500.0,
            "views_per_sub": 106.0, "multiplier": 9.0,
        }
        v_win_new = {
            "id": "VID_WIN_NEW2", "channel_id": "UC_WIN_NEW2", "channel_name": "Fresh PC Baby",
            "title": "Deep Sea Trench Engineering Mystery", "category": "Science", "language": "English",
            "published_at": pub_iso, "channel_created_at": created_iso, "channel_age_days": 7,
            "channel_subs": 900, "video_count": 2, "age_days": 2, "duration": 780,
            "view_count": 95000, "views_per_day": 47500.0, "views_7d_velocity": 47500.0,
            "views_per_sub": 105.0, "multiplier": 11.0,
        }

        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            root = Path(td)
            bare = root / "origin.git"
            pc = root / "pc"
            cloud = root / "cloud"
            bare.mkdir()
            _git(bare, "init", "--bare", "--initial-branch=main")

            seed = root / "seed"
            seed.mkdir()
            _git(seed, "init", "--initial-branch=main")
            _git(seed, "config", "user.name", "Seed")
            _git(seed, "config", "user.email", "seed@example.com")
            _git(seed, "remote", "add", "origin", str(bare))
            (seed / "data.json").write_text(json.dumps({
                "generated_at": t1,
                "channels": [{"id": "UC_OLD_B1", "name": "Old Baby", "category": "History", "language": "English", "subs": 800, "video_count": 2, "created_at": created_iso}],
                "videos": [v_old],
            }), encoding="utf-8")
            (seed / "baby_breakouts.json").write_text(json.dumps({"channels": []}), encoding="utf-8")
            (seed / "early_radar.json").write_text(json.dumps({"early_signals": [], "niche_clusters": []}), encoding="utf-8")
            (seed / "stage3_seen.json").write_text(json.dumps({
                "version": 2, "initialized": True, "updated_at": t1, "tracks": {},
            }), encoding="utf-8")
            (seed / "format_history_local.json").write_text(json.dumps({
                "date": today_str, "shared_history_migrated": True, "history": [], "checked_ids": [],
                "rows": [], "references": [], "queue": [], "attempts_date": today_str, "attempts_used": 0, "attempts_limit": 12,
            }), encoding="utf-8")
            (seed / "predicted_niches.json").write_text(json.dumps({
                "updated_at": t1, "data_generated_at": t1, "verified_recommendations": [{"id": "OLD_REC"}],
                "predicted_niches": [], "old_channel_breakouts": [], "baby_early_22lang": [], "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
            }), encoding="utf-8")
            (seed / "stage3_signals.json").write_text(json.dumps({
                "updated_at": t1, "data_generated_at": t1, "tracks": {},
            }), encoding="utf-8")
            _git(seed, "add", ".")
            _git(seed, "commit", "-m", "seed T1")
            _git(seed, "push", "origin", "main")

            _git(root, "clone", str(bare), str(pc))
            _git(root, "clone", str(bare), str(cloud))
            for c in (pc, cloud):
                _git(c, "config", "user.name", "Bot")
                _git(c, "config", "user.email", "bot@example.com")

            # 1) Cloud runs REAL visual_only pipeline locally on T1:
            #    format_scan confirms VID_OLD_B1 -> niche_predictor --recompute-visual-only -> stage3_signals.main()!
            #    NOTE: stage3_signals.main() writes VID_OLD_B1 into cloud/stage3_seen.json!
            (cloud / "format_history_local.json").write_text(json.dumps({
                "date": today_str,
                "shared_history_migrated": True,
                "history": [_make_concrete_result("VID_OLD_B1", "UC_OLD_B1", today_str=today_str)],
                "checked_ids": ["VID_OLD_B1"],
                "rows": [_make_concrete_result("VID_OLD_B1", "UC_OLD_B1", today_str=today_str)],
                "references": [],
                "queue": [],
                "attempts_date": today_str,
                "attempts_used": 1,
                "attempts_limit": 12,
                "stopped_reason": None,
            }), encoding="utf-8")
            self.assertEqual(npred.main(["--recompute-visual-only"], base_dir=cloud), 0)
            self.assertEqual(s3.main(base_dir=cloud), 0)
            cloud_s3_pass1 = json.loads((cloud / "stage3_signals.json").read_text(encoding="utf-8"))
            self.assertIn("VID_OLD_B1", {x.get("video_id") for x in cloud_s3_pass1["tracks"]["early_baby"]["active"]})
            # Confirm pass 1 DID write VID_OLD_B1 to local cloud/stage3_seen.json
            cloud_seen_pass1 = json.loads((cloud / "stage3_seen.json").read_text(encoding="utf-8"))
            self.assertIn("baby:UC_OLD_B1", cloud_seen_pass1["tracks"]["early_baby"])

            # 2) Parallel Windows push at T2 lands newer data.json + predicted_niches.json BEFORE Cloud pushes!
            (pc / "data.json").write_text(json.dumps({
                "generated_at": t2,
                "channels": [
                    {"id": "UC_OLD_B1", "name": "Old Baby", "category": "History", "language": "English", "subs": 800, "video_count": 2, "created_at": created_iso},
                    {"id": "UC_WIN_NEW2", "name": "Fresh PC Baby", "category": "Science", "language": "English", "subs": 900, "video_count": 2, "created_at": created_iso},
                ],
                "videos": [v_old, v_win_new],
            }), encoding="utf-8")
            (pc / "predicted_niches.json").write_text(json.dumps({
                "updated_at": t2, "data_generated_at": t2, "verified_recommendations": [{"id": "PC_FRESH_REC"}],
                "predicted_niches": [], "old_channel_breakouts": [], "baby_early_22lang": [], "pivot_breakouts": [],
                "niche_explorer": {"total_microniches": 0, "strong_signal_count": 0, "early_candidate_count": 0, "microniches": []},
            }), encoding="utf-8")
            (pc / "stage3_signals.json").write_text(json.dumps({
                "updated_at": t2, "data_generated_at": t2, "tracks": {},
            }), encoding="utf-8")
            self.assertEqual(du.sync_data_to_github(["data.json", "predicted_niches.json", "stage3_signals.json"], io.StringIO(), base_dir=pc), 0)

            # 3) Cloud pushes with simulated 1st-attempt push failure -> retry on attempt 2!
            orig_run_step = du.run_step
            push_attempts = {"count": 0}

            def _flaky_push(label, cmd, fh, cwd=None):
                if label.startswith("git push"):
                    push_attempts["count"] += 1
                    if push_attempts["count"] == 1:
                        return 1  # Force push retry!
                return orig_run_step(label, cmd, fh, cwd=cwd)

            with mock.patch.object(du, "run_step", side_effect=_flaky_push):
                rc_cloud = du.sync_data_to_github(
                    ["format_history_local.json", "predicted_niches.json", "stage3_signals.json", "stage3_seen.json"],
                    io.StringIO(),
                    commit_message="chore: cloud visual audit update [skip ci]",
                    base_dir=cloud,
                )
            self.assertEqual(rc_cloud, 0)
            self.assertEqual(push_attempts["count"], 2)

            # 4) Verify final origin/main: VID_OLD_B1 MUST STILL BE ACTIVE (NOT dropped as previously_shown!)
            verify = root / "verify"
            _git(root, "clone", str(bare), str(verify))
            final_s3 = json.loads((verify / "stage3_signals.json").read_text(encoding="utf-8"))
            final_pred = json.loads((verify / "predicted_niches.json").read_text(encoding="utf-8"))
            self.assertEqual(final_pred["data_generated_at"], t2)
            self.assertEqual(final_s3["data_generated_at"], t2)
            s3_active_vids = {x.get("video_id") for x in final_s3["tracks"]["early_baby"]["active"]}
            self.assertIn("VID_OLD_B1", s3_active_vids)

    def test_bug4_baby_unverified_baseline_to_confirmed_surfaces_once_then_suppresses(self) -> None:
        """Adversarial Baby test: 85000 views unchanged across runs:
        Run 1 (baseline, UNVERIFIED) -> active_count=0
        Run 2 (visual audit -> CONFIRMED, still 85000 views) -> active_count=1
        Run 3 (CONFIRMED unchanged, still 85000 views) -> active_count=0
        Plus backward compatibility: legacy confirmed entry in stage3_seen.json stays suppressed."""
        import stage3_signals as s3

        today = fs.utc_today()
        today_str = today.isoformat()
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            seen_path = Path(td) / "stage3_seen.json"
            baby_item = {
                "channel_id": "UC_BABY_85K",
                "channel_name": "Baby 85K",
                "video_id": "VID_BABY_85K",
                "title": "How Ancient Bridges Lasted 2000 Years",
                "category": "History",
                "language": "English",
                "subs": 800,
                "video_count": 2,
                "view_count": 85000,
                "views_7d_velocity": 42500.0,
                "duration_min": 12,
                "channel_age_days": 8,
                "age_days": 2,
            }
            # Run 1: baseline seeding with UNVERIFIED baby (85000 views)
            pred_unv = {"baby_early_22lang": [{**baby_item, "faceless_status": "UNVERIFIED"}]}
            r1 = s3.evaluate_tracks(early=None, baby=None, predicted=pred_unv, seen_path=seen_path, today=today, persist=True)
            self.assertTrue(r1["baseline_seeded_this_run"])
            self.assertEqual(r1["tracks"]["early_baby"]["active_count"], 0)
            self.assertEqual(r1["tracks"]["early_baby"]["unverified_count"], 1)

            # Run 2: visual audit confirms the SAME baby with UNCHANGED 85000 views -> MUST surface once as active!
            pred_conf = {
                "baby_early_22lang": [
                    {**baby_item, "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none"}
                ]
            }
            r2 = s3.evaluate_tracks(early=None, baby=None, predicted=pred_conf, seen_path=seen_path, today=today, persist=True)
            self.assertFalse(r2["baseline_seeded_this_run"])
            self.assertEqual(r2["tracks"]["early_baby"]["active_count"], 1)
            self.assertEqual(r2["tracks"]["early_baby"]["active"][0]["video_id"], "VID_BABY_85K")

            # Run 3: CONFIRMED unchanged (still 85000 views) -> MUST NOT repeat (active_count=0)!
            r3 = s3.evaluate_tracks(early=None, baby=None, predicted=pred_conf, seen_path=seen_path, today=today, persist=True)
            self.assertEqual(r3["tracks"]["early_baby"]["active_count"], 0)
            self.assertEqual(r3["tracks"]["early_baby"]["suppressed_unchanged"], 1)

            # Backward compatibility: old stage3_seen.json with bare hash / no faceless_status stays suppressed!
            legacy_seen_path = Path(td) / "legacy_confirmed_seen.json"
            confirmed_sig = r2["tracks"]["early_baby"]["active"][0]["evidence_signature"]
            legacy_seen_path.write_text(json.dumps({
                "version": 2,
                "initialized": True,
                "updated_at": today_str,
                "tracks": {"early_baby": {"baby:UC_BABY_85K": confirmed_sig}},
            }), encoding="utf-8")
            r_leg = s3.evaluate_tracks(early=None, baby=None, predicted=pred_conf, seen_path=legacy_seen_path, today=today, persist=True)
            self.assertEqual(r_leg["tracks"]["early_baby"]["active_count"], 0)
            self.assertEqual(r_leg["tracks"]["early_baby"]["suppressed_unchanged"], 1)

    def test_bug4_early_unverified_baseline_to_confirmed_surfaces_once_then_suppresses(self) -> None:
        """Adversarial Early test: 85000 views unchanged across runs:
        Run 1 (baseline, UNVERIFIED) -> active_count=0
        Run 2 (visual audit -> CONFIRMED, still 85000 views) -> active_count=1
        Run 3 (CONFIRMED unchanged, still 85000 views) -> active_count=0."""
        import stage3_signals as s3

        today = fs.utc_today()
        with tempfile.TemporaryDirectory(dir=_tmp_root()) as td:
            seen_path = Path(td) / "stage3_seen_early.json"
            early_item = {
                "video_id": "VID_EARLY_85K",
                "channel_id": "UC_EARLY_85K",
                "channel_name": "Early 85K",
                "title": "Why Roman Concrete Self-Heals",
                "category": "History",
                "age_days": 2,
                "subs": 1200,
                "views": 85000,
                "views_per_day": 42500.0,
                "duration_min": 11,
            }
            # Run 1: baseline seeding with UNVERIFIED early video (85000 views)
            early_unv = {"early_signals": [{**early_item, "faceless_status": "UNVERIFIED"}]}
            r1 = s3.evaluate_tracks(early=early_unv, baby=None, predicted={"baby_early_22lang": []}, seen_path=seen_path, today=today, persist=True)
            self.assertTrue(r1["baseline_seeded_this_run"])
            self.assertEqual(r1["tracks"]["early_baby"]["active_count"], 0)
            self.assertEqual(r1["tracks"]["early_baby"]["unverified_count"], 1)

            # Run 2: visual audit confirms VID_EARLY_85K with UNCHANGED 85000 views -> MUST surface once as active!
            early_conf = {
                "early_signals": [
                    {**early_item, "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none"}
                ]
            }
            r2 = s3.evaluate_tracks(early=early_conf, baby=None, predicted={"baby_early_22lang": []}, seen_path=seen_path, today=today, persist=True)
            self.assertFalse(r2["baseline_seeded_this_run"])
            self.assertEqual(r2["tracks"]["early_baby"]["active_count"], 1)
            self.assertEqual(r2["tracks"]["early_baby"]["active"][0]["video_id"], "VID_EARLY_85K")

            # Run 3: CONFIRMED unchanged (still 85000 views) -> MUST NOT repeat (active_count=0)!
            r3 = s3.evaluate_tracks(early=early_conf, baby=None, predicted={"baby_early_22lang": []}, seen_path=seen_path, today=today, persist=True)
            self.assertEqual(r3["tracks"]["early_baby"]["active_count"], 0)
            self.assertEqual(r3["tracks"]["early_baby"]["suppressed_unchanged"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
