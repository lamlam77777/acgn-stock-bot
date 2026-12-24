import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

try:
    import discord  # noqa: F401
except ImportError:
    import tests.test_reliability  # noqa: F401

import bot as bot_mod
from storage import SubscriptionStore


class _FakeBotForHardening:
    """輕量級測試替身，直接綁定 ACGNStockBot 的備份、GCS 與啟動／關機理由方法。"""

    _read_linux_boot_id = staticmethod(bot_mod.ACGNStockBot._read_linux_boot_id)
    _read_git_short_sha = staticmethod(bot_mod.ACGNStockBot._read_git_short_sha)
    _format_restart_marker = staticmethod(bot_mod.ACGNStockBot._format_restart_marker)
    _read_restart_reason_marker = bot_mod.ACGNStockBot._read_restart_reason_marker
    _detect_shutdown_reason = bot_mod.ACGNStockBot._detect_shutdown_reason
    _resolve_startup_restart_reason = bot_mod.ACGNStockBot._resolve_startup_restart_reason
    _notify_startup_ready = bot_mod.ACGNStockBot._notify_startup_ready
    _run_gcloud_subprocess = staticmethod(bot_mod.ACGNStockBot._run_gcloud_subprocess)
    _sync_backup_to_gcs = bot_mod.ACGNStockBot._sync_backup_to_gcs
    _prune_gcs_backups = bot_mod.ACGNStockBot._prune_gcs_backups
    _record_backup_health = bot_mod.ACGNStockBot._record_backup_health
    _get_db_backup_lock = bot_mod.ACGNStockBot._get_db_backup_lock
    _handle_corrupt_gcs_queue = bot_mod.ACGNStockBot._handle_corrupt_gcs_queue
    _load_pending_gcs_uploads = bot_mod.ACGNStockBot._load_pending_gcs_uploads
    _get_pending_gcs_upload_filenames = bot_mod.ACGNStockBot._get_pending_gcs_upload_filenames
    _save_pending_gcs_uploads = bot_mod.ACGNStockBot._save_pending_gcs_uploads
    _enqueue_pending_gcs_upload = bot_mod.ACGNStockBot._enqueue_pending_gcs_upload
    _remove_pending_gcs_upload = bot_mod.ACGNStockBot._remove_pending_gcs_upload
    _retry_pending_gcs_uploads = bot_mod.ACGNStockBot._retry_pending_gcs_uploads
    run_db_backup = bot_mod.ACGNStockBot.run_db_backup
    _establish_post_round_baseline_backup = bot_mod.ACGNStockBot._establish_post_round_baseline_backup
    _on_realtime_connection_state = bot_mod.ACGNStockBot._on_realtime_connection_state

    def __init__(self, store: SubscriptionStore, marker_path: str) -> None:
        self.store = store
        self._restart_marker_path = marker_path
        self._prev_alive_ts_raw: str | None = None
        self._prev_boot_id: str | None = None
        self._prev_git_sha: str | None = None
        self._prev_shutdown_clean: str | None = None
        self._prev_shutdown_reason: str | None = None
        self._shutdown_signal_name: str = "SIGTERM"
        self.realtime = SimpleNamespace(_desired_subs={"a": 1})
        self.sent_channel_embeds: list = []
        self.sent_owner_dms: list = []
        self._sys_notify_cfg = None
        self._db_backup_lock = None
        self._bg_tasks: set[asyncio.Task] = set()

    async def wait_until_ready(self) -> None:
        return None

    async def _run_db(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def get_system_notify_config(self):
        return self._sys_notify_cfg

    async def _send_system_status_notice(self, embed, timeout: float = 8.0) -> bool:
        self.sent_channel_embeds.append(embed)
        return True

    async def _notify_owners_dm(self, embed) -> None:
        self.sent_owner_dms.append(embed)

    def _write_health_status(self) -> None:
        return None


class TestBackupAndRestartHardening(unittest.IsolatedAsyncioTestCase):
    async def test_startup_restore_alert_dms_owners_without_system_notify_channel(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            store.last_restore_info = {
                "backup_name": "daily_20261218_000000_000_abcd1234.db.gz",
                "reason": "corrupted:file is not a database",
                "quarantine_dir": str(Path(tmp) / "backups" / "corrupted" / "20261219_000000_1"),
                "restored_at": time.time(),
                "backup_age_sec": 3600.0,
            }
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            fake._sys_notify_cfg = None  # 未設定 SYSTEM_NOTIFY_CHANNEL_ID

            with patch.object(bot_mod.asyncio, "sleep", new=AsyncMock(return_value=None)):
                await fake._notify_startup_ready()

            self.assertEqual(len(fake.sent_channel_embeds), 0)
            self.assertEqual(len(fake.sent_owner_dms), 1)
            dm_embed = fake.sent_owner_dms[0]
            self.assertIn("自動還原", dm_embed.title)
            field_names = [f["name"] if isinstance(f, dict) else f.name for f in dm_embed.fields]
            self.assertTrue(any("備份年齡" in n for n in field_names))

    async def test_gcloud_subprocess_kills_and_waits_on_timeout(self):
        killed = False
        waited = False

        class _HangingProc:
            returncode = None

            async def communicate(self):
                await asyncio.sleep(5.0)
                return b"", b""

            def kill(self):
                nonlocal killed
                killed = True

            async def wait(self):
                nonlocal waited
                waited = True
                return -9

        with patch.object(bot_mod.asyncio, "create_subprocess_exec", new=AsyncMock(return_value=_HangingProc())):
            with self.assertRaises(asyncio.TimeoutError):
                await bot_mod.ACGNStockBot._run_gcloud_subprocess("storage", "ls", "gs://demo/", timeout=0.01)

        self.assertTrue(killed)
        self.assertTrue(waited)

    async def test_sync_backup_to_gcs_uploads_gz_before_sha256(self):
        calls: list[tuple[str, ...]] = []

        async def _fake_run(*args, timeout=60.0):
            calls.append(tuple(args))
            return (0, "", "")

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_run_gcloud_subprocess", side_effect=_fake_run),
            ):
                ok, err = await fake._sync_backup_to_gcs("/tmp/a.db.gz", "/tmp/a.db.gz.sha256")
            self.assertTrue(ok)
            self.assertIsNone(err)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0], ("storage", "cp", "/tmp/a.db.gz", "gs://demo-bucket/"))
            self.assertEqual(calls[1], ("storage", "cp", "/tmp/a.db.gz.sha256", "gs://demo-bucket/"))

            # 若 .db.gz 上傳失敗，絕不可上傳 .sha256
            calls.clear()

            async def _fail_first(*args, timeout=60.0):
                calls.append(tuple(args))
                return (1, "", "permission denied")

            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_run_gcloud_subprocess", side_effect=_fail_first),
            ):
                ok2, err2 = await fake._sync_backup_to_gcs("/tmp/a.db.gz", "/tmp/a.db.gz.sha256")
            self.assertFalse(ok2)
            self.assertIn("permission denied", err2 or "")
            self.assertEqual(len(calls), 1)

    async def test_prune_gcs_backups_skips_when_prune_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            mock_run = AsyncMock()
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(bot_mod, "GCS_BACKUP_PRUNE_ENABLED", False),
                patch.object(fake, "_run_gcloud_subprocess", new=mock_run),
            ):
                deleted, err = await fake._prune_gcs_backups()
            self.assertEqual(deleted, 0)
            self.assertIsNone(err)
            mock_run.assert_not_called()

    async def test_restart_reason_detection_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker_p = Path(tmp) / ".restart_reason.json"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(marker_p))

            # 1. deploy.yml 標記檔
            marker_p.write_text(
                json.dumps({"reason": "auto_deploy", "sha": "57281a9", "ts": int(time.time())}),
                encoding="utf-8",
            )
            fake._prev_git_sha = "443847d"
            reason_deploy = await fake._detect_shutdown_reason()
            self.assertIn("自動部署更新", reason_deploy)
            self.assertIn("57281a9", reason_deploy)

            m = fake._read_restart_reason_marker(consume=True)
            self.assertFalse(marker_p.exists())
            startup_deploy = fake._resolve_startup_restart_reason(
                curr_boot_id="boot-1",
                curr_sha="57281a9",
                marker=m,
            )
            self.assertIn("443847d", startup_deploy)
            self.assertIn("57281a9", startup_deploy)

            # 2. boot_id 變更（系統安全更新重開機）
            fake._prev_boot_id = "boot-old"
            fake._prev_shutdown_clean = "1"
            fake._prev_shutdown_reason = "系統安全更新自動重開機（unattended-upgrades）"
            startup_reboot = fake._resolve_startup_restart_reason(
                curr_boot_id="boot-new",
                curr_sha="57281a9",
                marker=None,
            )
            self.assertIn("系統安全更新", startup_reboot)

            # 3. 未經優雅關機（OOM / SIGKILL）
            fake._prev_boot_id = "boot-new"
            fake._prev_alive_ts_raw = str(int(time.time()) - 30)
            fake._prev_shutdown_clean = "0"
            fake._prev_shutdown_reason = ""
            fake._prev_git_sha = "57281a9"
            startup_crash = fake._resolve_startup_restart_reason(
                curr_boot_id="boot-new",
                curr_sha="57281a9",
                marker=None,
            )
            self.assertIn("異常中斷", startup_crash)


    async def test_prune_gcs_backups_skips_when_prune_hold_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            bdir.mkdir(parents=True, exist_ok=True)
            SubscriptionStore._set_backup_prune_hold(
                bdir,
                reason="simulated anomaly",
                unhealthy_filename="daily_bad.db.gz",
                newest_size=100,
                core_records=0,
            )
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            mock_run = AsyncMock()
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(bot_mod, "GCS_BACKUP_PRUNE_ENABLED", True),
                patch.object(fake, "_run_gcloud_subprocess", new=mock_run),
            ):
                deleted, err = await fake._prune_gcs_backups()
            self.assertEqual(deleted, 0)
            self.assertIsNone(err)
            mock_run.assert_not_called()

    async def test_daily_backup_loop_requires_verified_sha256_before_skipping(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            bdir.mkdir(parents=True, exist_ok=True)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            # 1. 僅有未完成/缺 .sha256 的近期 daily 備份 -> 不可跳過，必須執行新備份
            partial_gz = bdir / "daily_20261219_000000_000_part0001.db.gz"
            partial_gz.write_bytes(b"incomplete")
            run_mock = AsyncMock(return_value={
                "filename": "daily_new.db.gz",
                "size_bytes": 1024,
                "duration_sec": 0.01,
                "pruned": 0,
                "gcs_enabled": False,
                "gcs_synced": False,
                "gcs_pruned": 0,
            })
            with patch.object(fake, "run_db_backup", new=run_mock):
                await getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "coro", getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop))(fake)
            run_mock.assert_awaited_once_with(prefix="daily")

            # 2. 有 .sha256 但雜湊值不符 -> 仍不可跳過
            (bdir / f"{partial_gz.name}.sha256").write_text(f"{'0' * 64}  {partial_gz.name}\n", encoding="utf-8")
            run_mock.reset_mock()
            with patch.object(fake, "run_db_backup", new=run_mock):
                await getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "coro", getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop))(fake)
            run_mock.assert_awaited_once_with(prefix="daily")

            # 3. 真正完整且通過 SHA-256 驗證的近期 daily 備份 -> 才允許跳過新備份
            partial_gz.unlink()
            (bdir / f"{partial_gz.name}.sha256").unlink()
            store.create_hot_backup(prefix="daily", retention_days=7)
            run_mock.reset_mock()
            with patch.object(fake, "run_db_backup", new=run_mock):
                await getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "coro", getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop))(fake)
            run_mock.assert_not_awaited()

    async def test_background_gcs_sync_health_deferred_until_completion_and_drained_on_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            gate = asyncio.Event()
            sync_result = (False, "gcs timeout")

            async def _delayed_sync(gz_path, sha_path):
                await gate.wait()
                return sync_result

            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_sync_backup_to_gcs", side_effect=_delayed_sync),
                patch.object(fake, "_prune_gcs_backups", new=AsyncMock(return_value=(0, None))),
            ):
                info = await fake.run_db_backup(prefix="pre_round", sync_gcs=True, sync_gcs_in_background=True)
                self.assertTrue(info["gcs_sync_pending"])
                # 背景上傳尚未結束前，僅記錄本機成功，不可提前標記 GCS 或整體備份成功
                self.assertIsNotNone(store.get_meta("last_db_local_backup_ok_ts"))
                self.assertIsNone(store.get_meta("last_db_gcs_sync_ok_ts"))
                self.assertIsNone(store.get_meta("last_db_backup_ok_ts"))

                # 釋放背景任務並回傳失敗 -> 應累計失敗次數而非標記健康
                gate.set()
                await asyncio.gather(*list(fake._bg_tasks))
                self.assertEqual(store.get_meta("db_backup_fail_streak"), "1")
                self.assertIsNone(store.get_meta("last_db_gcs_sync_ok_ts"))

                # 第 2 次背景上傳成功 -> 完成後才標記 GCS 與整體健康並歸零失敗次數
                gate.clear()
                sync_result = (True, None)
                await fake.run_db_backup(prefix="pre_round", sync_gcs=True, sync_gcs_in_background=True)
                gate.set()
                await asyncio.gather(*list(fake._bg_tasks))
                self.assertEqual(store.get_meta("db_backup_fail_streak"), "0")
                self.assertIsNotNone(store.get_meta("last_db_gcs_sync_ok_ts"))
                self.assertIsNotNone(store.get_meta("last_db_backup_ok_ts"))

            # 驗證 close() 會等待執行中的 _bg_tasks 完成後再關閉
            drained = False

            async def _short_bg():
                nonlocal drained
                await asyncio.sleep(0.02)
                drained = True

            t_bg = asyncio.create_task(_short_bg())
            fake._bg_tasks.add(t_bg)
            t_bg.add_done_callback(fake._bg_tasks.discard)
            fake._shutdown_notified = True
            fake.is_closed = lambda: True
            fake.realtime = SimpleNamespace(stop=AsyncMock())
            fake.refresh_company_catalog_loop = SimpleNamespace(cancel=lambda: None)
            fake.refresh_rank_users_loop = SimpleNamespace(cancel=lambda: None)
            fake._round_scheduler_task = None
            fake._museum_prefetch_task = None
            fake._cancel_ddp_disconnect_grace_task = lambda: None
            fake._ddp_recovery_tasks = set()
            fake._foundation_end_tasks = {}
            fake._market_window_tasks = {}
            fake.scheduled_push_loop = SimpleNamespace(cancel=lambda: None)
            fake.ddp_sync_watchdog_loop = SimpleNamespace(cancel=lambda: None)
            fake.vip_watch_loop = SimpleNamespace(cancel=lambda: None)
            fake.daily_db_backup_loop = SimpleNamespace(cancel=lambda: None)
            fake.storyteller = SimpleNamespace(close=AsyncMock())
            fake.api = SimpleNamespace(close=AsyncMock())
            shim = object.__new__(bot_mod.ACGNStockBot)
            shim.__dict__.update(fake.__dict__)
            shim._detect_shutdown_reason = AsyncMock(return_value="test")
            shim._run_db = fake._run_db
            shim.is_closed = lambda: True
            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=AsyncMock(), create=True):
                await shim.close()
            self.assertTrue(drained)

    async def test_cancelled_bg_gcs_sync_persists_retry_queue_and_retries_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            started = asyncio.Event()

            async def _hanging_sync(gz_path, sha_path):
                started.set()
                await asyncio.sleep(30.0)
                return (True, None)

            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_sync_backup_to_gcs", side_effect=_hanging_sync),
            ):
                info = await fake.run_db_backup(prefix="pre_round", sync_gcs=True, sync_gcs_in_background=True)
                await asyncio.wait_for(started.wait(), timeout=2.0)
                # 模擬關機超時取消背景上傳任務
                for t in list(fake._bg_tasks):
                    t.cancel()
                await asyncio.gather(*list(fake._bg_tasks), return_exceptions=True)

            # 取消後應仍保留在持久化待補傳佇列中
            queued = await fake._load_pending_gcs_uploads()
            self.assertEqual(len(queued), 1)
            self.assertEqual(queued[0]["filename"], info["filename"])

            # 模擬重啟後補傳成功並清空佇列
            retry_mock = AsyncMock(return_value=(True, None))
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_sync_backup_to_gcs", new=retry_mock),
            ):
                ok_cnt, fail_cnt = await fake._retry_pending_gcs_uploads()
            self.assertEqual((ok_cnt, fail_cnt), (1, 0))
            retry_mock.assert_awaited_once_with(str(info["path"]), str(info["sha256_path"]))
            self.assertEqual(await fake._load_pending_gcs_uploads(), [])

    async def test_close_marks_shutdown_clean_only_after_cleanup_completes(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            seen_clean_during_stop = None

            async def _check_during_stop():
                nonlocal seen_clean_during_stop
                seen_clean_during_stop = store.get_meta("last_shutdown_clean")

            shim = object.__new__(bot_mod.ACGNStockBot)
            shim.__dict__.update(fake.__dict__)
            shim._detect_shutdown_reason = AsyncMock(return_value="test_stop")
            shim._run_db = fake._run_db
            shim._shutdown_notified = True
            shim.is_closed = lambda: True
            shim.realtime = SimpleNamespace(stop=_check_during_stop)
            shim.refresh_company_catalog_loop = SimpleNamespace(cancel=lambda: None)
            shim.refresh_rank_users_loop = SimpleNamespace(cancel=lambda: None)
            shim._round_scheduler_task = None
            shim._museum_prefetch_task = None
            shim._cancel_ddp_disconnect_grace_task = lambda: None
            shim._ddp_recovery_tasks = set()
            shim._foundation_end_tasks = {}
            shim._market_window_tasks = {}
            shim.scheduled_push_loop = SimpleNamespace(cancel=lambda: None)
            shim.ddp_sync_watchdog_loop = SimpleNamespace(cancel=lambda: None)
            shim.vip_watch_loop = SimpleNamespace(cancel=lambda: None)
            shim.daily_db_backup_loop = SimpleNamespace(cancel=lambda: None)
            shim.storyteller = SimpleNamespace(close=AsyncMock())
            shim.api = SimpleNamespace(close=AsyncMock())

            seen_clean_during_super_close = None

            async def _fake_super_close(_self):
                nonlocal seen_clean_during_super_close
                seen_clean_during_super_close = store.get_meta("last_shutdown_clean")

            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=_fake_super_close, create=True):
                await shim.close()

            self.assertEqual(seen_clean_during_stop, "0")
            self.assertEqual(seen_clean_during_super_close, "0")
            self.assertEqual(store.get_meta("last_shutdown_clean"), "1")

            # 第二次重複呼叫 close() 不得將 last_shutdown_clean 覆寫回 "0"
            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=_fake_super_close, create=True):
                await shim.close()
            self.assertEqual(store.get_meta("last_shutdown_clean"), "1")

    async def test_aexit_awaits_inflight_sigterm_close_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            shim = object.__new__(bot_mod.ACGNStockBot)
            shim.store = store
            shim.is_closed = lambda: True
            shim.close = AsyncMock()
            finished = False

            async def _delayed_close():
                nonlocal finished
                await asyncio.sleep(0.02)
                store.set_meta("last_shutdown_clean", "1")
                finished = True

            shim._close_task = asyncio.create_task(_delayed_close())
            await shim.__aexit__(None, None, None)
            self.assertTrue(finished)
            self.assertEqual(store.get_meta("last_shutdown_clean"), "1")
            shim.close.assert_not_awaited()

    async def test_sigterm_during_aexit_close_shares_single_close_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            shim = object.__new__(bot_mod.ACGNStockBot)
            shim.__dict__.update(fake.__dict__)
            shim._detect_shutdown_reason = AsyncMock(return_value="sigterm_race")
            shim._run_db = fake._run_db
            shim._shutdown_notified = True
            shim._close_task = None
            shim._close_completed = False
            shim.is_closed = lambda: False

            started = asyncio.Event()
            release = asyncio.Event()
            stop_calls = 0

            async def _slow_stop():
                nonlocal stop_calls
                stop_calls += 1
                started.set()
                await release.wait()

            shim.realtime = SimpleNamespace(stop=_slow_stop)
            shim.refresh_company_catalog_loop = SimpleNamespace(cancel=lambda: None)
            shim.refresh_rank_users_loop = SimpleNamespace(cancel=lambda: None)
            shim._round_scheduler_task = None
            shim._museum_prefetch_task = None
            shim._cancel_ddp_disconnect_grace_task = lambda: None
            shim._ddp_recovery_tasks = set()
            shim._foundation_end_tasks = {}
            shim._market_window_tasks = {}
            shim.scheduled_push_loop = SimpleNamespace(cancel=lambda: None)
            shim.ddp_sync_watchdog_loop = SimpleNamespace(cancel=lambda: None)
            shim.vip_watch_loop = SimpleNamespace(cancel=lambda: None)
            shim.daily_db_backup_loop = SimpleNamespace(cancel=lambda: None)
            shim.storyteller = SimpleNamespace(close=AsyncMock())
            shim.api = SimpleNamespace(close=AsyncMock())

            async def _fake_super_close(_self):
                return None

            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=_fake_super_close, create=True):
                aexit_task = asyncio.create_task(shim.__aexit__(None, None, None))
                await started.wait()
                # 模擬 __aexit__ 已開始執行 close() 後 SIGTERM 才到達
                sigterm_task = shim._ensure_close_task()
                self.assertIs(sigterm_task, shim._close_task)
                release.set()
                await asyncio.gather(aexit_task, sigterm_task)

            self.assertEqual(stop_calls, 1)
            self.assertEqual(store.get_meta("last_shutdown_clean"), "1")

    async def test_aexit_closes_client_and_keeps_unclean_when_realtime_stop_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            shim = object.__new__(bot_mod.ACGNStockBot)
            shim.__dict__.update(fake.__dict__)
            shim._detect_shutdown_reason = AsyncMock(return_value="sigterm_err")
            shim._run_db = fake._run_db
            shim._shutdown_notified = True
            shim._close_task = None
            shim._close_completed = False

            closed_state = {"closed": False, "super_close_calls": 0}
            shim.is_closed = lambda: closed_state["closed"]

            async def _failing_stop():
                raise RuntimeError("realtime stop exploded")

            shim.realtime = SimpleNamespace(stop=_failing_stop)
            shim.refresh_company_catalog_loop = SimpleNamespace(cancel=lambda: None)
            shim.refresh_rank_users_loop = SimpleNamespace(cancel=lambda: None)
            shim._round_scheduler_task = None
            shim._museum_prefetch_task = None
            shim._cancel_ddp_disconnect_grace_task = lambda: None
            shim._ddp_recovery_tasks = set()
            shim._foundation_end_tasks = {}
            shim._market_window_tasks = {}
            shim.scheduled_push_loop = SimpleNamespace(cancel=lambda: None)
            shim.ddp_sync_watchdog_loop = SimpleNamespace(cancel=lambda: None)
            shim.vip_watch_loop = SimpleNamespace(cancel=lambda: None)
            shim.daily_db_backup_loop = SimpleNamespace(cancel=lambda: None)
            shim.storyteller = SimpleNamespace(close=AsyncMock())
            shim.api = SimpleNamespace(close=AsyncMock())

            async def _fake_super_close(_self):
                closed_state["super_close_calls"] += 1
                closed_state["closed"] = True

            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=_fake_super_close, create=True):
                # 情境 A：SIGTERM 先啟動 _close_task，realtime.stop() 拋出例外，__aexit__ 等待該 task
                shim._ensure_close_task()
                await shim.__aexit__(None, None, None)

            self.assertEqual(closed_state["super_close_calls"], 1)
            self.assertTrue(closed_state["closed"])
            shim.storyteller.close.assert_awaited_once()
            shim.api.close.assert_awaited_once()
            self.assertFalse(shim._close_completed)
            self.assertEqual(store.get_meta("last_shutdown_clean"), "0")

            # 情境 B：若既有 _close_task 直接異常中止而尚未關閉 Client，__aexit__ 仍須執行後備 super().close()
            closed_state2 = {"closed": False, "super_close_calls": 0}
            shim2 = object.__new__(bot_mod.ACGNStockBot)
            shim2.store = store
            shim2._close_completed = False
            shim2.is_closed = lambda: closed_state2["closed"]

            async def _crashing_task():
                await asyncio.sleep(0.01)
                raise RuntimeError("close task crashed")

            async def _fake_super_close2(_self):
                closed_state2["super_close_calls"] += 1
                closed_state2["closed"] = True

            shim2._close_task = asyncio.create_task(_crashing_task())
            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=_fake_super_close2, create=True):
                await shim2.__aexit__(None, None, None)

            self.assertEqual(closed_state2["super_close_calls"], 1)
            self.assertTrue(closed_state2["closed"])
            self.assertEqual(store.get_meta("last_shutdown_clean"), "0")

    async def test_close_isolates_loop_cancel_and_bg_task_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            shim = object.__new__(bot_mod.ACGNStockBot)
            shim.__dict__.update(fake.__dict__)
            shim._detect_shutdown_reason = AsyncMock(return_value="teardown_err")
            shim._run_db = fake._run_db
            shim._shutdown_notified = True
            shim._close_task = None
            shim._close_completed = False

            closed_state = {"closed": False, "super_close_calls": 0}
            shim.is_closed = lambda: closed_state["closed"]
            shim.realtime = SimpleNamespace(stop=AsyncMock())

            def _boom_cancel():
                raise RuntimeError("loop cancel failed")

            class _BrokenTask:
                def done(self):
                    return False

                def cancel(self):
                    raise RuntimeError("task cancel failed")

            class _BrokenBgSet:
                def __iter__(self):
                    raise RuntimeError("bg_tasks iteration failed")

            shim.refresh_company_catalog_loop = SimpleNamespace(cancel=_boom_cancel)
            shim.refresh_rank_users_loop = SimpleNamespace(cancel=lambda: None)
            shim._round_scheduler_task = _BrokenTask()
            shim._museum_prefetch_task = None
            shim._cancel_ddp_disconnect_grace_task = _boom_cancel
            shim._ddp_recovery_tasks = {_BrokenTask()}
            shim._foundation_end_tasks = {"f1": _BrokenTask()}
            shim._market_window_tasks = {"m1": _BrokenTask()}
            shim.scheduled_push_loop = SimpleNamespace(cancel=lambda: None)
            shim.ddp_sync_watchdog_loop = SimpleNamespace(cancel=lambda: None)
            shim.vip_watch_loop = SimpleNamespace(cancel=lambda: None)
            shim.daily_db_backup_loop = SimpleNamespace(cancel=lambda: None)
            shim._bg_tasks = _BrokenBgSet()
            shim.storyteller = SimpleNamespace(close=AsyncMock())
            shim.api = SimpleNamespace(close=AsyncMock())

            async def _fake_super_close(_self):
                closed_state["super_close_calls"] += 1
                closed_state["closed"] = True

            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=_fake_super_close, create=True):
                await shim.__aexit__(None, None, None)

            # 即使多個迴圈／任務取消與 _bg_tasks 清理拋錯，後續 storyteller/api/Client 仍須全數完成關閉且不標記 clean=1
            shim.realtime.stop.assert_awaited_once()
            shim.storyteller.close.assert_awaited_once()
            shim.api.close.assert_awaited_once()
            self.assertEqual(closed_state["super_close_calls"], 1)
            self.assertTrue(closed_state["closed"])
            self.assertFalse(shim._close_completed)
            self.assertEqual(store.get_meta("last_shutdown_clean"), "0")

    async def test_aexit_cancellation_shields_shared_close_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            shim = object.__new__(bot_mod.ACGNStockBot)
            shim.__dict__.update(fake.__dict__)
            shim._detect_shutdown_reason = AsyncMock(return_value="sigterm_shield")
            shim._run_db = fake._run_db
            shim._shutdown_notified = True
            shim._close_task = None
            shim._close_completed = False

            closed_state = {"closed": False, "super_close_calls": 0}
            shim.is_closed = lambda: closed_state["closed"]

            started = asyncio.Event()
            release = asyncio.Event()

            async def _slow_stop():
                started.set()
                await release.wait()

            shim.realtime = SimpleNamespace(stop=_slow_stop)
            shim.refresh_company_catalog_loop = SimpleNamespace(cancel=lambda: None)
            shim.refresh_rank_users_loop = SimpleNamespace(cancel=lambda: None)
            shim._round_scheduler_task = None
            shim._museum_prefetch_task = None
            shim._cancel_ddp_disconnect_grace_task = lambda: None
            shim._ddp_recovery_tasks = set()
            shim._foundation_end_tasks = {}
            shim._market_window_tasks = {}
            shim.scheduled_push_loop = SimpleNamespace(cancel=lambda: None)
            shim.ddp_sync_watchdog_loop = SimpleNamespace(cancel=lambda: None)
            shim.vip_watch_loop = SimpleNamespace(cancel=lambda: None)
            shim.daily_db_backup_loop = SimpleNamespace(cancel=lambda: None)
            shim.storyteller = SimpleNamespace(close=AsyncMock())
            shim.api = SimpleNamespace(close=AsyncMock())

            async def _fake_super_close(_self):
                closed_state["super_close_calls"] += 1
                closed_state["closed"] = True

            async def _top_level_runner():
                try:
                    await asyncio.Future()
                finally:
                    await shim.__aexit__(None, None, None)

            with patch.object(bot_mod.ACGNStockBot.__mro__[1], "close", new=_fake_super_close, create=True):
                shared_task = shim._ensure_close_task()
                runner_task = asyncio.create_task(_top_level_runner())
                await started.wait()
                # 模擬頂層 coroutine 進入 __aexit__() 後再遭外部連續取消
                runner_task.cancel()
                await asyncio.sleep(0.01)
                runner_task.cancel()
                await asyncio.sleep(0.01)
                # 共用關機任務尚未完成前，__aexit__() 不得提前退出，避免事件迴圈收尾取消 _close_task
                self.assertFalse(runner_task.done())
                self.assertFalse(shared_task.cancelled())

                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await runner_task

                # 模擬 asyncio.run() 在頂層 coroutine 結束後立即取消事件迴圈剩餘任務
                if not shared_task.done():
                    shared_task.cancel()
                self.assertTrue(shared_task.done())
                self.assertFalse(shared_task.cancelled())

            shim.storyteller.close.assert_awaited_once()
            shim.api.close.assert_awaited_once()
            self.assertEqual(closed_state["super_close_calls"], 1)
            self.assertTrue(closed_state["closed"])
            self.assertTrue(shim._close_completed)
            self.assertEqual(store.get_meta("last_shutdown_clean"), "1")

    async def test_restart_reason_marker_handles_invalid_ts_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker_p = Path(tmp) / ".restart_reason.json"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(marker_p))

            for bad_ts in ("not-a-number", True, -10, ["bad"]):
                marker_p.write_text(json.dumps({"reason": "auto_deploy", "ts": bad_ts}), encoding="utf-8")
                self.assertIsNone(fake._read_restart_reason_marker(consume=True))
                self.assertFalse(marker_p.exists())

    async def test_ddp_client_and_watcher_drain_bg_tasks(self):
        import ddp_client

        client = ddp_client.ACGNStockClient()
        done_client = False

        async def _c_bg():
            nonlocal done_client
            await asyncio.sleep(0.02)
            done_client = True

        tc = asyncio.create_task(_c_bg())
        client._bg_tasks.add(tc)
        tc.add_done_callback(client._bg_tasks.discard)
        await client.close()
        self.assertTrue(done_client)

        watcher = ddp_client.DDPRealtimeWatcher()
        done_watcher = False

        async def _w_bg():
            nonlocal done_watcher
            await asyncio.sleep(0.02)
            done_watcher = True

        tw = asyncio.create_task(_w_bg())
        watcher._bg_tasks.add(tw)
        tw.add_done_callback(watcher._bg_tasks.discard)
        await watcher.stop()
        self.assertTrue(done_watcher)

    async def test_pending_gcs_queue_no_truncation_protects_local_and_alerts_on_missing_or_retry_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            # 1. 佇列超過 20 項不得靜默截斷
            many_items = [
                {
                    "filename": f"daily_{i:02d}.db.gz",
                    "gz_path": str(bdir / f"daily_{i:02d}.db.gz"),
                    "sha256_path": str(bdir / f"daily_{i:02d}.db.gz.sha256"),
                    "prefix": "daily",
                    "queued_at": int(time.time()),
                }
                for i in range(25)
            ]
            await fake._save_pending_gcs_uploads(many_items)
            self.assertEqual(len(await fake._load_pending_gcs_uploads()), 25)
            await fake._save_pending_gcs_uploads([])

            # 2. 建立一份 15 天前舊備份並加入待補傳佇列 + 一份近期有效 daily 備份
            old_b = store.create_hot_backup(prefix="daily", retention_days=7)
            fresh_b = store.create_hot_backup(prefix="daily", retention_days=7)
            old_ts = time.time() - 15 * 86400.0
            os.utime(old_b["path"], (old_ts, old_ts))
            await fake._enqueue_pending_gcs_upload(
                filename=old_b["filename"],
                gz_path=old_b["path"],
                sha256_path=old_b["sha256_path"],
                prefix="daily",
            )

            # GCS 持續失敗時執行 daily_db_backup_loop（走 verified_recent_daily 分支）：
            # 不可刪掉待補傳的舊備份，且重試失敗必須更新 db_backup_fail_streak
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_sync_backup_to_gcs", new=AsyncMock(return_value=(False, "gcs down"))),
                patch.object(fake, "_prune_gcs_backups", new=AsyncMock(return_value=(0, None))),
            ):
                await getattr(
                    bot_mod.ACGNStockBot.daily_db_backup_loop,
                    "coro",
                    getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop),
                )(fake)
            self.assertTrue(Path(old_b["path"]).exists())
            self.assertTrue(Path(fresh_b["path"]).exists())
            self.assertEqual(store.get_meta("db_backup_fail_streak"), "1")

            # 3. 本機待補傳檔遺失時，必須記錄失敗歷史、更新健康狀態並通知擁有者
            Path(old_b["path"]).unlink()
            with patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"):
                ok_c, fail_c = await fake._retry_pending_gcs_uploads()
            self.assertEqual((ok_c, fail_c), (0, 1))
            missing_log = json.loads(store.get_meta("missing_gcs_backup_uploads") or "[]")
            self.assertTrue(any(m.get("filename") == old_b["filename"] for m in missing_log))
            self.assertEqual(store.get_meta("db_backup_fail_streak"), "2")
            self.assertGreaterEqual(len(fake.sent_owner_dms), 1)

    async def test_gcs_queue_handles_db_write_failure_corrupt_json_missing_fields_and_concurrency(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            # 1. DB 寫入失敗必須回傳 False、更新健康失敗計數並私訊通知擁有者
            with patch.object(store, "enqueue_pending_gcs_upload", side_effect=sqlite3.OperationalError("disk full")):
                ok_enq = await fake._enqueue_pending_gcs_upload(
                    filename="pre_round_fail.db.gz",
                    gz_path=str(bdir / "pre_round_fail.db.gz"),
                    sha256_path=str(bdir / "pre_round_fail.db.gz.sha256"),
                    prefix="pre_round",
                )
            self.assertFalse(ok_enq)
            self.assertEqual(store.get_meta("db_backup_fail_streak"), "1")
            self.assertGreaterEqual(len(fake.sent_owner_dms), 1)

            # 2. 損壞 JSON 必須隔離至 pending_gcs_backup_uploads_corrupt 並告警，不可靜默丟棄
            fake.sent_owner_dms.clear()
            store.set_meta_many({"pending_gcs_backup_uploads": "{broken-json"})
            loaded_corrupt = await fake._load_pending_gcs_uploads()
            self.assertEqual(loaded_corrupt, [])
            quarantined = json.loads(store.get_meta("pending_gcs_backup_uploads_corrupt") or "[]")
            self.assertTrue(any("corrupt_json" in str(q.get("reason", "")) for q in quarantined))
            self.assertGreaterEqual(len(fake.sent_owner_dms), 1)

            # 3. 缺少必要欄位的項目必須隔離並告警，有效項目仍須保留
            fake.sent_owner_dms.clear()
            store.set_meta_many({
                "pending_gcs_backup_uploads": json.dumps([
                    {"filename": "missing_paths.db.gz"},
                    {"filename": "good.db.gz", "gz_path": "/tmp/good.db.gz", "sha256_path": "/tmp/good.db.gz.sha256"},
                ])
            })
            loaded_mixed = await fake._load_pending_gcs_uploads()
            self.assertEqual([it["filename"] for it in loaded_mixed], ["good.db.gz"])
            quarantined2 = json.loads(store.get_meta("pending_gcs_backup_uploads_corrupt") or "[]")
            self.assertTrue(any(q.get("reason") == "invalid_queue_entry" for q in quarantined2))
            self.assertGreaterEqual(len(fake.sent_owner_dms), 1)
            await fake._remove_pending_gcs_upload("good.db.gz")

            # 4. 並發情境：補傳備份 A 進行中時，另一任務同時 enqueue 備份 B；A 完成移除後 B 絕不可被覆蓋遺失
            b_a = store.create_hot_backup(prefix="pre_round", retention_days=7)
            b_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertTrue(await fake._enqueue_pending_gcs_upload(
                filename=b_a["filename"],
                gz_path=b_a["path"],
                sha256_path=b_a["sha256_path"],
                prefix="pre_round",
            ))

            async def _sync_with_concurrent_enqueue(gz_p, sha_p):
                await fake._enqueue_pending_gcs_upload(
                    filename=b_b["filename"],
                    gz_path=b_b["path"],
                    sha256_path=b_b["sha256_path"],
                    prefix="pre_round",
                )
                return (True, None)

            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_sync_backup_to_gcs", side_effect=_sync_with_concurrent_enqueue),
            ):
                ok_c, fail_c = await fake._retry_pending_gcs_uploads()
            self.assertEqual((ok_c, fail_c), (1, 0))
            remaining_after = await fake._load_pending_gcs_uploads()
            self.assertEqual([it["filename"] for it in remaining_after], [b_b["filename"]])


    async def test_bg_gcs_sync_falls_back_to_sync_and_file_protection_when_db_queue_write_fails(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            # A. DB 佇列寫入失敗但同步上傳成功：不應啟動背景任務，改同步完成上傳
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(store, "enqueue_pending_gcs_upload", side_effect=sqlite3.OperationalError("disk full")),
                patch.object(fake, "_sync_backup_to_gcs", new=AsyncMock(return_value=(True, None))),
                patch.object(fake, "_prune_gcs_backups", new=AsyncMock(return_value=(0, None))),
            ):
                info_a = await fake.run_db_backup(prefix="pre_round", sync_gcs_in_background=True)
            self.assertEqual(len(fake._bg_tasks), 0)
            self.assertFalse(info_a["gcs_sync_pending"])
            self.assertFalse(info_a["gcs_queue_persisted"])
            self.assertTrue(info_a["gcs_synced"])

            # B. DB 佇列寫入失敗且同步上傳也失敗：不應啟動背景任務，改寫入本機備援檔保護並於重啟補傳
            fake.sent_owner_dms.clear()
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(store, "enqueue_pending_gcs_upload", side_effect=sqlite3.OperationalError("disk full")),
                patch.object(fake, "_sync_backup_to_gcs", new=AsyncMock(return_value=(False, "gcs timeout"))),
                patch.object(fake, "_prune_gcs_backups", new=AsyncMock(return_value=(0, None))),
            ):
                info_b = await fake.run_db_backup(prefix="pre_round", sync_gcs_in_background=True)
            self.assertEqual(len(fake._bg_tasks), 0)
            self.assertFalse(info_b["gcs_sync_pending"])
            self.assertFalse(info_b["gcs_queue_persisted"])
            self.assertFalse(info_b["gcs_synced"])
            self.assertTrue(info_b["gcs_fallback_persisted"])
            # 本機保護清單應包含該 pre_round 備份，且重啟補傳成功後應清除備援檔
            protected = await fake._get_pending_gcs_upload_filenames()
            self.assertIn(info_b["filename"], protected)
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_sync_backup_to_gcs", new=AsyncMock(return_value=(True, None))),
            ):
                ok_r, fail_r = await fake._retry_pending_gcs_uploads()
            self.assertEqual((ok_r, fail_r), (1, 0))
            self.assertEqual(store.load_pending_gcs_fallback(), ([], []))

            # C. DB 與本機備援檔皆寫入失敗且上傳失敗：不可宣稱已排入待補傳佇列，必須發出緊急告警
            fake.sent_owner_dms.clear()
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(store, "enqueue_pending_gcs_upload", side_effect=sqlite3.OperationalError("disk full")),
                patch.object(store, "enqueue_pending_gcs_fallback", return_value=(False, [])),
                patch.object(fake, "_sync_backup_to_gcs", new=AsyncMock(return_value=(False, "gcs 503"))),
                patch.object(fake, "_prune_gcs_backups", new=AsyncMock(return_value=(0, None))),
                self.assertLogs(bot_mod.log, level="WARNING") as log_cm,
            ):
                info_c = await fake.run_db_backup(prefix="pre_round", sync_gcs_in_background=True)
            self.assertEqual(len(fake._bg_tasks), 0)
            self.assertFalse(info_c["gcs_queue_persisted"])
            self.assertFalse(info_c["gcs_fallback_persisted"])
            joined_logs = "\n".join(log_cm.output)
            self.assertNotIn("已保留於待補傳佇列", joined_logs)
            self.assertNotIn("已寫入待補傳佇列", joined_logs)
            self.assertIn("不會自動補傳", joined_logs)
            self.assertTrue(any("均無法持久化" in str(e.title or "") for e in fake.sent_owner_dms))


    async def test_filesystem_fallback_queue_quarantines_corrupt_data_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            bdir.mkdir(parents=True, exist_ok=True)
            fb_path = bdir / store._PENDING_GCS_FALLBACK_FILENAME
            q_path = bdir / store._PENDING_GCS_FALLBACK_CORRUPT_FILENAME

            # 1. 無效 JSON：讀取時必須原子隔離至 quarantine 檔、通知擁有者並標記健康異常
            fb_path.write_text("{corrupt-fallback-json", encoding="utf-8")
            loaded_1 = await fake._load_pending_gcs_uploads()
            self.assertEqual(loaded_1, [])
            self.assertTrue(q_path.is_file())
            q_data = json.loads(q_path.read_text(encoding="utf-8"))
            self.assertTrue(any("corrupt_json" in str(e.get("reason", "")) for e in q_data))
            self.assertGreaterEqual(len(fake.sent_owner_dms), 1)

            # 2. 部分損壞項目 + 有效項目：損壞項隔離，有效項保留且重啟可補傳
            fake.sent_owner_dms.clear()
            bk = store.create_hot_backup(prefix="pre_round", retention_days=7)
            fb_path.write_text(
                json.dumps([
                    {"filename": "broken_only_name.db.gz"},
                    {"filename": bk["filename"], "gz_path": bk["path"], "sha256_path": bk["sha256_path"], "prefix": "pre_round"},
                ]),
                encoding="utf-8",
            )
            loaded_2 = await fake._load_pending_gcs_uploads()
            self.assertEqual([it["filename"] for it in loaded_2], [bk["filename"]])
            self.assertGreaterEqual(len(fake.sent_owner_dms), 1)
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://demo-bucket"),
                patch.object(fake, "_sync_backup_to_gcs", new=AsyncMock(return_value=(True, None))),
            ):
                ok_r, fail_r = await fake._retry_pending_gcs_uploads()
            self.assertEqual((ok_r, fail_r), (1, 0))
            self.assertEqual(store.load_pending_gcs_fallback(), ([], []))

            # 3. 追加寫入時若舊檔損壞且隔離成功：隔離舊損壞內容並寫入新項目
            fb_path.write_text("{corrupt-before-append", encoding="utf-8")
            ok_enq, corrupt_enq = store.enqueue_pending_gcs_fallback(
                filename=bk["filename"],
                gz_path=bk["path"],
                sha256_path=bk["sha256_path"],
                prefix="pre_round",
            )
            self.assertTrue(ok_enq)
            self.assertEqual(len(corrupt_enq), 1)
            q_data2 = json.loads(q_path.read_text(encoding="utf-8"))
            self.assertTrue(any("{corrupt-before-append" in str(e.get("raw", "")) for e in q_data2))

            # 4. 隔離失敗時必須 fail-closed：拒絕覆寫原損壞檔，避免原始紀錄遺失
            raw_sentinel = "{do-not-overwrite-me"
            fb_path.write_text(raw_sentinel, encoding="utf-8")
            with patch.object(store, "_quarantine_pending_gcs_fallback_corrupt", return_value=False):
                ok_fc, corrupt_fc = store.enqueue_pending_gcs_fallback(
                    filename="new_item.db.gz",
                    gz_path=bk["path"],
                    sha256_path=bk["sha256_path"],
                    prefix="pre_round",
                )
            self.assertFalse(ok_fc)
            self.assertEqual(len(corrupt_fc), 1)
            self.assertEqual(fb_path.read_text(encoding="utf-8"), raw_sentinel)


    async def test_post_round_baseline_backup_failure_retries_alerts_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            # 1. 建立舊賽季資料與 pre_round 健康基準，再執行換季清理
            for i in range(10):
                store.bind_account(8000 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 8000 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                )
            pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b["prune_skipped_reason"])
            stats = store.cleanup_for_new_round("r1", "r2", "新賽季")
            self.assertTrue(stats["round_reset_marker_written"])
            self.assertIsNotNone(store._read_backup_round_reset(bdir))

            # 2. 模擬換季後立即基準快照連續失敗 3 次：必須重試 3 次、清除換季標記（fail-closed）、記錄健康失敗並私訊擁有者
            mock_bk = AsyncMock(side_effect=RuntimeError("disk busy"))
            with patch.object(fake, "run_db_backup", new=mock_bk):
                ok_post = await fake._establish_post_round_baseline_backup(
                    old_round_id="r1",
                    new_round_id="r2",
                    max_attempts=3,
                    retry_delay_sec=0.0,
                )
            self.assertFalse(ok_post)
            self.assertEqual(mock_bk.await_count, 3)
            self.assertIsNone(store._read_backup_round_reset(bdir))
            self.assertEqual(store.get_meta("db_backup_fail_streak"), "1")
            self.assertTrue(any("fail-closed" in str(e.title or "") for e in fake.sent_owner_dms))

            # 3. 新賽季訂閱建立後又遭刪除，在沒有新賽季基準快照的情況下，後續日備份必須 fail-closed 觸發保護鎖而非靜默當作健康基準
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 9000 + i, f"nc_{i}", f"NC {i}", 100, 100) for i in range(20)],
                )
                conn.execute("DELETE FROM price_alerts")
            post_loss_bk = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(post_loss_bk["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())

            # 4. 驗證有限重試恢復：新一次正常換季清理後，第 1 次快照失敗、第 2 次成功時應回傳 True 且建立新基準
            store.clear_backup_prune_hold(bdir)
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 9500 + i, f"rc_{i}", f"RC {i}", 100, 100) for i in range(50)],
                )
            pre_b2 = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b2["prune_skipped_reason"])
            store.cleanup_for_new_round("r2", "r3", "第三賽季")
            call_n = {"count": 0}
            orig_run = fake.run_db_backup

            async def _flaky_backup(**kwargs):
                call_n["count"] += 1
                if call_n["count"] == 1:
                    raise RuntimeError("transient lock")
                return await orig_run(**kwargs)

            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", ""),
                patch.object(fake, "run_db_backup", side_effect=_flaky_backup),
            ):
                ok_retry = await fake._establish_post_round_baseline_backup(
                    old_round_id="r1",
                    new_round_id="r2",
                    max_attempts=3,
                    retry_delay_sec=0.0,
                )
            self.assertTrue(ok_retry)
            self.assertEqual(call_n["count"], 2)
            self.assertIsNone(store._read_backup_round_reset(bdir))

    async def test_stale_ddp_partial_failure_callback_suppressed_after_synced(self):
        from ddp_client import DDPRealtimeWatcher

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            fake._sys_notify_cfg = {"channel_id": 123456}
            fake._last_ddp_partial_failure_notice_ts = 0.0
            fake.realtime = SimpleNamespace(
                failed_subs={"companies:c1": "timeout"},
                ready_sub_count=12,
                desired_sub_count=13,
                _state_event_seq=1,
            )

            # A. 模擬 partial_failure 在讀取系統通知設定 await 期間，synced 已到達：舊回呼恢復後不得送出過期警報或污染冷卻時間
            started = asyncio.Event()
            release = asyncio.Event()

            async def _slow_run_db(fn, *args, **kwargs):
                if fn == fake.get_system_notify_config:
                    started.set()
                    await release.wait()
                return fn(*args, **kwargs)

            fake._run_db = _slow_run_db
            pf_task = asyncio.create_task(
                fake._on_realtime_connection_state("partial_failure", "nosub", 0.0)
            )
            await started.wait()
            await fake._on_realtime_connection_state("synced", None, 1.2)
            release.set()
            await pf_task
            self.assertEqual(len(fake.sent_channel_embeds), 0)
            self.assertEqual(fake._last_ddp_partial_failure_notice_ts, 0.0)

            # B. 模擬 DDPRealtimeWatcher 連續排入 partial_failure 與 synced：在事件迴圈執行前已過期的 partial_failure 應直接被跳過
            seen_states: list[str] = []

            async def _on_state(st, reason, metric):
                seen_states.append(st)

            watcher = DDPRealtimeWatcher(on_connection_state=_on_state)
            watcher._emit_connection_state("partial_failure", "nosub", 0.0)
            watcher._emit_connection_state("synced", None, 0.5)
            await asyncio.gather(*list(watcher._bg_tasks))
            self.assertEqual(seen_states, ["synced"])


    async def test_post_round_new_season_loss_before_snapshot_caught_and_not_reported_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            # 1. 舊賽季資料 + pre_round 基準 + 換季清理
            for i in range(10):
                store.bind_account(8100 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 8100 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                )
            self.assertIsNone(store.create_hot_backup(prefix="pre_round", retention_days=7)["prune_skipped_reason"])
            store.cleanup_for_new_round("r1", "r2", "新賽季")

            # 2. 在換季後快照建立前，新賽季已寫入 20 筆訂閱隨即意外歸零
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 9100 + i, f"nc_{i}", f"NC {i}", 100, 100) for i in range(20)],
                )
                conn.execute("DELETE FROM price_alerts")

            # 3. 換季後立即快照雖建立備份檔，但必須偵測到基準快照前流失、回傳 False、不得宣稱已建立新賽季健康基準
            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", ""),
                self.assertLogs(bot_mod.log, level="INFO") as log_cm,
            ):
                ok_post = await fake._establish_post_round_baseline_backup(
                    old_round_id="r1",
                    new_round_id="r2",
                    max_attempts=3,
                    retry_delay_sec=0.0,
                )
            self.assertFalse(ok_post)
            self.assertIsNotNone(store.is_backup_prune_held())
            self.assertIn("基準快照前流失", str(store.is_backup_prune_held().get("reason", "")))
            joined = "\n".join(log_cm.output)
            self.assertNotIn("已建立新賽季基準快照", joined)
            self.assertIn("未更新新賽季健康基準", joined)

    async def test_round_reset_marker_clear_failure_degrades_honestly_and_enforces_db_invalidation(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))

            for i in range(10):
                store.bind_account(8200 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 8200 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                )
            store.create_hot_backup(prefix="pre_round", retention_days=7)
            store.cleanup_for_new_round("r1", "r2", "新賽季")

            # A. 無法刪除 .backup_round_reset.json，但 SQLite 失效鍵成功寫入：不可宣稱已刪除標記，且後續備份仍須採 fail-closed
            with (
                patch.object(fake, "run_db_backup", new=AsyncMock(side_effect=RuntimeError("disk ro"))),
                patch.object(store, "_clear_backup_round_reset", return_value=False),
            ):
                ok_a = await fake._establish_post_round_baseline_backup(
                    old_round_id="r1",
                    new_round_id="r2",
                    max_attempts=1,
                    retry_delay_sec=0.0,
                )
            self.assertFalse(ok_a)
            self.assertTrue(any("標記檔無法刪除" in str(e.title or "") for e in fake.sent_owner_dms))
            self.assertFalse(any("已清除 `.backup_round_reset.json`" in str(e.description or "") for e in fake.sent_owner_dms))
            # 即使殘留 .backup_round_reset.json 在磁碟上，後續備份也因 SQLite 失效鍵而拒絕套用換季豁免
            self.assertIsNotNone(store._read_backup_round_reset(bdir))
            bk_after_degraded = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(bk_after_degraded["prune_skipped_reason"])

            # B. 標記檔無法刪除且 SQLite 失效鍵亦寫入失敗：必須誠實通報 fail-closed 未能成功建立
            fake.sent_owner_dms.clear()
            with (
                patch.object(fake, "run_db_backup", new=AsyncMock(side_effect=RuntimeError("disk ro"))),
                patch.object(store, "_clear_backup_round_reset", return_value=False),
                patch.object(store, "set_meta", side_effect=sqlite3.OperationalError("readonly db")),
            ):
                ok_b = await fake._establish_post_round_baseline_backup(
                    old_round_id="r1",
                    new_round_id="r2",
                    max_attempts=1,
                    retry_delay_sec=0.0,
                )
            self.assertFalse(ok_b)
            self.assertTrue(any("fail-closed 未能成功建立" in str(e.title or "") for e in fake.sent_owner_dms))

    async def test_ddp_sync_progress_does_not_suppress_valid_partial_failure_alert(self):
        from ddp_client import DDPRealtimeWatcher

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / ".restart_reason.json"))
            fake._sys_notify_cfg = {"channel_id": 123456}
            fake._last_ddp_partial_failure_notice_ts = 0.0
            watcher = DDPRealtimeWatcher()
            watcher._failed_subs = {"companies:c1": "permanent nosub"}
            fake.realtime = watcher

            # A. partial_failure 在讀取通知設定 await 期間收到 sync_progress：不得抑制仍有效的部分失敗告警
            started = asyncio.Event()
            release = asyncio.Event()

            async def _slow_run_db(fn, *args, **kwargs):
                if fn == fake.get_system_notify_config:
                    started.set()
                    await release.wait()
                return fn(*args, **kwargs)

            fake._run_db = _slow_run_db
            pf_task = asyncio.create_task(
                fake._on_realtime_connection_state("partial_failure", "nosub", 0.0)
            )
            await started.wait()
            watcher._emit_connection_state("sync_progress", None, 0.0)
            await fake._on_realtime_connection_state("sync_progress", None, 0.0)
            release.set()
            await pf_task
            self.assertEqual(len(fake.sent_channel_embeds), 1)
            self.assertGreater(fake._last_ddp_partial_failure_notice_ts, 0.0)

            # B. DDPRealtimeWatcher 連續送出 partial_failure 與 sync_progress 時，partial_failure 回呼不得被略過
            seen_states: list[str] = []

            async def _on_state(st, reason, metric):
                seen_states.append(st)

            watcher2 = DDPRealtimeWatcher(on_connection_state=_on_state)
            watcher2._emit_connection_state("partial_failure", "nosub", 0.0)
            watcher2._emit_connection_state("sync_progress", None, 0.0)
            await asyncio.gather(*list(watcher2._bg_tasks))
            self.assertIn("partial_failure", seen_states)
            self.assertIn("sync_progress", seen_states)

    def test_round_reset_invalidation_survives_next_round_marker_write_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)

            # 1. 建立舊賽季健康基準並完成第一次換季清理，但模擬標記檔無法刪除 -> 寫入 SQLite 失效鍵
            for i in range(10):
                store.bind_account(7100 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 7100 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                )
            pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b["prune_skipped_reason"])
            stats1 = store.cleanup_for_new_round("r1", "r2", "賽季二")
            self.assertTrue(stats1["round_reset_marker_written"])
            old_marker = store._read_backup_round_reset(bdir)
            self.assertIsNotNone(old_marker)

            with patch.object(SubscriptionStore, "_clear_backup_round_reset", return_value=False):
                file_cleared, db_invalidated = store.invalidate_backup_round_reset(bdir)
            self.assertFalse(file_cleared)
            self.assertTrue(db_invalidated)
            self.assertIsNotNone(store.get_meta(SubscriptionStore._META_ROUND_RESET_INVALIDATED_TOKEN))

            # 2. 下一次換季時新標記檔寫入失敗（舊檔案仍留磁碟）：SQLite 失效鍵絕不可被提前清除，殘留舊標記不得復活
            with patch.object(SubscriptionStore, "_write_backup_round_reset", return_value=False):
                stats2 = store.cleanup_for_new_round("r2", "r3", "賽季三")
            self.assertFalse(stats2["round_reset_marker_written"])
            self.assertEqual(
                store.get_meta(SubscriptionStore._META_ROUND_RESET_INVALIDATED_TOKEN),
                str(old_marker.get("reset_token") or ""),
            )
            self.assertIsNone(store.get_meta(SubscriptionStore._META_ROUND_RESET_ACTIVE_TOKEN))
            self.assertIsNotNone(store._read_backup_round_reset(bdir))

            # 後續備份讀到磁碟上的殘留舊標記時，必須維持 fail-closed 觸發保護鎖而非套用舊豁免
            bk_after = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(bk_after["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())

    def test_clear_backup_round_reset_does_not_treat_exists_false_oserror_as_cleared(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)

            for i in range(10):
                store.bind_account(7200 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 7200 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                )
            pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b["prune_skipped_reason"])
            store.cleanup_for_new_round("r1", "r2", "賽季二")
            marker_path = bdir / SubscriptionStore._ROUND_RESET_MARKER_FILENAME
            self.assertTrue(marker_path.exists())

            # 模擬檔案系統權限錯誤導致 Path.exists() 回傳 False 且 unlink() 丟出 PermissionError
            orig_exists = Path.exists
            orig_unlink = Path.unlink

            def _fake_exists(self_path):
                if self_path.name == SubscriptionStore._ROUND_RESET_MARKER_FILENAME:
                    return False
                return orig_exists(self_path)

            def _fake_unlink(self_path, *args, **kwargs):
                if self_path.name == SubscriptionStore._ROUND_RESET_MARKER_FILENAME:
                    raise PermissionError("EACCES")
                return orig_unlink(self_path, *args, **kwargs)

            with (
                patch.object(Path, "exists", _fake_exists),
                patch.object(Path, "unlink", _fake_unlink),
            ):
                self.assertFalse(SubscriptionStore._clear_backup_round_reset(bdir))
                file_cleared, db_invalidated = store.invalidate_backup_round_reset(bdir)
            self.assertFalse(file_cleared)
            self.assertTrue(db_invalidated)
            self.assertTrue(marker_path.exists())
            self.assertIsNotNone(store.get_meta(SubscriptionStore._META_ROUND_RESET_INVALIDATED_TOKEN))

            # 權限恢復後殘留標記檔再次可讀，仍必須因 SQLite 失效鍵而維持 fail-closed
            bk = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(bk["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())

    def test_post_round_low_count_and_partial_loss_detected_while_legit_delete_allowed(self):
        # 驗證 1->0、4->0、5->3 部分流失、10->5 恰好 50% 流失全數被偵測，同時合法退訂不誤報
        loss_cases = [
            (1, 1),   # 1 筆全數流失 -> 0
            (4, 4),   # 4 筆全數流失 -> 0
            (5, 2),   # 5 筆部分流失 -> 3
            (10, 5),  # 10 筆流失恰好 50% -> 5
        ]
        for inserted_n, dropped_n in loss_cases:
            with self.subTest(inserted=inserted_n, dropped=dropped_n):
                with tempfile.TemporaryDirectory() as tmp:
                    bdir = Path(tmp) / "backups"
                    store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
                    for i in range(10):
                        store.bind_account(7300 + i, f"u_{i}", f"U {i}")
                    with store._connect() as conn:
                        conn.executemany(
                            "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                            [(100, 7300 + i, f"old_{i}", f"Old {i}", 100, 100) for i in range(50)],
                        )
                    pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
                    self.assertIsNone(pre_b["prune_skipped_reason"])
                    store.cleanup_for_new_round("r1", "r2", "新賽季")

                    for i in range(inserted_n):
                        store.upsert_price_alert(100, 7400 + i, f"new_{i}", f"New {i}", 100, 100)
                    # 模擬非業務路徑之異常資料流失
                    with store._connect() as conn:
                        conn.execute(
                            "DELETE FROM price_alerts WHERE rowid IN (SELECT rowid FROM price_alerts LIMIT ?)",
                            (dropped_n,),
                        )
                    post_bk = store.create_hot_backup(prefix="daily", retention_days=7)
                    self.assertIsNotNone(post_bk["prune_skipped_reason"])
                    self.assertIn("基準快照前流失", str(post_bk["prune_skipped_reason"]))
                    self.assertIsNotNone(store.is_backup_prune_held())

        # 驗證合法退訂（5 筆寫入後經 remove_price_alert 退訂 2 筆，剩餘 3 筆）不應誤報異常
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            for i in range(10):
                store.bind_account(7500 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 7500 + i, f"old_{i}", f"Old {i}", 100, 100) for i in range(50)],
                )
            pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b["prune_skipped_reason"])
            store.cleanup_for_new_round("r1", "r2", "新賽季")

            for i in range(5):
                store.upsert_price_alert(100, 7600 + i, f"legit_{i}", f"Legit {i}", 100, 100)
            self.assertTrue(store.remove_price_alert(100, 7600, "legit_0"))
            self.assertTrue(store.remove_price_alert(100, 7601, "legit_1"))

            post_ok = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(post_ok["prune_skipped_reason"])
            self.assertIsNone(store.is_backup_prune_held())

    def test_legacy_round_reset_marker_without_active_token_rejected_fail_closed(self):
        # 驗證升級前殘留於磁碟的舊版換季標記（SQLite 無 active_reset_token 與 invalidated_reset_token）一律採 fail-closed 拒絕
        for legacy_payload in (
            {"old_round_id": "r0", "new_round_id": "r1", "reset_token": "legacy_tok_123", "deleted_counts": {"price_alerts": 50}},
            {"old_round_id": "r0", "new_round_id": "r1", "deleted_counts": {"price_alerts": 50}},
        ):
            with self.subTest(has_token="reset_token" in legacy_payload):
                with tempfile.TemporaryDirectory() as tmp:
                    bdir = Path(tmp) / "backups"
                    store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
                    for i in range(10):
                        store.bind_account(7700 + i, f"u_{i}", f"U {i}")
                    with store._connect() as conn:
                        conn.executemany(
                            "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                            [(100, 7700 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                        )
                    pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
                    self.assertIsNone(pre_b["prune_skipped_reason"])

                    # 模擬舊版遺留標記且 SQLite 沒有 active_reset_token / invalidated_reset_token
                    with store._connect() as conn:
                        conn.execute("DELETE FROM price_alerts")
                    marker_path = bdir / SubscriptionStore._ROUND_RESET_MARKER_FILENAME
                    marker_path.write_text(json.dumps(legacy_payload), encoding="utf-8")
                    self.assertIsNone(store.get_meta(SubscriptionStore._META_ROUND_RESET_ACTIVE_TOKEN))
                    self.assertIsNone(store.get_meta(SubscriptionStore._META_ROUND_RESET_INVALIDATED_TOKEN))

                    bk = store.create_hot_backup(prefix="daily", retention_days=7)
                    self.assertIsNotNone(bk["prune_skipped_reason"])
                    self.assertIsNotNone(store.is_backup_prune_held())

    def test_round_reset_crash_between_db_commit_and_marker_write_is_fail_closed(self):
        # 驗證 cleanup_for_new_round 先於 SQLite 交易提交新 active_reset_token，再寫入標記檔：
        # 若程序在寫入新標記檔前中止（磁碟仍殘留舊標記或無標記），後續備份必須維持 fail-closed。
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            for i in range(10):
                store.bind_account(7800 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 7800 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                )
            pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b["prune_skipped_reason"])

            # 預先放一份舊賽季殘留標記於磁碟
            store._write_backup_round_reset(
                bdir,
                old_round_id="r0",
                new_round_id="r1",
                reset_token="stale_old_tok",
                deleted_counts={"price_alerts": 50},
            )

            # 模擬 DB 交易已提交新 active_reset_token，但在寫入新標記檔瞬間程序崩潰中斷
            def _simulate_crash(*args, **kwargs):
                raise RuntimeError("simulated crash before marker replace")

            with patch.object(SubscriptionStore, "_write_backup_round_reset", side_effect=_simulate_crash):
                with self.assertRaises(RuntimeError):
                    store.cleanup_for_new_round("r1", "r2", "賽季二")

            # SQLite 內已提交的是新世代 token，與磁碟殘留的 stale_old_tok 不符 -> 後續備份必為 fail-closed
            active_tok = store.get_meta(SubscriptionStore._META_ROUND_RESET_ACTIVE_TOKEN)
            self.assertTrue(bool(active_tok))
            self.assertNotEqual(active_tok, "stale_old_tok")
            bk = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(bk["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())

    async def test_bind_account_sync_roster_is_atomic_and_view_preserves_pending_on_roster_failure(self):
        import sqlite3
        from acgnbot import bind_view as bind_view_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            discord_uid = 998877

            # 1. 模擬名冊寫入失敗時，bind_account(sync_roster=True) 必須整筆交易回滾，且 BindVerifyView 保留 pending 並回報可重試錯誤
            locks: dict[int, asyncio.Lock] = {}
            fake_bot = SimpleNamespace(
                _pending_binds={
                    discord_uid: {
                        "acgn_user_id": "acgn_u_atom",
                        "acgn_name": "原子測試玩家",
                        "code": "ACGN-ATOM99",
                        "expires_at": time.time() + 600.0,
                    }
                },
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                api=SimpleNamespace(
                    get_account_info=AsyncMock(return_value={"name": "原子測試玩家", "about": {"description": "hello ACGN-ATOM99"}})
                ),
                store=store,
                _run_db=lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw),
            )
            orig_bot = bind_view_mod.bot
            try:
                bind_view_mod.install(bot=fake_bot)
                view = bind_view_mod.BindVerifyView(
                    discord_user_id=discord_uid,
                    acgn_user_id="acgn_u_atom",
                    acgn_name="原子測試玩家",
                    code="ACGN-ATOM99",
                    expires_at=time.time() + 600.0,
                )
                inter = SimpleNamespace(
                    user=SimpleNamespace(id=discord_uid),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                cb = getattr(view.verify_btn, "callback", None)
                with patch.object(SubscriptionStore, "_upsert_user_conn", side_effect=sqlite3.OperationalError("roster disk full")):
                    await (cb(inter) if callable(cb) else view.verify_btn(inter, None))

                # 綁定與名冊皆須回滾，pending 保留，UI 回報暫時性錯誤而非靜默失敗
                self.assertIsNone(store.get_bound_account(discord_uid))
                self.assertIn(discord_uid, fake_bot._pending_binds)
                self.assertIn("暫時性資料庫錯誤", inter.edit_original_response.await_args.kwargs["content"])

                # 2. 資料庫恢復且冷卻結束後重按驗證：綁定與名冊在同交易內原子寫入成功
                view._last_check_ts = 0.0
                inter2 = SimpleNamespace(
                    user=SimpleNamespace(id=discord_uid),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                await (cb(inter2) if callable(cb) else view.verify_btn(inter2, None))
                bound = store.get_bound_account(discord_uid)
                self.assertIsNotNone(bound)
                self.assertEqual(bound.acgn_user_id, "acgn_u_atom")
                self.assertNotIn(discord_uid, fake_bot._pending_binds)
                with store._connect() as conn:
                    row = conn.execute("SELECT name FROM saved_users WHERE user_id = ?", ("acgn_u_atom",)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["name"], "原子測試玩家")
                inter2.followup.send.assert_awaited_once()
            finally:
                bind_view_mod.install(bot=orig_bot)

    def test_bind_account_already_bound_same_self_heals_missing_roster(self):
        import sqlite3
        from contextlib import contextmanager

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")

            # 1. 模擬舊版半提交狀態：user_bindings 已存在，但 saved_users 缺失
            status0, _ = store.bind_account(
                discord_user_id=778899,
                acgn_user_id="acgn_legacy_u1",
                acgn_user_name="舊版玩家",
                sync_roster=False,
            )
            self.assertEqual(status0, "ok")
            with store._connect() as conn:
                self.assertIsNone(
                    conn.execute("SELECT name FROM saved_users WHERE user_id = ?", ("acgn_legacy_u1",)).fetchone()
                )

            # 再次以 sync_roster=True 綁定同帳號 -> 回傳 already_bound_same 且自動補寫 saved_users
            status1, existing1 = store.bind_account(
                discord_user_id=778899,
                acgn_user_id="acgn_legacy_u1",
                acgn_user_name="舊版玩家新名",
                sync_roster=True,
            )
            self.assertEqual(status1, "already_bound_same")
            self.assertIsNotNone(existing1)
            self.assertEqual(existing1.acgn_user_id, "acgn_legacy_u1")
            with store._connect() as conn:
                row1 = conn.execute("SELECT name FROM saved_users WHERE user_id = ?", ("acgn_legacy_u1",)).fetchone()
            self.assertIsNotNone(row1)
            self.assertEqual(row1["name"], "舊版玩家新名")

            # 2. 模擬競態衝突（IntegrityError -> already_bound_same）且 saved_users 缺失：仍須補寫名冊
            orig_connect = store._connect_immediate

            class _RaceConnProxy:
                def __init__(self, real_conn):
                    self._real = real_conn
                    self._injected = False

                def execute(self, sql, params=()):
                    if not self._injected and "INSERT INTO user_bindings" in sql:
                        self._injected = True
                        # 模擬另一個並發交易搶先寫入同一個 (discord_user_id, acgn_user_id) 但尚未寫名冊
                        self._real.execute(
                            "INSERT INTO user_bindings (discord_user_id, acgn_user_id, acgn_user_name, updated_at) VALUES (?, ?, ?, ?)",
                            (778900, "acgn_race_u2", "競態玩家", 1700000000.0),
                        )
                        raise sqlite3.IntegrityError("UNIQUE constraint failed: user_bindings.discord_user_id")
                    return self._real.execute(sql, params)

                def __getattr__(self, name):
                    return getattr(self._real, name)

            @contextmanager
            def _racy_connect():
                with orig_connect() as real_conn:
                    yield _RaceConnProxy(real_conn)

            with patch.object(store, "_connect_immediate", side_effect=_racy_connect):
                status2, existing2 = store.bind_account(
                    discord_user_id=778900,
                    acgn_user_id="acgn_race_u2",
                    acgn_user_name="競態玩家",
                    sync_roster=True,
                )

            self.assertEqual(status2, "already_bound_same")
            self.assertIsNotNone(existing2)
            self.assertEqual(existing2.acgn_user_id, "acgn_race_u2")
            with store._connect() as conn:
                row2 = conn.execute("SELECT name FROM saved_users WHERE user_id = ?", ("acgn_race_u2",)).fetchone()
            self.assertIsNotNone(row2)
            self.assertEqual(row2["name"], "競態玩家")

    def test_force_bind_account_overwrite_false_atomic_and_retry_self_heals(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")

            # 1. overwrite=False 名冊寫入失敗 -> 綁定與名冊必須同時回滾
            with patch.object(
                SubscriptionStore,
                "_upsert_user_conn",
                side_effect=sqlite3.OperationalError("roster disk full"),
            ):
                with self.assertRaises(sqlite3.OperationalError):
                    store.force_bind_account(
                        discord_user_id=881001,
                        acgn_user_id="acgn_fb_1",
                        acgn_user_name="強綁測試一",
                        overwrite=False,
                        sync_roster=True,
                    )

            self.assertIsNone(store.get_bound_account(881001))
            with store._connect() as conn:
                self.assertIsNone(
                    conn.execute("SELECT name FROM saved_users WHERE user_id = ?", ("acgn_fb_1",)).fetchone()
                )

            # 2. 資料庫恢復後重試 -> 同一交易完成綁定與名冊寫入
            status, conflicts = store.force_bind_account(
                discord_user_id=881001,
                acgn_user_id="acgn_fb_1",
                acgn_user_name="強綁測試一",
                overwrite=False,
                sync_roster=True,
            )
            self.assertEqual(status, "ok")
            self.assertEqual(conflicts, [])
            bound = store.get_bound_account(881001)
            self.assertIsNotNone(bound)
            self.assertEqual(bound.acgn_user_id, "acgn_fb_1")
            with store._connect() as conn:
                row = conn.execute("SELECT name FROM saved_users WHERE user_id = ?", ("acgn_fb_1",)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["name"], "強綁測試一")

            # 3. 模擬半完成狀態（user_bindings 已存在但 saved_users 缺失）-> overwrite=False 重試回傳 already_bound_same 且補寫名冊
            status_legacy, _ = store.bind_account(
                discord_user_id=881002,
                acgn_user_id="acgn_fb_legacy",
                acgn_user_name="舊半套玩家",
                sync_roster=False,
            )
            self.assertEqual(status_legacy, "ok")
            with store._connect() as conn:
                self.assertIsNone(
                    conn.execute("SELECT name FROM saved_users WHERE user_id = ?", ("acgn_fb_legacy",)).fetchone()
                )

            status_retry, existing_list = store.force_bind_account(
                discord_user_id=881002,
                acgn_user_id="acgn_fb_legacy",
                acgn_user_name="舊半套玩家更新名",
                overwrite=False,
                sync_roster=True,
            )
            self.assertEqual(status_retry, "already_bound_same")
            self.assertEqual(len(existing_list), 1)
            self.assertEqual(existing_list[0].acgn_user_id, "acgn_fb_legacy")
            with store._connect() as conn:
                row_healed = conn.execute(
                    "SELECT name FROM saved_users WHERE user_id = ?", ("acgn_fb_legacy",)
                ).fetchone()
            self.assertIsNotNone(row_healed)
            self.assertEqual(row_healed["name"], "舊半套玩家更新名")

    def test_force_bind_account_overwrite_true_atomic_rollback_and_retry(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")

            # 預先建立雙方既有綁定與待發 VIP 通知
            self.assertEqual(
                store.bind_account(882001, "acgn_old_a", "舊帳號A", sync_roster=True)[0],
                "ok",
            )
            self.assertEqual(
                store.bind_account(882002, "acgn_target_b", "目標帳號B", sync_roster=True)[0],
                "ok",
            )
            store.upsert_vip_alert(channel_id=9001, user_id=882001, scope="all_vip")
            store.mark_notification_delivery(
                event_key="vip:lv5:comp_fb_tx:h1:100",
                channel_id=9001,
                status="pending",
                payload_json='{"content": "broad", "recipient_user_ids": [882001]}',
                retry_delay_sec=0.0,
            )

            # 1. overwrite=True 名冊寫入失敗 -> 舊綁定刪除、新綁定寫入與 VIP 通知修剪必須全數回滾
            with patch.object(
                SubscriptionStore,
                "_upsert_user_conn",
                side_effect=sqlite3.OperationalError("roster io error"),
            ):
                with self.assertRaises(sqlite3.OperationalError):
                    store.force_bind_account(
                        discord_user_id=882001,
                        acgn_user_id="acgn_target_b",
                        acgn_user_name="目標帳號B新名",
                        overwrite=True,
                        sync_roster=True,
                    )

            old_a = store.get_bound_account(882001)
            old_b = store.get_bound_account(882002)
            self.assertIsNotNone(old_a)
            self.assertEqual(old_a.acgn_user_id, "acgn_old_a")
            self.assertIsNotNone(old_b)
            self.assertEqual(old_b.acgn_user_id, "acgn_target_b")
            self.assertTrue(store.has_pending_delivery("vip:lv5:comp_fb_tx:h1:100"))
            with store._connect() as conn:
                row_before = conn.execute(
                    "SELECT name FROM saved_users WHERE user_id = ?", ("acgn_target_b",)
                ).fetchone()
            self.assertEqual(row_before["name"], "目標帳號B")

            # 2. 資料庫恢復後重試 overwrite=True -> 原子覆蓋、修剪並同步名冊
            status, replaced = store.force_bind_account(
                discord_user_id=882001,
                acgn_user_id="acgn_target_b",
                acgn_user_name="目標帳號B新名",
                overwrite=True,
                sync_roster=True,
            )
            self.assertEqual(status, "ok")
            self.assertEqual(len(replaced), 2)
            self.assertEqual(store.get_bound_account(882001).acgn_user_id, "acgn_target_b")
            self.assertIsNone(store.get_bound_account(882002))
            self.assertFalse(store.has_pending_delivery("vip:lv5:comp_fb_tx:h1:100"))
            with store._connect() as conn:
                row_after = conn.execute(
                    "SELECT name FROM saved_users WHERE user_id = ?", ("acgn_target_b",)
                ).fetchone()
            self.assertIsNotNone(row_after)
            self.assertEqual(row_after["name"], "目標帳號B新名")

    async def test_cmd_force_bind_handles_roster_failure_rollback_and_idempotent_retry(self):
        import sqlite3
        from acgnbot import admin_commands as admin_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            target_uid = 123456789012345678
            other_uid = 223456789012345678
            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                _run_db=lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw),
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={target_uid: {"code": "ACGN-PENDING"}},
            )

            def _make_inter():
                return SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )

            orig_get_bot = admin_mod._get_bot
            orig_get_cd = admin_mod._get_sync_rank_global_cooldown_sec
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_get_cd)
                with patch.object(
                    admin_mod,
                    "_resolve_acgn_account_name",
                    new=AsyncMock(return_value="強綁指令玩家"),
                ), patch.object(store, "upsert_user", wraps=store.upsert_user) as spy_upsert:
                    # 1. overwrite=False 名冊寫入失敗：回滾、保留 pending、回報暫時性資料庫錯誤，且不單獨呼叫 upsert_user
                    inter_fail = _make_inter()
                    with patch.object(
                        SubscriptionStore,
                        "_upsert_user_conn",
                        side_effect=sqlite3.OperationalError("disk full"),
                    ):
                        await admin_mod.cmd_force_bind(
                            inter_fail, str(target_uid), "acgn_cmd_1", overwrite=False
                        )
                    self.assertIsNone(store.get_bound_account(target_uid))
                    self.assertIn(target_uid, fake_bot._pending_binds)
                    self.assertIn("暫時性資料庫錯誤", inter_fail.followup.send.await_args.args[0])
                    spy_upsert.assert_not_called()

                    # 2. 重試 overwrite=False 成功：原子寫入綁定與名冊、清除 pending
                    inter_ok = _make_inter()
                    await admin_mod.cmd_force_bind(
                        inter_ok, str(target_uid), "acgn_cmd_1", overwrite=False
                    )
                    self.assertIsNotNone(store.get_bound_account(target_uid))
                    self.assertNotIn(target_uid, fake_bot._pending_binds)
                    self.assertEqual(
                        inter_ok.followup.send.await_args.kwargs["embed"].title,
                        "🔗 已完成強制帳號綁定",
                    )
                    spy_upsert.assert_not_called()

                    # 3. 模擬半完成狀態（刪除 saved_users）再重跑同綁定 overwrite=False：不得誤判衝突，應冪等成功並補寫名冊
                    with store._connect() as conn:
                        conn.execute("DELETE FROM saved_users WHERE user_id = ?", ("acgn_cmd_1",))
                    fake_bot._pending_binds[target_uid] = {"code": "ACGN-STALE"}
                    inter_idem = _make_inter()
                    await admin_mod.cmd_force_bind(
                        inter_idem, str(target_uid), "acgn_cmd_1", overwrite=False
                    )
                    embed_idem = inter_idem.followup.send.await_args.kwargs["embed"]
                    self.assertEqual(embed_idem.title, "🔗 已確認帳號綁定（既有相同綁定）")
                    self.assertIn("已同步玩家名冊", embed_idem.description)
                    self.assertNotIn(target_uid, fake_bot._pending_binds)
                    with store._connect() as conn:
                        row = conn.execute(
                            "SELECT name FROM saved_users WHERE user_id = ?", ("acgn_cmd_1",)
                        ).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(row["name"], "強綁指令玩家")
                    spy_upsert.assert_not_called()

                    # 4. 真正衝突（不同 Discord 綁同 ACGN）在 overwrite=False 時仍應回報衝突
                    inter_conflict = _make_inter()
                    await admin_mod.cmd_force_bind(
                        inter_conflict, str(other_uid), "acgn_cmd_1", overwrite=False
                    )
                    self.assertIn("既有綁定衝突", inter_conflict.followup.send.await_args.args[0])
                    self.assertIsNone(store.get_bound_account(other_uid))

                    # 5. overwrite=True 名冊寫入失敗應回滾舊綁定；重試後成功覆蓋並同步名冊
                    inter_ow_fail = _make_inter()
                    with patch.object(
                        SubscriptionStore,
                        "_upsert_user_conn",
                        side_effect=sqlite3.OperationalError("overwrite disk full"),
                    ):
                        await admin_mod.cmd_force_bind(
                            inter_ow_fail, str(other_uid), "acgn_cmd_1", overwrite=True
                        )
                    self.assertIn("暫時性資料庫錯誤", inter_ow_fail.followup.send.await_args.args[0])
                    self.assertIsNotNone(store.get_bound_account(target_uid))
                    self.assertIsNone(store.get_bound_account(other_uid))

                    inter_ow_ok = _make_inter()
                    await admin_mod.cmd_force_bind(
                        inter_ow_ok, str(other_uid), "acgn_cmd_1", overwrite=True
                    )
                    self.assertIsNone(store.get_bound_account(target_uid))
                    self.assertEqual(store.get_bound_account(other_uid).acgn_user_id, "acgn_cmd_1")
                    embed_ow = inter_ow_ok.followup.send.await_args.kwargs["embed"]
                    self.assertEqual(embed_ow.title, "🔗 已完成強制帳號綁定")
                    self.assertIn("已覆蓋舊綁定", embed_ow.description)
                    spy_upsert.assert_not_called()
            finally:
                admin_mod.install(get_bot=orig_get_bot, get_sync_rank_global_cooldown_sec=orig_get_cd)

    def test_force_bind_overwrite_true_uses_immediate_lock_and_cleans_concurrent_vip_deliveries(self):
        import concurrent.futures
        import threading

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")

            # 1. 驗證 overwrite=True 透過 _connect_immediate() 取得 BEGIN IMMEDIATE 寫入鎖
            with patch.object(store, "_connect_immediate", wraps=store._connect_immediate) as spy_imm:
                status0, _ = store.force_bind_account(
                    discord_user_id=883001,
                    acgn_user_id="acgn_race_shared",
                    acgn_user_name="初始玩家",
                    overwrite=True,
                    sync_roster=True,
                )
            self.assertEqual(status0, "ok")
            spy_imm.assert_called_once()

            # 為 883001 與 883002 建立廣域 VIP 監察與待發通知，模擬並行搶綁同一個 acgn_race_shared
            store.upsert_vip_alert(channel_id=9101, user_id=883001, scope="all_vip")
            store.upsert_vip_alert(channel_id=9102, user_id=883002, scope="all_vip")
            store.mark_notification_delivery(
                event_key="vip:lv5:comp_race_1:h1:100",
                channel_id=9101,
                status="pending",
                payload_json='{"content": "u1", "recipient_user_ids": [883001]}',
                retry_delay_sec=0.0,
            )
            store.mark_notification_delivery(
                event_key="vip:lv5:comp_race_2:h2:100",
                channel_id=9102,
                status="pending",
                payload_json='{"content": "u2", "recipient_user_ids": [883002]}',
                retry_delay_sec=0.0,
            )

            # 2. 兩條執行緒同時以 overwrite=True 搶綁同一個 acgn_race_shared（且先後交替重跑多輪）
            barrier = threading.Barrier(2)

            def _worker(discord_uid: int, name: str):
                barrier.wait(timeout=5.0)
                return store.force_bind_account(
                    discord_user_id=discord_uid,
                    acgn_user_id="acgn_race_shared",
                    acgn_user_name=name,
                    overwrite=True,
                    sync_roster=True,
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(_worker, 883002, "搶綁者二")
                f2 = pool.submit(_worker, 883003, "搶綁者三")
                r1 = f1.result(timeout=10.0)
                r2 = f2.result(timeout=10.0)

            self.assertEqual(r1[0], "ok")
            self.assertEqual(r2[0], "ok")

            # 最終必須維持嚴格 1 對 1 綁定，且所有被覆蓋的舊帳號（至少含 883001；若 883003 勝出亦含 883002）皆無殘留 VIP pending delivery
            winner = store.get_bound_account_by_acgn_id("acgn_race_shared")
            self.assertIsNotNone(winner)
            self.assertIn(winner.discord_user_id, (883002, 883003))
            self.assertIsNone(store.get_bound_account(883001))
            self.assertFalse(store.has_pending_delivery("vip:lv5:comp_race_1:h1:100"))
            if winner.discord_user_id == 883003:
                self.assertIsNone(store.get_bound_account(883002))
                self.assertFalse(store.has_pending_delivery("vip:lv5:comp_race_2:h2:100"))
            else:
                self.assertIsNone(store.get_bound_account(883003))

            with store._connect() as conn:
                total_rows = conn.execute(
                    "SELECT COUNT(*) AS c FROM user_bindings WHERE acgn_user_id = ?",
                    ("acgn_race_shared",),
                ).fetchone()["c"]
                roster_row = conn.execute(
                    "SELECT name FROM saved_users WHERE user_id = ?",
                    ("acgn_race_shared",),
                ).fetchone()
            self.assertEqual(total_rows, 1)
            self.assertIsNotNone(roster_row)

    async def test_cmd_force_bind_and_normal_bind_serialize_under_user_lock(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import bind_view as bind_view_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            target_uid = 334455667788990011
            force_in_db = asyncio.Event()
            release_force_db = asyncio.Event()
            normal_entered_db = False

            orig_force_bind = store.force_bind_account
            orig_bind = store.bind_account

            def _slow_force_bind(*args, **kwargs):
                return orig_force_bind(*args, **kwargs)

            async def _run_db(fn, *args, **kwargs):
                nonlocal normal_entered_db
                if getattr(fn, '__name__', '') == 'force_bind_account':
                    force_in_db.set()
                    await release_force_db.wait()
                    return await asyncio.to_thread(_slow_force_bind, *args, **kwargs)
                if getattr(fn, '__name__', '') == 'bind_account':
                    normal_entered_db = True
                    return await asyncio.to_thread(orig_bind, *args, **kwargs)
                return await asyncio.to_thread(fn, *args, **kwargs)

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                _run_db=_run_db,
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                api=SimpleNamespace(
                    get_account_info=AsyncMock(
                        return_value={"name": "一般綁定玩家", "about": {"description": "ACGN-RACE88"}}
                    )
                ),
                _pending_binds={
                    target_uid: {
                        "acgn_user_id": "acgn_normal_u",
                        "acgn_name": "一般綁定玩家",
                        "code": "ACGN-RACE88",
                        "expires_at": time.time() + 600.0,
                    }
                },
            )

            inter_force = SimpleNamespace(
                user=SimpleNamespace(id=999999999999999999),
                response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
            )
            inter_normal = SimpleNamespace(
                user=SimpleNamespace(id=target_uid),
                response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
                edit_original_response=AsyncMock(),
            )

            orig_get_bot = admin_mod._get_bot
            orig_get_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_bv_bot = bind_view_mod.bot
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_get_cd)
                bind_view_mod.install(bot=fake_bot)
                view = bind_view_mod.BindVerifyView(
                    discord_user_id=target_uid,
                    acgn_user_id="acgn_normal_u",
                    acgn_name="一般綁定玩家",
                    code="ACGN-RACE88",
                    expires_at=time.time() + 600.0,
                )
                cb = getattr(view.verify_btn, "callback", None)

                with patch.object(
                    admin_mod,
                    "_resolve_acgn_account_name",
                    new=AsyncMock(return_value="強綁勝出玩家"),
                ):
                    t_force = asyncio.create_task(
                        admin_mod.cmd_force_bind(inter_force, str(target_uid), "acgn_force_u", overwrite=True)
                    )
                    await asyncio.wait_for(force_in_db.wait(), timeout=5.0)

                    # cmd_force_bind 正在鎖內寫入 DB 時啟動一般 /bind 驗證，必須被同一個 per-user lock 序列化
                    t_normal = asyncio.create_task(
                        cb(inter_normal) if callable(cb) else view.verify_btn(inter_normal, None)
                    )
                    await asyncio.sleep(0.05)
                    self.assertFalse(normal_entered_db)

                    release_force_db.set()
                    await asyncio.gather(t_force, t_normal)

                # cmd_force_bind 完成並清除 pending 後，一般 /bind 進入鎖時會偵測 pending 已失效，不得寫入 DB
                self.assertFalse(normal_entered_db)
                bound = store.get_bound_account(target_uid)
                self.assertIsNotNone(bound)
                self.assertEqual(bound.acgn_user_id, "acgn_force_u")
                self.assertNotIn(target_uid, fake_bot._pending_binds)
                self.assertIn("已過期或已被新的", inter_normal.edit_original_response.await_args.kwargs["content"])
            finally:
                admin_mod.install(get_bot=orig_get_bot, get_sync_rank_global_cooldown_sec=orig_get_cd)
                bind_view_mod.install(bot=orig_bv_bot)

    def test_unbind_methods_use_immediate_lock_and_return_exact_deleted_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")

            # 1. unbind_account_returning / unbind_account 皆須透過 _connect_immediate 取得寫入鎖並清理 VIP 紀錄
            self.assertEqual(store.bind_account(884001, "acgn_ub_1", "解綁玩家一", sync_roster=True)[0], "ok")
            store.upsert_vip_alert(channel_id=9201, user_id=884001, scope="all_vip")
            store.mark_notification_delivery(
                event_key="vip:lv5:comp_ub_1:h1:100",
                channel_id=9201,
                status="pending",
                payload_json='{"content": "ub1", "recipient_user_ids": [884001]}',
                retry_delay_sec=0.0,
            )
            with patch.object(store, "_connect_immediate", wraps=store._connect_immediate) as spy_imm:
                removed = store.unbind_account_returning(884001)
            spy_imm.assert_called_once()
            self.assertIsNotNone(removed)
            self.assertEqual(removed.discord_user_id, 884001)
            self.assertEqual(removed.acgn_user_id, "acgn_ub_1")
            self.assertEqual(removed.acgn_user_name, "解綁玩家一")
            self.assertIsNone(store.get_bound_account(884001))
            self.assertFalse(store.has_pending_delivery("vip:lv5:comp_ub_1:h1:100"))
            self.assertIsNone(store.unbind_account_returning(884001))

            # 2. unbind_account (bool) 維持向後相容且走 _connect_immediate
            self.assertEqual(store.bind_account(884002, "acgn_ub_2", "解綁玩家二", sync_roster=True)[0], "ok")
            with patch.object(store, "_connect_immediate", wraps=store._connect_immediate) as spy_imm2:
                self.assertTrue(store.unbind_account(884002))
            spy_imm2.assert_called_once()
            self.assertFalse(store.unbind_account(884002))

            # 3. unbind_by_acgn_user_id 走 _connect_immediate 並原子清理 VIP 待發通知
            self.assertEqual(store.bind_account(884003, "acgn_ub_3", "解綁玩家三", sync_roster=True)[0], "ok")
            store.upsert_vip_alert(channel_id=9203, user_id=884003, scope="all_vip")
            store.mark_notification_delivery(
                event_key="vip:lv5:comp_ub_3:h1:100",
                channel_id=9203,
                status="pending",
                payload_json='{"content": "ub3", "recipient_user_ids": [884003]}',
                retry_delay_sec=0.0,
            )
            with patch.object(store, "_connect_immediate", wraps=store._connect_immediate) as spy_imm3:
                removed_list = store.unbind_by_acgn_user_id("acgn_ub_3")
            spy_imm3.assert_called_once()
            self.assertEqual(len(removed_list), 1)
            self.assertEqual(removed_list[0].discord_user_id, 884003)
            self.assertIsNone(store.get_bound_account(884003))
            self.assertFalse(store.has_pending_delivery("vip:lv5:comp_ub_3:h1:100"))

    async def test_cmd_unbind_and_cmd_force_unbind_serialize_under_user_lock(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import user_commands as user_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            target_uid = 445566778899001122
            self.assertEqual(store.bind_account(target_uid, "acgn_init", "初始綁定", sync_roster=True)[0], "ok")

            force_in_db = asyncio.Event()
            release_force_db = asyncio.Event()
            unbind_entered_db = False

            async def _run_db(fn, *args, **kwargs):
                nonlocal unbind_entered_db
                name = getattr(fn, "__name__", "")
                if name == "force_bind_account":
                    force_in_db.set()
                    await release_force_db.wait()
                elif name in ("unbind_account", "unbind_account_returning", "unbind_account_if_matches"):
                    unbind_entered_db = True
                return await asyncio.to_thread(fn, *args, **kwargs)

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                _run_db=_run_db,
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={},
            )

            orig_admin_bot = admin_mod._get_bot
            orig_admin_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_user_bot = user_mod._get_bot
            orig_user_resolve = user_mod._resolve_foundation_user_names
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=lambda: fake_bot, resolve_foundation_user_names=orig_user_resolve)

                # 1. cmd_force_bind 持鎖寫入期間，cmd_force_unbind(discord_id) 必須等待鎖釋放後才執行，並回報實際刪除的新綁定
                inter_fb = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                inter_fu = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                with patch.object(
                    admin_mod,
                    "_resolve_acgn_account_name",
                    new=AsyncMock(return_value="改綁新帳號"),
                ):
                    t_fb = asyncio.create_task(
                        admin_mod.cmd_force_bind(inter_fb, str(target_uid), "acgn_new", overwrite=True)
                    )
                    await asyncio.wait_for(force_in_db.wait(), timeout=5.0)
                    t_fu = asyncio.create_task(admin_mod.cmd_force_unbind(inter_fu, str(target_uid)))
                    await asyncio.sleep(0.05)
                    self.assertFalse(unbind_entered_db)

                    release_force_db.set()
                    await asyncio.gather(t_fb, t_fu)

                self.assertTrue(unbind_entered_db)
                self.assertIsNone(store.get_bound_account(target_uid))
                fu_embed = inter_fu.followup.send.await_args.kwargs["embed"]
                self.assertIn("acgn_new", fu_embed.description)
                self.assertIn("改綁新帳號", fu_embed.description)

                # 2. cmd_unbind 亦透過同一個 get_bind_user_lock 序列化
                self.assertEqual(store.bind_account(target_uid, "acgn_u2", "一般解綁測試", sync_roster=True)[0], "ok")
                inter_ub = SimpleNamespace(
                    user=SimpleNamespace(id=target_uid),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                lock = fake_bot.get_bind_user_lock(target_uid)
                unbind_entered_db = False
                async with lock:
                    t_ub = asyncio.create_task(user_mod.cmd_unbind(inter_ub))
                    await asyncio.sleep(0.05)
                    inter_ub.response.defer.assert_awaited_once_with(ephemeral=True)
                    self.assertFalse(unbind_entered_db)
                await t_ub
                self.assertTrue(unbind_entered_db)
                self.assertIsNone(store.get_bound_account(target_uid))
                self.assertIn("已解除你的 ACGN 帳號綁定", inter_ub.followup.send.await_args.args[0])
            finally:
                admin_mod.install(get_bot=orig_admin_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=orig_user_bot, resolve_foundation_user_names=orig_user_resolve)

    async def test_cmd_bind_aborts_when_force_bind_then_unbind_or_direct_unbind_occurs_during_api(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import user_commands as user_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            gens: dict[int, int] = {}
            target_uid = 556677889900112233

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                api=SimpleNamespace(get_account_info=AsyncMock(return_value={"profile": {"ban": []}})),
                _run_db=lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw),
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={},
                _bind_state_generations=gens,
            )

            orig_admin_bot = admin_mod._get_bot
            orig_admin_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_user_bot = user_mod._get_bot
            orig_user_resolve = user_mod._resolve_foundation_user_names
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=lambda: fake_bot, resolve_foundation_user_names=orig_user_resolve)

                # 情境 1：/bind 等待外部 API 期間先 /force_bind 再 /unbind，DB 雖回到未綁定但代次已遞增，舊 /bind 不得寫入 pending
                api_entered = asyncio.Event()
                api_release = asyncio.Event()

                async def _slow_resolve(uid: str) -> str:
                    api_entered.set()
                    await api_release.wait()
                    return "舊驗證目標"

                inter_bind_1 = SimpleNamespace(
                    user=SimpleNamespace(id=target_uid),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                with patch.object(user_mod, "_resolve_acgn_account_name", side_effect=_slow_resolve):
                    t_bind = asyncio.create_task(user_mod.cmd_bind(inter_bind_1, "acgn_old"))
                    await asyncio.wait_for(api_entered.wait(), timeout=5.0)

                    inter_fb = SimpleNamespace(
                        user=SimpleNamespace(id=999999999999999999),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    with patch.object(admin_mod, "_resolve_acgn_account_name", new=AsyncMock(return_value="強制綁定帳號")):
                        await admin_mod.cmd_force_bind(inter_fb, str(target_uid), "acgn_forced", overwrite=True)

                    inter_ub = SimpleNamespace(
                        user=SimpleNamespace(id=target_uid),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    await user_mod.cmd_unbind(inter_ub)
                    self.assertIsNone(store.get_bound_account(target_uid))

                    api_release.set()
                    await t_bind

                self.assertNotIn(target_uid, fake_bot._pending_binds)
                self.assertIn("已有變更", inter_bind_1.followup.send.await_args.args[0])

                # 情境 2：/bind 等待外部 API 期間直接 /unbind（即使尚未有 DB 綁定），舊 /bind 仍須偵測代次變更並取消
                api_entered.clear()
                api_release.clear()
                inter_bind_2 = SimpleNamespace(
                    user=SimpleNamespace(id=target_uid),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                with patch.object(user_mod, "_resolve_acgn_account_name", side_effect=_slow_resolve):
                    t_bind_2 = asyncio.create_task(user_mod.cmd_bind(inter_bind_2, "acgn_old_2"))
                    await asyncio.wait_for(api_entered.wait(), timeout=5.0)

                    inter_ub_2 = SimpleNamespace(
                        user=SimpleNamespace(id=target_uid),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    await user_mod.cmd_unbind(inter_ub_2)

                    api_release.set()
                    await t_bind_2

                self.assertNotIn(target_uid, fake_bot._pending_binds)
                self.assertIn("已有變更", inter_bind_2.followup.send.await_args.args[0])

                # 情境 3：/bind 等待外部 API 期間被 /force_bind 且未解綁，鎖內二次檢查必須拒絕建立 pending
                api_entered.clear()
                api_release.clear()
                inter_bind_3 = SimpleNamespace(
                    user=SimpleNamespace(id=target_uid),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                with patch.object(user_mod, "_resolve_acgn_account_name", side_effect=_slow_resolve):
                    t_bind_3 = asyncio.create_task(user_mod.cmd_bind(inter_bind_3, "acgn_old_3"))
                    await asyncio.wait_for(api_entered.wait(), timeout=5.0)

                    inter_fb_3 = SimpleNamespace(
                        user=SimpleNamespace(id=999999999999999999),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    with patch.object(admin_mod, "_resolve_acgn_account_name", new=AsyncMock(return_value="新強制帳號")):
                        await admin_mod.cmd_force_bind(inter_fb_3, str(target_uid), "acgn_forced_3", overwrite=True)

                    api_release.set()
                    await t_bind_3

                self.assertNotIn(target_uid, fake_bot._pending_binds)
                self.assertIn("禁止重複綁定", inter_bind_3.followup.send.await_args.args[0])
            finally:
                admin_mod.install(get_bot=orig_admin_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=orig_user_bot, resolve_foundation_user_names=orig_user_resolve)

    async def test_cmd_force_unbind_by_acgn_id_serializes_with_verify_and_invalidates_pending(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import bind_view as bind_view_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            gens: dict[int, int] = {}
            uid_bound = 660001
            uid_pending = 660002
            self.assertEqual(store.bind_account(uid_bound, "acgn_batch", "已綁定玩家", sync_roster=True)[0], "ok")

            verify_api_entered = asyncio.Event()
            verify_api_release = asyncio.Event()
            verify_in_db = asyncio.Event()
            release_verify_db = asyncio.Event()
            unbind_entered_db = False

            async def _get_acct_info(acgn_id: str, use_cache: bool = False):
                verify_api_entered.set()
                await verify_api_release.wait()
                return {"about": {"description": "ACGN-BATCH1 ACGN-BATCH2"}}

            async def _run_db(fn, *args, **kwargs):
                nonlocal unbind_entered_db
                name = getattr(fn, "__name__", "")
                if name == "bind_account":
                    verify_in_db.set()
                    await release_verify_db.wait()
                elif name == "unbind_by_acgn_user_id":
                    unbind_entered_db = True
                return await asyncio.to_thread(fn, *args, **kwargs)

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                api=SimpleNamespace(get_account_info=_get_acct_info),
                _run_db=_run_db,
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={
                    uid_pending: {
                        "acgn_user_id": "acgn_batch",
                        "acgn_name": "批次目標",
                        "code": "ACGN-BATCH1",
                        "expires_at": time.time() + 300.0,
                    },
                },
                _bind_state_generations=gens,
            )

            orig_admin_bot = admin_mod._get_bot
            orig_admin_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_bv_bot = bind_view_mod.bot
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                bind_view_mod.install(bot=fake_bot)

                # 1) 舊驗證按鈕等待 API 期間，ACGN ID 批次解綁執行並清除受影響使用者的 pending 與推進代次
                view_1 = bind_view_mod.BindVerifyView(
                    discord_user_id=uid_pending,
                    acgn_user_id="acgn_batch",
                    acgn_name="批次目標",
                    code="ACGN-BATCH1",
                    expires_at=time.time() + 300.0,
                )
                inter_v1 = SimpleNamespace(
                    user=SimpleNamespace(id=uid_pending),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                t_v1 = asyncio.create_task((getattr(view_1.verify_btn, 'callback', None) or (lambda _i: view_1.verify_btn(_i, None)))(inter_v1))
                await asyncio.wait_for(verify_api_entered.wait(), timeout=5.0)

                inter_fu = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                await admin_mod.cmd_force_unbind(inter_fu, "acgn_batch")
                self.assertIsNone(store.get_bound_account(uid_bound))
                self.assertNotIn(uid_pending, fake_bot._pending_binds)
                self.assertGreaterEqual(gens.get(uid_bound, 0), 1)
                self.assertGreaterEqual(gens.get(uid_pending, 0), 1)

                verify_api_release.set()
                await t_v1
                # 舊驗證進入鎖時發現 pending 已被批次解綁清除，不得重新寫入綁定
                self.assertIsNone(store.get_bound_account(uid_pending))
                self.assertIn("已過期", inter_v1.edit_original_response.await_args.kwargs["content"])

                # 2) 若驗證按鈕已進入使用者鎖寫入 DB，ACGN ID 批次解綁必須等待其鎖釋放後才執行刪除
                verify_api_entered.clear()
                verify_api_release.set()
                verify_in_db.clear()
                release_verify_db.clear()
                unbind_entered_db = False
                fake_bot._pending_binds[uid_pending] = {
                    "acgn_user_id": "acgn_batch",
                    "acgn_name": "批次目標",
                    "code": "ACGN-BATCH2",
                    "expires_at": time.time() + 300.0,
                    "acgn_generation": bind_view_mod._get_acgn_bind_state_generation(fake_bot, "acgn_batch"),
                }
                view_2 = bind_view_mod.BindVerifyView(
                    discord_user_id=uid_pending,
                    acgn_user_id="acgn_batch",
                    acgn_name="批次目標",
                    code="ACGN-BATCH2",
                    expires_at=time.time() + 300.0,
                )
                inter_v2 = SimpleNamespace(
                    user=SimpleNamespace(id=uid_pending),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                t_v2 = asyncio.create_task((getattr(view_2.verify_btn, 'callback', None) or (lambda _i: view_2.verify_btn(_i, None)))(inter_v2))
                await asyncio.wait_for(verify_in_db.wait(), timeout=5.0)

                inter_fu_2 = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                t_fu_2 = asyncio.create_task(admin_mod.cmd_force_unbind(inter_fu_2, "acgn_batch"))
                await asyncio.sleep(0.05)
                self.assertFalse(unbind_entered_db)

                release_verify_db.set()
                await asyncio.gather(t_v2, t_fu_2)
                self.assertTrue(unbind_entered_db)
                self.assertIsNone(store.get_bound_account(uid_pending))
                self.assertNotIn(uid_pending, fake_bot._pending_binds)
            finally:
                admin_mod.install(get_bot=orig_admin_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                bind_view_mod.install(bot=orig_bv_bot)

    async def test_force_unbind_confirm_view_invalidates_pending_and_blocks_stale_bind(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import bind_view as bind_view_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            gens: dict[int, int] = {}
            target_uid = 770001
            self.assertEqual(store.bind_account(target_uid, "acgn_panel", "面板解綁測試", sync_roster=True)[0], "ok")
            bound = store.get_bound_account(target_uid)
            assert bound is not None

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                api=SimpleNamespace(get_account_info=AsyncMock(return_value={"about": {"description": "ACGN-STALE9"}})),
                _run_db=lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw),
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={
                    target_uid: {
                        "acgn_user_id": "acgn_panel",
                        "acgn_name": "面板解綁測試",
                        "code": "ACGN-STALE9",
                        "expires_at": time.time() + 300.0,
                    },
                },
                _bind_state_generations=gens,
            )

            orig_admin_bot = admin_mod._get_bot
            orig_admin_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_bv_bot = bind_view_mod.bot
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                bind_view_mod.install(bot=fake_bot)

                confirm_view = admin_mod.ForceUnbindConfirmView(
                    target=SimpleNamespace(id=target_uid, display_name="測試玩家"),
                    acgn_user_id=bound.acgn_user_id,
                    acgn_user_name=bound.acgn_user_name,
                    expected_updated_at=bound.updated_at,
                )
                inter_confirm = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                await (getattr(confirm_view.confirm_btn, 'callback', None) or (lambda _i: confirm_view.confirm_btn(_i, None)))(inter_confirm)

                self.assertIsNone(store.get_bound_account(target_uid))
                self.assertNotIn(target_uid, fake_bot._pending_binds)
                self.assertGreaterEqual(gens.get(target_uid, 0), 1)

                # 確認面板解綁後，舊驗證按鈕不得重新生效
                stale_view = bind_view_mod.BindVerifyView(
                    discord_user_id=target_uid,
                    acgn_user_id="acgn_panel",
                    acgn_name="面板解綁測試",
                    code="ACGN-STALE9",
                    expires_at=time.time() + 300.0,
                )
                inter_stale = SimpleNamespace(
                    user=SimpleNamespace(id=target_uid),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                await (getattr(stale_view.verify_btn, 'callback', None) or (lambda _i: stale_view.verify_btn(_i, None)))(inter_stale)
                self.assertIsNone(store.get_bound_account(target_uid))
                self.assertIn("已過期", inter_stale.response.edit_message.await_args.kwargs["content"])
            finally:
                admin_mod.install(get_bot=orig_admin_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                bind_view_mod.install(bot=orig_bv_bot)

    async def test_cmd_bind_aborts_when_acgn_id_batch_unbind_occurs_during_api_wait(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import user_commands as user_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            user_gens: dict[int, int] = {}
            acgn_gens: dict[str, int] = {}
            user_a = 880001000000000001
            user_b = 880002000000000002

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                api=SimpleNamespace(get_account_info=AsyncMock(return_value={"profile": {"ban": []}})),
                _run_db=lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw),
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={},
                _bind_state_generations=user_gens,
                _acgn_bind_state_generations=acgn_gens,
            )

            orig_admin_bot = admin_mod._get_bot
            orig_admin_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_user_bot = user_mod._get_bot
            orig_user_resolve = user_mod._resolve_foundation_user_names
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=lambda: fake_bot, resolve_foundation_user_names=orig_user_resolve)

                api_entered = asyncio.Event()
                api_release = asyncio.Event()

                async def _slow_resolve(uid: str) -> str:
                    api_entered.set()
                    await api_release.wait()
                    return "目標ACGN帳號"

                # 情境 1：A 執行 /bind X 等待 API（尚未建立 pending）→ 管理員 force_bind X 給 B → 管理員以 ACGN ID X 批次解綁
                # A 的 Discord generation 未變且 DB 已無 X 綁定，但 ACGN ID 代次已推進，A 的舊 /bind 必須中止且不得建立 pending
                inter_bind_a = SimpleNamespace(
                    user=SimpleNamespace(id=user_a),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                with patch.object(user_mod, "_resolve_acgn_account_name", side_effect=_slow_resolve):
                    t_bind_a = asyncio.create_task(user_mod.cmd_bind(inter_bind_a, "acgn_target_x"))
                    await asyncio.wait_for(api_entered.wait(), timeout=5.0)

                    inter_fb_b = SimpleNamespace(
                        user=SimpleNamespace(id=999999999999999999),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    with patch.object(admin_mod, "_resolve_acgn_account_name", new=AsyncMock(return_value="目標ACGN帳號")):
                        await admin_mod.cmd_force_bind(inter_fb_b, str(user_b), "acgn_target_x", overwrite=True)
                    self.assertIsNotNone(store.get_bound_account(user_b))

                    inter_fu_x = SimpleNamespace(
                        user=SimpleNamespace(id=999999999999999999),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    await admin_mod.cmd_force_unbind(inter_fu_x, "acgn_target_x")
                    self.assertIsNone(store.get_bound_account(user_b))
                    self.assertEqual(user_gens.get(user_a, 0), 0)
                    self.assertGreaterEqual(acgn_gens.get("acgn_target_x", 0), 2)

                    api_release.set()
                    await t_bind_a

                self.assertNotIn(user_a, fake_bot._pending_binds)
                self.assertIn("已有變更", inter_bind_a.followup.send.await_args.args[0])

                # 情境 2：A 執行 /bind Y 等待 API（尚無人綁定 Y）→ 管理員直接以 ACGN ID Y 執行 /force_unbind
                api_entered.clear()
                api_release.clear()
                inter_bind_y = SimpleNamespace(
                    user=SimpleNamespace(id=user_a),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                with patch.object(user_mod, "_resolve_acgn_account_name", side_effect=_slow_resolve):
                    t_bind_y = asyncio.create_task(user_mod.cmd_bind(inter_bind_y, "acgn_target_y"))
                    await asyncio.wait_for(api_entered.wait(), timeout=5.0)

                    inter_fu_y = SimpleNamespace(
                        user=SimpleNamespace(id=999999999999999999),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    await admin_mod.cmd_force_unbind(inter_fu_y, "acgn_target_y")
                    self.assertGreaterEqual(acgn_gens.get("acgn_target_y", 0), 1)

                    api_release.set()
                    await t_bind_y

                self.assertNotIn(user_a, fake_bot._pending_binds)
                self.assertIn("已有變更", inter_bind_y.followup.send.await_args.args[0])
            finally:
                admin_mod.install(get_bot=orig_admin_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=orig_user_bot, resolve_foundation_user_names=orig_user_resolve)

    async def test_established_pending_bind_rejects_verify_after_acgn_generation_changes(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import bind_view as bind_view_mod
        from acgnbot import user_commands as user_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            user_gens: dict[int, int] = {}
            acgn_gens: dict[str, int] = {}
            user_a = 910001000000000001
            user_b = 910002000000000002

            verify_api_entered = asyncio.Event()
            verify_api_release = asyncio.Event()
            pause_verify_api = False

            async def _get_acct_info(acgn_id: str, use_cache: bool = False):
                if not use_cache and pause_verify_api:
                    verify_api_entered.set()
                    await verify_api_release.wait()
                pending_a = fake_bot._pending_binds.get(user_a) or {}
                code_txt = str(pending_a.get("code") or "ACGN-FALLBACK")
                return {
                    "profile": {"ban": []},
                    "about": {"description": f"bio {code_txt}"},
                }

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                api=SimpleNamespace(get_account_info=_get_acct_info),
                _run_db=lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw),
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={},
                _bind_state_generations=user_gens,
                _acgn_bind_state_generations=acgn_gens,
            )

            orig_admin_bot = admin_mod._get_bot
            orig_admin_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_user_bot = user_mod._get_bot
            orig_user_resolve = user_mod._resolve_foundation_user_names
            orig_bv_bot = bind_view_mod.bot
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=lambda: fake_bot, resolve_foundation_user_names=orig_user_resolve)
                bind_view_mod.install(bot=fake_bot)

                async def _create_pending_for_a(acgn_id: str):
                    inter_b = SimpleNamespace(
                        user=SimpleNamespace(id=user_a),
                        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                        followup=SimpleNamespace(send=AsyncMock()),
                    )
                    with patch.object(user_mod, "_resolve_acgn_account_name", new=AsyncMock(return_value="目標玩家")):
                        await user_mod.cmd_bind(inter_b, acgn_id)
                    pending = fake_bot._pending_binds.get(user_a)
                    self.assertIsNotNone(pending)
                    self.assertIn("acgn_generation", pending)
                    view = inter_b.followup.send.await_args.kwargs["view"]
                    return view, dict(pending)

                # 情境 1 + 2 + 4：A 建立 pending X → force-bind X 給 B → B 以 Discord ID 解綁（DB 回到未綁定）→ A 舊驗證不得繼續或恢復
                view_1, _ = await _create_pending_for_a("acgn_case_1")
                inter_fb_1 = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                with patch.object(admin_mod, "_resolve_acgn_account_name", new=AsyncMock(return_value="目標玩家")):
                    await admin_mod.cmd_force_bind(inter_fb_1, str(user_b), "acgn_case_1", overwrite=True)
                self.assertIsNotNone(store.get_bound_account(user_b))

                # 1a) force-bind 後，A 的舊驗證在 pre-check 即因 acgn_generation 變更被拒
                inter_v1_fb = SimpleNamespace(
                    user=SimpleNamespace(id=user_a),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                await (getattr(view_1.verify_btn, "callback", None) or (lambda _i: view_1.verify_btn(_i, None)))(inter_v1_fb)
                self.assertIsNone(store.get_bound_account(user_a))
                self.assertNotIn(user_a, fake_bot._pending_binds)
                self.assertIn("已過期", inter_v1_fb.response.edit_message.await_args.kwargs["content"])

                # 1b) 另一組 pending：A 建立 pending X2 → force-bind 給 B → 管理員以 Discord ID 解綁 B（DB 回到未綁定）→ A 點舊驗證仍必須被拒
                view_2, _ = await _create_pending_for_a("acgn_case_2")
                with patch.object(admin_mod, "_resolve_acgn_account_name", new=AsyncMock(return_value="目標玩家")):
                    await admin_mod.cmd_force_bind(inter_fb_1, str(user_b), "acgn_case_2", overwrite=True)
                inter_fu_b = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                await admin_mod.cmd_force_unbind(inter_fu_b, str(user_b))
                self.assertIsNone(store.get_bound_account(user_b))
                self.assertIsNone(store.get_bound_account_by_acgn_id("acgn_case_2"))

                inter_v2 = SimpleNamespace(
                    user=SimpleNamespace(id=user_a),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                await (getattr(view_2.verify_btn, "callback", None) or (lambda _i: view_2.verify_btn(_i, None)))(inter_v2)
                self.assertIsNone(store.get_bound_account(user_a))
                self.assertNotIn(user_a, fake_bot._pending_binds)
                self.assertIn("已過期", inter_v2.response.edit_message.await_args.kwargs["content"])

                # 情境 3：A 建立 pending X3 → verify_btn 等待外部 API 期間 B 經由確認面板解綁 X3 → 鎖內二次檢查必須拒絕寫入 DB
                view_3, _ = await _create_pending_for_a("acgn_case_3")
                pause_verify_api = True
                verify_api_entered.clear()
                verify_api_release.clear()
                inter_v3 = SimpleNamespace(
                    user=SimpleNamespace(id=user_a),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                t_v3 = asyncio.create_task(
                    (getattr(view_3.verify_btn, "callback", None) or (lambda _i: view_3.verify_btn(_i, None)))(inter_v3)
                )
                await asyncio.wait_for(verify_api_entered.wait(), timeout=5.0)

                # 在 A 驗證等待 API 期間，先直接於 DB 寫入 B 綁定 X3，再由管理員點擊 ForceUnbindConfirmView 解綁 B
                self.assertEqual(store.bind_account(user_b, "acgn_case_3", "目標玩家", sync_roster=True)[0], "ok")
                bound_b = store.get_bound_account(user_b)
                assert bound_b is not None
                confirm_view = admin_mod.ForceUnbindConfirmView(
                    target=SimpleNamespace(id=user_b, display_name="玩家B"),
                    acgn_user_id=bound_b.acgn_user_id,
                    acgn_user_name=bound_b.acgn_user_name,
                    expected_updated_at=bound_b.updated_at,
                )
                inter_confirm = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                await (getattr(confirm_view.confirm_btn, "callback", None) or (lambda _i: confirm_view.confirm_btn(_i, None)))(inter_confirm)
                self.assertIsNone(store.get_bound_account(user_b))
                self.assertIsNone(store.get_bound_account_by_acgn_id("acgn_case_3"))

                verify_api_release.set()
                await t_v3
                # 即使 DB 已無 X3 綁定，鎖內二次核對發現 acgn_generation 已變，必須拒絕寫入並清除 pending
                self.assertIsNone(store.get_bound_account(user_a))
                self.assertNotIn(user_a, fake_bot._pending_binds)
                self.assertIn("已過期", inter_v3.edit_original_response.await_args.kwargs["content"])
            finally:
                admin_mod.install(get_bot=orig_admin_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=orig_user_bot, resolve_foundation_user_names=orig_user_resolve)
                bind_view_mod.install(bot=orig_bv_bot)

    async def test_verify_btn_rejects_bind_when_other_user_unbinds_between_gen_check_and_db_write(self):
        from acgnbot import admin_commands as admin_mod
        from acgnbot import bind_view as bind_view_mod
        from acgnbot import user_commands as user_mod

        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            locks: dict[int, asyncio.Lock] = {}
            user_gens: dict[int, int] = {}
            acgn_gens: dict[str, int] = {}
            user_a = 920001000000000001
            user_b = 920002000000000002

            before_db_write = asyncio.Event()
            release_db_write = asyncio.Event()
            intercept_bind_account = False

            async def _run_db(fn, *args, **kwargs):
                if intercept_bind_account and getattr(fn, "__name__", "") == "bind_account":
                    before_db_write.set()
                    await release_db_write.wait()
                return await asyncio.to_thread(fn, *args, **kwargs)

            async def _get_acct_info(acgn_id: str, use_cache: bool = False):
                pending_a = fake_bot._pending_binds.get(user_a) or {}
                code_txt = str(pending_a.get("code") or "ACGN-RACE")
                return {
                    "profile": {"ban": []},
                    "about": {"description": f"bio {code_txt}"},
                }

            fake_bot = SimpleNamespace(
                is_bot_owner=AsyncMock(return_value=True),
                store=store,
                api=SimpleNamespace(get_account_info=_get_acct_info),
                _run_db=_run_db,
                refresh_bound_display_names_sync=lambda: None,
                get_bind_user_lock=lambda uid: locks.setdefault(int(uid), asyncio.Lock()),
                _pending_binds={},
                _bind_state_generations=user_gens,
                _acgn_bind_state_generations=acgn_gens,
            )

            orig_admin_bot = admin_mod._get_bot
            orig_admin_cd = admin_mod._get_sync_rank_global_cooldown_sec
            orig_user_bot = user_mod._get_bot
            orig_user_resolve = user_mod._resolve_foundation_user_names
            orig_bv_bot = bind_view_mod.bot
            try:
                admin_mod.install(get_bot=lambda: fake_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=lambda: fake_bot, resolve_foundation_user_names=orig_user_resolve)
                bind_view_mod.install(bot=fake_bot)

                async def _setup_race_case(acgn_id: str):
                    # B 先綁定 acgn_id；A 透過 cmd_bind 取得對應當時 DB 代次的 pending（模擬同代次跨使用者競態）
                    self.assertEqual(store.bind_account(user_b, acgn_id, "玩家B目標", sync_roster=True)[0], "ok")
                    db_gen_now = store.get_acgn_bind_generation(acgn_id)
                    mem_gen_now = acgn_gens.get(acgn_id, 0)
                    code = "ACGN-RACE99"
                    exp = time.time() + 300.0
                    fake_bot._pending_binds[user_a] = {
                        "acgn_user_id": acgn_id,
                        "acgn_name": "玩家B目標",
                        "code": code,
                        "expires_at": exp,
                        "acgn_generation": mem_gen_now,
                        "db_acgn_generation": db_gen_now,
                    }
                    return bind_view_mod.BindVerifyView(
                        discord_user_id=user_a,
                        acgn_user_id=acgn_id,
                        acgn_name="玩家B目標",
                        code=code,
                        expires_at=exp,
                    )

                # 情境 1：A 通過鎖內記憶體 generation 檢查後停在 bind_account SQLite 寫入前 → 管理員執行 /force_unbind B
                view_1 = await _setup_race_case("acgn_cross_fu")
                intercept_bind_account = True
                before_db_write.clear()
                release_db_write.clear()
                inter_v1 = SimpleNamespace(
                    user=SimpleNamespace(id=user_a),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                t_v1 = asyncio.create_task(
                    (getattr(view_1.verify_btn, "callback", None) or (lambda _i: view_1.verify_btn(_i, None)))(inter_v1)
                )
                await asyncio.wait_for(before_db_write.wait(), timeout=5.0)

                inter_fu_b = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                )
                await admin_mod.cmd_force_unbind(inter_fu_b, str(user_b))
                self.assertIsNone(store.get_bound_account(user_b))
                self.assertIsNone(store.get_bound_account_by_acgn_id("acgn_cross_fu"))

                release_db_write.set()
                await t_v1
                # SQLite BEGIN IMMEDIATE 內比對 acgn_bind_generations 發現代次已變，必須回傳 stale_generation 且不得寫入 A
                self.assertIsNone(store.get_bound_account(user_a))
                self.assertNotIn(user_a, fake_bot._pending_binds)
                self.assertIn("已過期", inter_v1.edit_original_response.await_args.kwargs["content"])

                # 情境 2：A 通過鎖內記憶體 generation 檢查後停在 bind_account SQLite 寫入前 → 管理員點擊 ForceUnbindConfirmView 解綁 B
                view_2 = await _setup_race_case("acgn_cross_panel")
                bound_b2 = store.get_bound_account(user_b)
                assert bound_b2 is not None
                before_db_write.clear()
                release_db_write.clear()
                inter_v2 = SimpleNamespace(
                    user=SimpleNamespace(id=user_a),
                    response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock()),
                    followup=SimpleNamespace(send=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                t_v2 = asyncio.create_task(
                    (getattr(view_2.verify_btn, "callback", None) or (lambda _i: view_2.verify_btn(_i, None)))(inter_v2)
                )
                await asyncio.wait_for(before_db_write.wait(), timeout=5.0)

                confirm_view = admin_mod.ForceUnbindConfirmView(
                    target=SimpleNamespace(id=user_b, display_name="玩家B"),
                    acgn_user_id=bound_b2.acgn_user_id,
                    acgn_user_name=bound_b2.acgn_user_name,
                    expected_updated_at=bound_b2.updated_at,
                )
                inter_confirm = SimpleNamespace(
                    user=SimpleNamespace(id=999999999999999999),
                    response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
                    edit_original_response=AsyncMock(),
                )
                await (getattr(confirm_view.confirm_btn, "callback", None) or (lambda _i: confirm_view.confirm_btn(_i, None)))(inter_confirm)
                self.assertIsNone(store.get_bound_account(user_b))
                self.assertIsNone(store.get_bound_account_by_acgn_id("acgn_cross_panel"))

                release_db_write.set()
                await t_v2
                self.assertIsNone(store.get_bound_account(user_a))
                self.assertNotIn(user_a, fake_bot._pending_binds)
                self.assertIn("已過期", inter_v2.edit_original_response.await_args.kwargs["content"])
            finally:
                admin_mod.install(get_bot=orig_admin_bot, get_sync_rank_global_cooldown_sec=orig_admin_cd)
                user_mod.install(get_bot=orig_user_bot, resolve_foundation_user_names=orig_user_resolve)
                bind_view_mod.install(bot=orig_bv_bot)

    async def test_prune_gcs_backups_rechecks_prune_hold_before_rm_after_ls(self):
        """GCS 清理在取得 ls 清單後、執行 rm 前若異常保護鎖已生效，必須立即中止刪除。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            fake = _FakeBotForHardening(store, str(Path(tmp) / "restart_reason.json"))
            gcloud_cmds: list[tuple] = []

            async def _fake_gcloud(*args, timeout=60.0):
                gcloud_cmds.append(args)
                if len(args) >= 2 and args[1] == "ls":
                    # 模擬取得遠端清單後、送出 rm 前，另一備份偵測到異常並建立保護鎖
                    store._set_backup_prune_hold(
                        store.backup_dir,
                        reason="mid-prune anomaly detected",
                        unhealthy_filename="daily_20261219_000000_000_bad00001.db.gz",
                        newest_size=123,
                        core_records=0,
                    )
                    return (
                        0,
                        "gs://test-bucket/backups/daily_20200101_000000_000_aaaa1111.db.gz#1\n"
                        "gs://test-bucket/backups/daily_20200101_000000_000_aaaa1111.db.gz.sha256#1\n",
                        "",
                    )
                return (0, "", "")

            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket/backups"),
                patch.object(bot_mod, "GCS_BACKUP_PRUNE_ENABLED", True),
                patch.object(fake, "_run_gcloud_subprocess", side_effect=_fake_gcloud),
            ):
                deleted, err = await fake._prune_gcs_backups(retention_days=7)

            self.assertEqual(deleted, 0)
            self.assertIsNone(err)
            # 僅執行 ls，絕不執行 rm
            self.assertEqual(len(gcloud_cmds), 1)
            self.assertEqual(gcloud_cmds[0][1], "ls")

    async def test_bg_gcs_sync_serializes_prune_with_backup_lock_and_aborts_on_new_prune_hold(self):
        """背景 GCS 清理必須與 _db_backup_lock 序列化；若另一備份觸發保護鎖，背景清理不得刪除遠端備份。"""
        with tempfile.TemporaryDirectory() as tmp:
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=Path(tmp) / "backups")
            for i in range(20):
                store.bind_account(10000 + i, f"u_{i}", f"Player_{i}")
            fake = _FakeBotForHardening(store, str(Path(tmp) / "restart_reason.json"))

            sync_started = asyncio.Event()
            allow_sync_finish = asyncio.Event()
            gcloud_cmds: list[tuple] = []

            async def _controlled_sync(gz_path: str, sha_path: str):
                sync_started.set()
                await allow_sync_finish.wait()
                return (True, None)

            async def _fake_gcloud(*args, timeout=60.0):
                gcloud_cmds.append(args)
                return (
                    0,
                    "gs://test-bucket/backups/daily_20200101_000000_000_aaaa1111.db.gz#1\n",
                    "",
                )

            with (
                patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket/backups"),
                patch.object(bot_mod, "GCS_BACKUP_PRUNE_ENABLED", True),
                patch.object(fake, "_sync_backup_to_gcs", side_effect=_controlled_sync),
                patch.object(fake, "_run_gcloud_subprocess", side_effect=_fake_gcloud),
            ):
                # 1. 執行正常背景備份（釋放 _db_backup_lock 後背景上傳卡在 sync_started）
                await fake.run_db_backup(prefix="pre_round", sync_gcs=True, sync_gcs_in_background=True)
                await asyncio.wait_for(sync_started.wait(), timeout=2.0)

                # 2. 在背景上傳完成前，模擬資料異常歸零並執行第二次備份觸發保護鎖
                with store._connect() as conn:
                    conn.execute("DELETE FROM user_bindings")
                info2 = await fake.run_db_backup(prefix="daily", sync_gcs=False)
                self.assertTrue(info2.get("prune_skipped_reason"))
                self.assertIsNotNone(store.is_backup_prune_held())

                # 3. 放行背景上傳並等待背景任務結束：背景清理取得 _db_backup_lock 後應見到保護鎖而跳過
                allow_sync_finish.set()
                if fake._bg_tasks:
                    await asyncio.gather(*list(fake._bg_tasks))

            # 保護鎖已生效，連 gcloud storage ls / rm 都不應執行
            self.assertEqual(gcloud_cmds, [])


    async def test_prune_hold_write_failure_falls_back_and_blocks_daily_shortcut_prune(self) -> None:
        """保護鎖檔寫入失敗時，應回報失敗並改以 SQLite/記憶體備援落鎖，且每日備份捷徑不可清理本機或 GCS 備份。"""
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            store = SubscriptionStore(Path(td) / "test.db", backup_dir=bdir, auto_restore_on_startup=False)
            for i in range(10):
                store.bind_account(1000 + i, f"acgn_{i}", f"User{i}")
            healthy = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(healthy["prune_skipped_reason"])
            # 將舊健康備份 mtime 調舊，模擬已超過保留天數
            old_ts = time.time() - 30 * 86400.0
            os.utime(healthy["path"], (old_ts, old_ts))

            # 清空所有核心資料觸發異常
            with store._connect() as conn:
                conn.execute("DELETE FROM user_bindings")

            # 模擬 .backup_prune_hold.json 寫入失敗 (OSError)
            orig_replace = os.replace

            def _fail_hold_replace(src, dst):
                if str(dst).endswith(SubscriptionStore._PRUNE_HOLD_FILENAME):
                    raise OSError("read-only backup dir")
                return orig_replace(src, dst)

            with patch("storage.os.replace", side_effect=_fail_hold_replace):
                anomalous = store.create_hot_backup(prefix="daily", retention_days=7)

            self.assertIsNotNone(anomalous["prune_skipped_reason"])
            self.assertFalse((bdir / SubscriptionStore._PRUNE_HOLD_FILENAME).exists())
            # SQLite bot_meta 備援已持久化保護鎖
            self.assertTrue(anomalous["prune_hold_persisted"])
            self.assertIsNotNone(store.is_backup_prune_held())

            # 模擬 daily_db_backup_loop 走近期 daily 備份捷徑（SHA-256 驗證通過）
            fake = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            fake.store = store
            fake._db_backup_lock = asyncio.Lock()
            gcs_prune_called = []

            async def _fake_run_db(fn, *args, **kwargs):
                return fn(*args, **kwargs)

            async def _fake_retry_pending():
                return (0, 0)

            async def _fake_prune_gcs(*, retention_days: int):
                gcs_prune_called.append(retention_days)
                return (0, None)

            fake._run_db = _fake_run_db
            fake._retry_pending_gcs_uploads = _fake_retry_pending
            fake._prune_gcs_backups = _fake_prune_gcs
            fake.run_db_backup = AsyncMock()
            fake._record_backup_health = AsyncMock()

            with patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket"):
                await getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "coro", getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop))(fake)

            # 舊健康備份未被本機清理，且未呼叫 GCS 清理
            self.assertTrue(Path(healthy["path"]).exists())
            self.assertEqual(gcs_prune_called, [])

            # 即使 SQLite 備援與檔案保護鎖都遺失（例如雙重寫入失敗後重啟），近期異常備份因不符健康基準仍不得觸發捷徑清理
            store._clear_db_backup_prune_hold()
            restarted_store = SubscriptionStore(Path(td) / "test.db", backup_dir=bdir, auto_restore_on_startup=False)
            self.assertIsNone(restarted_store.is_backup_prune_held())
            fake.store = restarted_store
            with patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket"):
                await getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "coro", getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop))(fake)

            self.assertTrue(Path(healthy["path"]).exists())
            self.assertEqual(gcs_prune_called, [])

    def test_format_restart_marker_distinguishes_restore_rollback(self) -> None:
        """restore_rollback 標記應顯示為還原失敗回滾，而非誤報還原成功。"""
        label = bot_mod.ACGNStockBot._format_restart_marker(
            {"reason": "restore_rollback", "backup_file": "daily_20261219_000000_000_abcd1234.db.gz"}
        )
        self.assertIn("回滾", label)
        self.assertIn("daily_20261219_000000_000_abcd1234.db.gz", label)
        self.assertNotIn("還原重啟", label)



    async def test_daily_shortcut_fails_closed_when_healthy_baseline_missing_or_corrupt(self) -> None:
        """保護鎖雙重寫入失敗並重啟後，若健康基準檔不存在或 JSON 損毀，每日捷徑必須 fail-closed 禁止清理。"""
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            store = SubscriptionStore(Path(td) / "test.db", backup_dir=bdir, auto_restore_on_startup=False)
            for i in range(10):
                store.bind_account(2000 + i, f"acgn_u_{i}", f"Player{i}")
            healthy = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(healthy["prune_skipped_reason"])
            old_ts = time.time() - 30 * 86400.0
            os.utime(healthy["path"], (old_ts, old_ts))

            # 清空核心資料觸發異常，並同時模擬檔案保護鎖與 SQLite bot_meta 備援皆寫入失敗
            with store._connect() as conn:
                conn.execute("DELETE FROM user_bindings")

            orig_replace = os.replace

            def _fail_hold_replace(src, dst):
                if str(dst).endswith(SubscriptionStore._PRUNE_HOLD_FILENAME):
                    raise OSError("disk read-only")
                return orig_replace(src, dst)

            with patch("storage.os.replace", side_effect=_fail_hold_replace), patch.object(
                store, "_set_db_backup_prune_hold", return_value=False
            ):
                anomalous = store.create_hot_backup(prefix="daily", retention_days=7)

            self.assertIsNotNone(anomalous["prune_skipped_reason"])
            self.assertFalse(anomalous["prune_hold_persisted"])
            self.assertFalse((bdir / SubscriptionStore._PRUNE_HOLD_FILENAME).exists())

            # 模擬程序重啟（記憶體保護鎖歸零）
            restarted_store = SubscriptionStore(Path(td) / "test.db", backup_dir=bdir, auto_restore_on_startup=False)
            self.assertIsNone(restarted_store.is_backup_prune_held())

            fake = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            fake.store = restarted_store
            fake._db_backup_lock = asyncio.Lock()
            gcs_prune_called = []

            async def _fake_run_db(fn, *args, **kwargs):
                return fn(*args, **kwargs)

            async def _fake_retry_pending():
                return (0, 0)

            async def _fake_prune_gcs(*, retention_days: int):
                gcs_prune_called.append(retention_days)
                return (0, None)

            fake._run_db = _fake_run_db
            fake._retry_pending_gcs_uploads = _fake_retry_pending
            fake._prune_gcs_backups = _fake_prune_gcs
            fake.run_db_backup = AsyncMock()
            fake._record_backup_health = AsyncMock()

            baseline_path = bdir / SubscriptionStore._HEALTHY_BASELINE_FILENAME
            self.assertTrue(baseline_path.exists())

            # 情境 A：健康基準檔遺失
            baseline_path.unlink()
            ok_missing, reason_missing = restarted_store.is_recent_backup_healthy_for_prune(anomalous["filename"])
            self.assertFalse(ok_missing)
            self.assertIn("missing_or_corrupt_healthy_baseline", reason_missing or "")
            with patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket"):
                await getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "coro", getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop))(fake)
            self.assertTrue(Path(healthy["path"]).exists())
            self.assertEqual(gcs_prune_called, [])

            # 情境 B：健康基準檔 JSON 損毀
            baseline_path.write_text("{corrupt_json", encoding="utf-8")
            ok_corrupt, reason_corrupt = restarted_store.is_recent_backup_healthy_for_prune(anomalous["filename"])
            self.assertFalse(ok_corrupt)
            self.assertIn("missing_or_corrupt_healthy_baseline", reason_corrupt or "")
            with patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket"):
                await getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "coro", getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop))(fake)
            self.assertTrue(Path(healthy["path"]).exists())
            self.assertEqual(gcs_prune_called, [])


    async def test_sqlite_prune_hold_read_error_fails_closed_with_valid_healthy_baseline(self) -> None:
        """健康基準有效且匹配每日備份、保護鎖僅存於 SQLite 且重啟後讀取失敗時，本機與 GCS 清理皆必須 fail-closed。"""
        import sqlite3

        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            store = SubscriptionStore(Path(td) / "test.db", backup_dir=bdir, auto_restore_on_startup=False)
            for i in range(10):
                store.bind_account(3000 + i, f"acgn_u_{i}", f"Player{i}")

            # 建立一份近期健康每日備份（健康基準指向這份 daily），並放一份過期舊備份供驗證未被清理
            healthy = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(healthy["prune_skipped_reason"])
            old_ts = time.time() - 30 * 86400.0
            expired_path = bdir / "daily_20250101_000000_000_old00001.db.gz"
            expired_path.write_bytes(Path(healthy["path"]).read_bytes())
            os.utime(expired_path, (old_ts, old_ts))

            # 清空核心資料並以 manual 備份觸發異常，且 .backup_prune_hold.json 寫入失敗，只成功寫入 SQLite bot_meta
            with store._connect() as conn:
                conn.execute("DELETE FROM user_bindings")

            orig_replace = os.replace

            def _fail_hold_replace(src, dst):
                if str(dst).endswith(SubscriptionStore._PRUNE_HOLD_FILENAME):
                    raise OSError("read-only backup dir")
                return orig_replace(src, dst)

            with patch("storage.os.replace", side_effect=_fail_hold_replace):
                anomalous = store.create_hot_backup(prefix="manual", retention_days=7)

            self.assertIsNotNone(anomalous["prune_skipped_reason"])
            self.assertTrue(anomalous["prune_hold_persisted"])
            self.assertFalse((bdir / SubscriptionStore._PRUNE_HOLD_FILENAME).exists())

            # 模擬程序重啟（記憶體保護鎖歸零），且健康基準檔仍完整指向近期健康每日備份
            restarted_store = SubscriptionStore(Path(td) / "test.db", backup_dir=bdir, auto_restore_on_startup=False)
            baseline = restarted_store._read_backup_healthy_baseline(bdir)
            self.assertIsNotNone(baseline)
            self.assertEqual(baseline["filename"], healthy["filename"])

            # 模擬 SQLite 讀取保護鎖時發生錯誤（例如 database is locked）
            with patch.object(restarted_store, "get_meta", side_effect=sqlite3.OperationalError("database is locked")):
                hold = restarted_store.is_backup_prune_held()
                self.assertIsNotNone(hold)
                self.assertEqual(hold.get("reason"), "db_prune_hold_read_error")
                self.assertTrue(hold.get("read_error"))

                ok, skip_reason = restarted_store.is_recent_backup_healthy_for_prune(healthy["filename"])
                self.assertFalse(ok)
                self.assertEqual(skip_reason, "db_prune_hold_read_error")

                # 直接呼叫本機過期清理也必須 fail-closed
                pruned = restarted_store.prune_expired_backups(retention_days=7)
                self.assertEqual(pruned, [])
                self.assertTrue(expired_path.exists())

                # 每日排程走近期每日備份捷徑（SHA-256 正常且健康基準匹配），本機與 GCS 清理皆須略過
                fake = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
                fake.store = restarted_store
                fake._db_backup_lock = asyncio.Lock()
                gcs_prune_called = []

                async def _fake_run_db(fn, *args, **kwargs):
                    return fn(*args, **kwargs)

                async def _fake_retry_pending():
                    return (0, 0)

                async def _fake_prune_gcs(*, retention_days: int):
                    gcs_prune_called.append(retention_days)
                    return (0, None)

                fake._run_db = _fake_run_db
                fake._retry_pending_gcs_uploads = _fake_retry_pending
                fake._prune_gcs_backups = _fake_prune_gcs
                fake.run_db_backup = AsyncMock()
                fake._record_backup_health = AsyncMock()

                with patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket"):
                    await getattr(
                        bot_mod.ACGNStockBot.daily_db_backup_loop,
                        "coro",
                        getattr(bot_mod.ACGNStockBot.daily_db_backup_loop, "fn", bot_mod.ACGNStockBot.daily_db_backup_loop),
                    )(fake)

                self.assertTrue(expired_path.exists())
                self.assertEqual(gcs_prune_called, [])

                # 直接呼叫 _prune_gcs_backups 也必須因保護鎖讀取失敗而略過，不觸發任何 gcloud 呼叫
                with patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://test-bucket"), patch.object(
                    bot_mod, "GCS_BACKUP_PRUNE_ENABLED", True
                ), patch.object(
                    bot_mod.ACGNStockBot, "_run_gcloud_subprocess", new_callable=AsyncMock
                ) as mock_gcloud:
                    gcs_count, gcs_err = await bot_mod.ACGNStockBot._prune_gcs_backups(fake, retention_days=7)
                self.assertEqual(gcs_count, 0)
                self.assertIsNone(gcs_err)
                mock_gcloud.assert_not_awaited()

    async def test_detect_shutdown_reason_sigterm_on_linux_no_nameerror(self):
        class _DummyShutdownBot:
            _shutdown_signal_name = "SIGTERM"

            def _read_restart_reason_marker(self, *, consume: bool = False):
                return None

        class _FakeProc:
            async def communicate(self):
                return (
                    b"ActiveState=inactive\nActiveState=inactive\nActiveState=inactive\n",
                    b"",
                )

            def kill(self):
                return None

            async def wait(self):
                return 0

        mock_exec = AsyncMock(return_value=_FakeProc())
        with patch.object(bot_mod.sys, "platform", "linux"), patch.object(
            bot_mod.asyncio,
            "create_subprocess_exec",
            new=mock_exec,
        ):
            reason = await bot_mod.ACGNStockBot._detect_shutdown_reason(_DummyShutdownBot())

        mock_exec.assert_awaited_once()
        self.assertEqual(reason, "手動重啟或 systemd 服務停止（SIGTERM）")

if __name__ == "__main__":
    unittest.main()
