#!/usr/bin/env python3
"""Portable 0-API, 0-network-push, 0-DB-write adversarial tests for daily_update sync.

Includes:
- Unit merge tests (channels, videos + counters, 3-way rotation_state, timestamped signal freshness, malformed JSON).
- Real local temporary bare-Git repo end-to-end tests:
  1. Parallel PC vs Cloud Git race (non-fast-forward push rejection -> automatic re-fetch + re-merge + push).
  2. PC-off / Cloud-on catch-up via sync_cloud_rotation_states_from_origin() + fresher-remote protection.
  3. Failed-push recovery preserving unsaved local retries without resurrecting completed retries.
  4. Last-loaded remote retry recovery (locks/last_loaded_remote_rotation_state.json) preventing retry resurrection.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import daily_update as du


def _iso_utc(hours_offset: int) -> str:
    dt = datetime.now(timezone.utc) + timedelta(hours=hours_offset)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _temp_root() -> Path:
    env_tmp = os.environ.get("TREND_RADAR_TEST_TMP")
    if env_tmp:
        p = Path(env_tmp)
        p.mkdir(parents=True, exist_ok=True)
        return p
    return Path(tempfile.gettempdir())


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


def _init_local_bare_and_clones(root: Path) -> tuple[Path, Path, Path]:
    """Create a local bare origin.git + pc_repo + cloud_repo strictly inside temp."""
    bare = root / "origin.git"
    seed = root / "seed"
    pc = root / "pc"
    cloud = root / "cloud"
    bare.mkdir(parents=True)
    seed.mkdir(parents=True)

    _git(bare, "init", "--bare", "--initial-branch=main")
    _git(seed, "init", "--initial-branch=main")
    _git(seed, "config", "user.email", "ci@test.local")
    _git(seed, "config", "user.name", "CI Test")
    _git(seed, "remote", "add", "origin", str(bare))

    t0 = _iso_utc(-6)
    (seed / "channels.json").write_text(
        json.dumps([{"channel_id": "UC_BASE", "name": "Base Channel"}], indent=2),
        encoding="utf-8",
    )
    (seed / "data.json").write_text(
        json.dumps({
            "generated_at": t0,
            "channels": [{"channel_id": "UC_BASE", "name": "Base Channel", "status": "ok", "is_monetized": True}],
            "videos": [{"id": "v_base", "channel_id": "UC_BASE", "view_count": 10000, "multiplier": 6.0}],
            "channel_count": 1, "ok_channel_count": 1, "monetized_channel_count": 1,
            "video_count": 1, "viral_count": 1, "mega_count": 1, "x5_count": 1,
            "x10_count": 0, "x50_count": 0, "x100_count": 0, "max_multiplier": 6.0,
        }),
        encoding="utf-8",
    )
    (seed / "rotation_state.json").write_text(
        json.dumps({
            "offset": 100, "runs": 10, "total_queries": 800, "last_run": t0,
            "retry_queue": [
                ["en", "English", "US", "History", "q_keep"],
                ["de", "German", "DE", "History", "q_done_by_cloud"],
                ["fr", "French", "FR", "History", "q_done_by_pc"],
            ],
        }, indent=2),
        encoding="utf-8",
    )
    (seed / "stage3_signals.json").write_text(
        json.dumps({"updated_at": t0, "source": "base"}),
        encoding="utf-8",
    )
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "initial base snapshot")
    _git(seed, "push", "origin", "main")

    _git(root, "clone", str(bare), str(pc))
    _git(root, "clone", str(bare), str(cloud))
    for clone in (pc, cloud):
        _git(clone, "config", "user.email", "ci@test.local")
        _git(clone, "config", "user.name", "CI Test")
    return bare, pc, cloud


def _read_origin_json(bare: Path, fname: str) -> object:
    r = _git(bare, "show", f"main:{fname}")
    return json.loads(r.stdout)


class TestSyncAdversarial(unittest.TestCase):
    def test_merge_channel_list_by_id_preserves_both_sides_and_overlap_policy(self) -> None:
        local = [
            {"channel_id": "UC_1", "name": "Ch1 Local", "faceless_status": "CONFIRMED"},
            {"channel_id": "UC_2", "name": "Ch2 Local"},
        ]
        remote = [
            {"channel_id": "UC_1", "name": "Ch1 Remote", "faceless_status": "UNVERIFIED"},
            {"channel_id": "UC_3", "name": "Ch3 Remote"},
        ]
        merged_local_wins, added_l = du.merge_channel_list_by_id(local, remote, prefer_remote_on_overlap=False)
        by_id_l = {c["channel_id"]: c for c in merged_local_wins}
        self.assertEqual(set(by_id_l.keys()), {"UC_1", "UC_2", "UC_3"})
        self.assertEqual(added_l, 1)
        self.assertEqual(by_id_l["UC_1"]["name"], "Ch1 Local")
        self.assertEqual(by_id_l["UC_1"]["faceless_status"], "CONFIRMED")

        merged_remote_wins, added_r = du.merge_channel_list_by_id(local, remote, prefer_remote_on_overlap=True)
        by_id_r = {c["channel_id"]: c for c in merged_remote_wins}
        self.assertEqual(set(by_id_r.keys()), {"UC_1", "UC_2", "UC_3"})
        self.assertEqual(added_r, 1)
        self.assertEqual(by_id_r["UC_1"]["name"], "Ch1 Remote")

    def test_merge_video_list_by_id_dedupes_and_recomputes_all_counters(self) -> None:
        local = [
            {"id": "v1", "channel_id": "UC_1", "view_count": 50000, "multiplier": 12.0},
            {"id": "v2", "channel_id": "UC_2", "view_count": 90000, "multiplier": 55.0},
        ]
        remote = [
            {"id": "v1", "channel_id": "UC_1", "view_count": 40000, "multiplier": 10.0},
            {"id": "v3", "channel_id": "UC_3", "view_count": 30000, "multiplier": 6.0},
        ]
        merged, added = du.merge_video_list_by_id(local, remote)
        self.assertEqual(added, 1)
        self.assertEqual({v["id"] for v in merged}, {"v1", "v2", "v3"})
        payload = du.recompute_data_counters({
            "channels": [
                {"channel_id": "UC_1", "status": "ok", "is_monetized": True},
                {"channel_id": "UC_2", "status": "ok", "is_monetized": False},
                {"channel_id": "UC_3", "status": "error", "is_monetized": False},
            ],
            "videos": merged,
        })
        self.assertEqual(payload["channel_count"], 3)
        self.assertEqual(payload["ok_channel_count"], 2)
        self.assertEqual(payload["monetized_channel_count"], 1)
        self.assertEqual(payload["video_count"], 3)
        self.assertEqual(payload["x5_count"], 3)
        self.assertEqual(payload["x10_count"], 2)
        self.assertEqual(payload["x50_count"], 1)
        self.assertEqual(payload["max_multiplier"], 55.0)

    def test_merge_rotation_state_3way_never_rewinds_or_resurrects_completed_retries(self) -> None:
        q_keep = ["en", "English", "US", "History", "q_keep"]
        q_done_local = ["de", "German", "DE", "History", "q_done_local"]
        q_done_remote = ["fr", "French", "FR", "History", "q_done_remote"]
        q_new_local = ["es", "Spanish", "ES", "Science", "q_new_local"]
        q_new_remote = ["ja", "Japanese", "JP", "Science", "q_new_remote"]

        base = {
            "offset": 100, "runs": 10, "total_queries": 800,
            "last_run": _iso_utc(-4),
            "retry_queue": [q_keep, q_done_local, q_done_remote],
        }
        local = {
            "offset": 120, "runs": 11, "total_queries": 800,
            "last_run": _iso_utc(-1),
            "retry_queue": [q_keep, q_done_remote, q_new_local],
        }
        remote = {
            "offset": 140, "runs": 12, "total_queries": 800,
            "last_run": _iso_utc(-2),
            "retry_queue": [q_keep, q_done_local, q_new_remote],
        }
        merged, added = du.merge_rotation_state(local, remote, base_data=base)
        self.assertEqual(merged["offset"], 140)
        self.assertEqual(merged["runs"], 12)
        self.assertEqual(merged["last_run"], local["last_run"])
        self.assertEqual(added, 1)
        qs = {r[4] for r in merged["retry_queue"]}
        self.assertEqual(qs, {"q_keep", "q_new_local", "q_new_remote"})
        self.assertNotIn("q_done_local", qs)
        self.assertNotIn("q_done_remote", qs)

    def test_merge_json_with_remote_dict_cache_and_malformed_type_rejection(self) -> None:
        with tempfile.TemporaryDirectory(dir=str(_temp_root())) as td:
            p = Path(td)
            log = io.StringIO()
            lm, rm, dm = p / "lm.json", p / "rm.json", p / "dm.json"
            lm.write_text(json.dumps({"UC_1": {"monetized": True}, "UC_2": {"monetized": False}}), encoding="utf-8")
            rm.write_text(json.dumps({"UC_1": {"monetized": False}, "UC_3": {"monetized": True}}), encoding="utf-8")
            du.merge_json_with_remote("monetization_cache.json", lm, rm, dm, log)
            out = json.loads(dm.read_text(encoding="utf-8"))
            self.assertEqual(set(out.keys()), {"UC_1", "UC_2", "UC_3"})
            self.assertTrue(out["UC_1"]["monetized"])

            bad_l, bad_r, bad_d = p / "bad_l.json", p / "bad_r.json", p / "bad_d.json"
            bad_l.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
            bad_r.write_text(json.dumps([]), encoding="utf-8")
            with self.assertRaises(ValueError):
                du.merge_json_with_remote("channels.json", bad_l, bad_r, bad_d, log)

    def test_real_git_parallel_race_retries_push_and_preserves_both_sides(self) -> None:
        """Real local bare Git race: Cloud pushes right before PC's first push -> PC gets non-fast-forward rejection,
        re-fetches origin/main, re-merges channels/videos/rotation_state, and pushes cleanly on attempt 2."""
        with tempfile.TemporaryDirectory(dir=str(_temp_root())) as td:
            bare, pc, cloud = _init_local_bare_and_clones(Path(td))
            log = io.StringIO()
            t_cloud = _iso_utc(-2)
            t_pc = _iso_utc(-1)

            # Both sides record base rotation before their parallel scans
            pc_base = du.sync_cloud_rotation_states_from_origin(log, repo_dir=pc)
            cloud_base = du.sync_cloud_rotation_states_from_origin(log, repo_dir=cloud)

            # Prepare Cloud's local scan result (completes q_done_by_cloud, adds q_new_cloud)
            (cloud / "channels.json").write_text(json.dumps([
                {"channel_id": "UC_BASE", "name": "Base Channel"},
                {"channel_id": "UC_CLOUD", "name": "Cloud Discovered"},
            ]), encoding="utf-8")
            (cloud / "data.json").write_text(json.dumps({
                "generated_at": t_cloud,
                "channels": [
                    {"channel_id": "UC_BASE", "name": "Base Channel", "status": "ok", "is_monetized": True},
                    {"channel_id": "UC_CLOUD", "name": "Cloud Discovered", "status": "ok", "is_monetized": True},
                ],
                "videos": [
                    {"id": "v_base", "channel_id": "UC_BASE", "view_count": 10000, "multiplier": 6.0},
                    {"id": "v_cloud", "channel_id": "UC_CLOUD", "view_count": 90000, "multiplier": 55.0},
                ],
            }), encoding="utf-8")
            (cloud / "rotation_state.json").write_text(json.dumps({
                "offset": 140, "runs": 12, "total_queries": 800, "last_run": t_cloud,
                "retry_queue": [
                    ["en", "English", "US", "History", "q_keep"],
                    ["fr", "French", "FR", "History", "q_done_by_pc"],
                    ["ja", "Japanese", "JP", "Science", "q_new_cloud"],
                ],
            }), encoding="utf-8")

            # Prepare PC's local scan result (completes q_done_by_pc, adds q_new_pc)
            (pc / "channels.json").write_text(json.dumps([
                {"channel_id": "UC_BASE", "name": "Base Channel"},
                {"channel_id": "UC_PC", "name": "PC Discovered"},
            ]), encoding="utf-8")
            (pc / "data.json").write_text(json.dumps({
                "generated_at": t_pc,
                "channels": [
                    {"channel_id": "UC_BASE", "name": "Base Channel", "status": "ok", "is_monetized": True},
                    {"channel_id": "UC_PC", "name": "PC Discovered", "status": "ok", "is_monetized": False},
                ],
                "videos": [
                    {"id": "v_base", "channel_id": "UC_BASE", "view_count": 10000, "multiplier": 6.0},
                    {"id": "v_pc", "channel_id": "UC_PC", "view_count": 70000, "multiplier": 15.0},
                ],
            }), encoding="utf-8")
            (pc / "rotation_state.json").write_text(json.dumps({
                "offset": 120, "runs": 11, "total_queries": 800, "last_run": t_pc,
                "retry_queue": [
                    ["en", "English", "US", "History", "q_keep"],
                    ["de", "German", "DE", "History", "q_done_by_cloud"],
                    ["es", "Spanish", "ES", "Science", "q_new_pc"],
                ],
            }), encoding="utf-8")

            # Inject a true race: right before PC's FIRST `git push`, Cloud pushes to bare origin.git!
            real_run_step = du.run_step
            race_fired = {"done": False}

            def racing_run_step(label, cmd, log_fh, cwd=None):
                if not race_fired["done"] and "git push (sync attempt 1/" in label:
                    race_fired["done"] = True
                    c_rc = du.sync_data_to_github(
                        ["channels.json", "data.json", "rotation_state.json"],
                        log_fh,
                        base_dir=cloud,
                        base_rotation_states=cloud_base,
                    )
                    assert c_rc == 0, f"Cloud race push failed: {c_rc}"
                return real_run_step(label, cmd, log_fh, cwd=cwd)

            with mock.patch.object(du, "run_step", side_effect=racing_run_step):
                rc = du.sync_data_to_github(
                    ["channels.json", "data.json", "rotation_state.json"],
                    log,
                    base_dir=pc,
                    base_rotation_states=pc_base,
                )

            self.assertEqual(rc, 0, log.getvalue())
            self.assertTrue(race_fired["done"])
            self.assertIn("Push rejected on attempt 1/", log.getvalue())

            # Verify bare origin/main preserved BOTH PC and Cloud data & merged rotation_state cleanly
            origin_ch = _read_origin_json(bare, "channels.json")
            self.assertEqual({c["channel_id"] for c in origin_ch}, {"UC_BASE", "UC_CLOUD", "UC_PC"})
            origin_data = _read_origin_json(bare, "data.json")
            self.assertEqual({v["id"] for v in origin_data["videos"]}, {"v_base", "v_cloud", "v_pc"})
            self.assertEqual(origin_data["channel_count"], 3)
            self.assertEqual(origin_data["monetized_channel_count"], 2)
            self.assertEqual(origin_data["x50_count"], 1)
            origin_rot = _read_origin_json(bare, "rotation_state.json")
            self.assertEqual(origin_rot["offset"], 140)
            self.assertEqual(origin_rot["runs"], 12)
            origin_qs = {r[4] for r in origin_rot["retry_queue"]}
            self.assertEqual(origin_qs, {"q_keep", "q_new_cloud", "q_new_pc"})

    def test_real_git_pc_off_cloud_on_and_newer_signal_protection(self) -> None:
        """PC is offline while Cloud completes a run and writes newer stage3_signals;
        when PC wakes up, it adopts Cloud's rotation cursor/retries and never clobbers newer remote signals."""
        with tempfile.TemporaryDirectory(dir=str(_temp_root())) as td:
            bare, pc, cloud = _init_local_bare_and_clones(Path(td))
            log = io.StringIO()
            t_cloud = _iso_utc(-1)
            t_pc_stale = _iso_utc(-3)

            # Cloud runs while PC is off
            cloud_base = du.sync_cloud_rotation_states_from_origin(log, repo_dir=cloud)
            (cloud / "rotation_state.json").write_text(json.dumps({
                "offset": 180, "runs": 15, "total_queries": 800, "last_run": t_cloud,
                "retry_queue": [
                    ["en", "English", "US", "History", "q_keep"],
                    ["fr", "French", "FR", "History", "q_done_by_pc"],
                    ["ko", "Korean", "KR", "History", "q_cloud_offline_add"],
                ],
            }), encoding="utf-8")
            (cloud / "stage3_signals.json").write_text(
                json.dumps({"updated_at": t_cloud, "source": "cloud_newer"}),
                encoding="utf-8",
            )
            self.assertEqual(
                du.sync_data_to_github(
                    ["rotation_state.json", "stage3_signals.json"],
                    log,
                    base_dir=cloud,
                    base_rotation_states=cloud_base,
                ),
                0,
            )

            # PC wakes up, fetches origin/main, reconciles rotation_state
            _git(pc, "fetch", "origin", "main")
            # Seed PC's last_synced from base before PC went offline
            base_rot = json.loads((pc / "rotation_state.json").read_text(encoding="utf-8"))
            (pc / "locks").mkdir(exist_ok=True)
            (pc / "locks" / "last_synced_rotation_state.json").write_text(
                json.dumps({"rotation_state.json": base_rot}),
                encoding="utf-8",
            )
            pc_base = du.sync_cloud_rotation_states_from_origin(log, repo_dir=pc)
            reconciled = json.loads((pc / "rotation_state.json").read_text(encoding="utf-8"))
            self.assertEqual(reconciled["offset"], 180)
            self.assertEqual(reconciled["runs"], 15)
            reconciled_qs = {r[4] for r in reconciled["retry_queue"]}
            self.assertIn("q_cloud_offline_add", reconciled_qs)
            self.assertNotIn("q_done_by_cloud", reconciled_qs)

            # Even if PC holds a stale stage3_signals.json, pushing must keep Cloud's newer snapshot
            (pc / "stage3_signals.json").write_text(
                json.dumps({"updated_at": t_pc_stale, "source": "pc_stale"}),
                encoding="utf-8",
            )
            self.assertEqual(
                du.sync_data_to_github(
                    ["stage3_signals.json"],
                    log,
                    base_dir=pc,
                    base_rotation_states=pc_base,
                ),
                0,
            )
            self.assertEqual(_read_origin_json(bare, "stage3_signals.json")["source"], "cloud_newer")

    def test_real_git_failed_push_and_last_loaded_retry_recovery(self) -> None:
        """Tests both:
        (A) Failed push leaves unsaved local completion/new retry intact across next startup reconciliation.
        (B) last_loaded_remote_rotation_state.json prevents resurrecting a cloud retry that PC already completed locally."""
        with tempfile.TemporaryDirectory(dir=str(_temp_root())) as td:
            bare, pc, cloud = _init_local_bare_and_clones(Path(td))
            log = io.StringIO()

            # Step 1: Cloud pushes a new retry item `q_cloud_retry`
            t1 = _iso_utc(-4)
            cloud_base = du.sync_cloud_rotation_states_from_origin(log, repo_dir=cloud)
            (cloud / "rotation_state.json").write_text(json.dumps({
                "offset": 130, "runs": 11, "total_queries": 800, "last_run": t1,
                "retry_queue": [
                    ["en", "English", "US", "History", "q_keep"],
                    ["pt", "Portuguese", "BR", "History", "q_cloud_retry"],
                ],
            }), encoding="utf-8")
            self.assertEqual(
                du.sync_data_to_github(["rotation_state.json"], log, base_dir=cloud, base_rotation_states=cloud_base),
                0,
            )

            # Step 2: PC fetches & loads Cloud's rotation state (saves locks/last_loaded_remote_rotation_state.json)
            _git(pc, "fetch", "origin", "main")
            pc_base_1 = du.sync_cloud_rotation_states_from_origin(log, repo_dir=pc)
            self.assertTrue((pc / "locks" / "last_loaded_remote_rotation_state.json").exists())

            # Step 3: PC completes `q_cloud_retry` locally and adds `q_pc_unsaved`, then its push FAILS
            t2 = _iso_utc(-2)
            (pc / "rotation_state.json").write_text(json.dumps({
                "offset": 150, "runs": 12, "total_queries": 800, "last_run": t2,
                "retry_queue": [
                    ["en", "English", "US", "History", "q_keep"],
                    ["it", "Italian", "IT", "History", "q_pc_unsaved"],
                ],
            }), encoding="utf-8")

            real_run_step = du.run_step

            def fail_push(label, cmd, log_fh, cwd=None):
                if "git push (sync" in label:
                    return 1
                return real_run_step(label, cmd, log_fh, cwd=cwd)

            with mock.patch.object(du, "run_step", side_effect=fail_push):
                rc_fail = du.sync_data_to_github(
                    ["rotation_state.json"],
                    log,
                    max_attempts=1,
                    base_dir=pc,
                    base_rotation_states=pc_base_1,
                )
            self.assertNotEqual(rc_fail, 0)

            # Step 4: On PC's next startup (origin/main STILL has `q_cloud_retry`!), reconciliation uses
            # last_loaded_remote_rotation_state.json as base -> MUST NOT resurrect `q_cloud_retry` and MUST keep `q_pc_unsaved`!
            _git(pc, "fetch", "origin", "main")
            pc_base_2 = du.sync_cloud_rotation_states_from_origin(log, repo_dir=pc)
            local_after = json.loads((pc / "rotation_state.json").read_text(encoding="utf-8"))
            local_qs = {r[4] for r in local_after["retry_queue"]}
            self.assertEqual(local_qs, {"q_keep", "q_pc_unsaved"})
            self.assertNotIn("q_cloud_retry", local_qs)

            # Step 5: Now PC pushes successfully -> origin/main reflects PC's completion and unsaved retry
            self.assertEqual(
                du.sync_data_to_github(["rotation_state.json"], log, base_dir=pc, base_rotation_states=pc_base_2),
                0,
            )
            final_origin_rot = _read_origin_json(bare, "rotation_state.json")
            self.assertEqual({r[4] for r in final_origin_rot["retry_queue"]}, {"q_keep", "q_pc_unsaved"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
