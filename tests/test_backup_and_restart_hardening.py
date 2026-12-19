import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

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


if __name__ == "__main__":
    unittest.main()
