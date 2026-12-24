"""維運生命週期 Mixin：系統狀態通知、重啟／啟動診斷、SQLite 熱備份與 GCS 異地同步。

Phase 6B 自 ``bot.py`` 抽出（27 個方法），採 ``install()`` 動態讀取設定值，
確保零執行期反向匯入 ``bot`` 並完全相容既有測試對 ``bot_mod`` 設定常數的 monkeypatch。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import sys
import time
from typing import TYPE_CHECKING, Any, Callable

import discord
from discord.ext import tasks

from acgnbot import config as _config
from acgnbot.config import DB_BACKUP_INTERVAL_HOURS
from acgnbot.formatting import (
    _build_push_content,
    build_allowed_mentions,
    _fmt_uptime,
    _set_timed_footer,
    format_mentions,
)
from acgnbot.logsetup import log
from storage import SubscriptionStore

if TYPE_CHECKING:
    from typing import Protocol

    from acgnbot.protocols import BotHost

    class _OperationalLifecycleHost(BotHost, Protocol):
        """OperationalLifecycleMixin 靜態型別主機契約（BotHost + Mixin 內部方法）。"""

        @staticmethod
        def _read_linux_boot_id() -> str: ...
        @staticmethod
        def _read_git_short_sha() -> str: ...
        @staticmethod
        def _format_restart_marker(marker: dict[str, Any]) -> str: ...
        def _read_restart_reason_marker(
            self, *, consume: bool = False, max_age_sec: float = 180.0
        ) -> dict[str, Any] | None: ...
        def _resolve_startup_restart_reason(
            self,
            *,
            curr_boot_id: str,
            curr_sha: str,
            marker: dict[str, Any] | None,
        ) -> str: ...
        @staticmethod
        async def _run_gcloud_subprocess(
            *args: str, timeout: float = 60.0
        ) -> tuple[int, str, str]: ...
        async def _sync_backup_to_gcs(
            self, gz_path: str, sha_path: str
        ) -> tuple[bool, str | None]: ...
        async def _prune_gcs_backups(
            self,
            *,
            retention_days: int | None = None,
            non_daily_max_days: int = SubscriptionStore.NON_DAILY_BACKUP_MAX_DAYS,
        ) -> tuple[int, str | None]: ...
        async def _record_backup_health(
            self,
            *,
            ok: bool,
            detail: str = "",
            scope: str = "all",
            gcs_synced: bool = False,
        ) -> None: ...
        async def _handle_corrupt_gcs_queue(
            self, corrupt_entries: list[dict[str, Any]]
        ) -> None: ...
        async def _load_pending_gcs_uploads(self) -> list[dict[str, Any]]: ...
        async def _get_pending_gcs_upload_filenames(self) -> set[str]: ...
        async def _enqueue_pending_gcs_upload(
            self,
            *,
            filename: str,
            gz_path: str,
            sha256_path: str,
            prefix: str = "daily",
        ) -> bool: ...
        async def _remove_pending_gcs_upload(self, filename: str) -> bool: ...
        async def _retry_pending_gcs_uploads(self) -> tuple[int, int]: ...

_get_gcs_backup_bucket: Callable[[], str] = lambda: _config.GCS_BACKUP_BUCKET
_get_gcs_backup_prune_enabled: Callable[[], bool] = lambda: _config.GCS_BACKUP_PRUNE_ENABLED
_get_db_backup_retention_days: Callable[[], int] = lambda: _config.DB_BACKUP_RETENTION_DAYS
_get_db_backup_interval_hours: Callable[[], int] = lambda: _config.DB_BACKUP_INTERVAL_HOURS


def install(
    *,
    get_gcs_backup_bucket: Callable[[], str] | None = None,
    get_gcs_backup_prune_enabled: Callable[[], bool] | None = None,
    get_db_backup_retention_days: Callable[[], int] | None = None,
    get_db_backup_interval_hours: Callable[[], int] | None = None,
) -> None:
    """注入動態設定讀取器，使執行期與單元測試對 bot.py 常數的覆寫即時生效。"""
    global _get_gcs_backup_bucket, _get_gcs_backup_prune_enabled
    global _get_db_backup_retention_days, _get_db_backup_interval_hours
    if get_gcs_backup_bucket is not None:
        _get_gcs_backup_bucket = get_gcs_backup_bucket
    if get_gcs_backup_prune_enabled is not None:
        _get_gcs_backup_prune_enabled = get_gcs_backup_prune_enabled
    if get_db_backup_retention_days is not None:
        _get_db_backup_retention_days = get_db_backup_retention_days
    if get_db_backup_interval_hours is not None:
        _get_db_backup_interval_hours = get_db_backup_interval_hours


class OperationalLifecycleMixin:
    """ACGNStockBot 系統通知、啟動／重啟診斷、SQLite 熱備份與健康狀態 Mixin。"""

    # ---------- 系統斷線／重啟通知（可於 /status 一鍵開關） ----------
    def get_system_notify_config(self: _OperationalLifecycleHost) -> dict | None:
        raw = self.store.get_meta("system_status_notify")
        if raw:
            try:
                cfg = json.loads(raw)
                if isinstance(cfg, dict):
                    if cfg.get("disabled"):
                        return None
                    if int(cfg.get("channel_id") or 0) > 0:
                        return {
                            "channel_id": int(cfg["channel_id"]),
                            "user_id": int(cfg.get("user_id") or 0),
                        }
            except Exception:
                pass
        env_ch = (os.getenv("SYSTEM_NOTIFY_CHANNEL_ID") or "").strip()
        if env_ch.isdigit():
            return {"channel_id": int(env_ch), "user_id": 0}
        return None

    def set_system_notify_config(self: _OperationalLifecycleHost, channel_id: int | None, user_id: int | None = None) -> None:
        if not channel_id:
            # 明確寫入 disabled 標記，避免關閉後又退回 .env 的 SYSTEM_NOTIFY_CHANNEL_ID
            self.store.set_meta(
                "system_status_notify",
                json.dumps({"disabled": True}, separators=(",", ":")),
            )
        else:
            self.store.set_meta(
                "system_status_notify",
                json.dumps(
                    {"channel_id": int(channel_id), "user_id": int(user_id or 0)},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            )

    async def _send_system_status_notice(
        self: _OperationalLifecycleHost,
        embed: discord.Embed,
        timeout: float = 8.0,
        *,
        ddp_recovery_expected_gen: int | None = None,
    ) -> bool:
        """發送系統監控狀態通知，成功送出時回傳 True，未設定、頻道無效或發送失敗時回傳 False。"""
        cfg = await self._run_db(self.get_system_notify_config)
        if not cfg:
            return False
        if ddp_recovery_expected_gen is not None and not self._is_ddp_recovery_valid(
            ddp_recovery_expected_gen
        ):
            return False
        ch_id = cfg["channel_id"]
        uid = cfg.get("user_id") or 0
        mentions = format_mentions([uid]) if uid else None
        try:
            channel = self.get_channel(ch_id) or await asyncio.wait_for(
                self.fetch_channel(ch_id), timeout=timeout
            )
            if ddp_recovery_expected_gen is not None and not self._is_ddp_recovery_valid(
                ddp_recovery_expected_gen
            ):
                return False
            if not isinstance(channel, discord.abc.Messageable):
                log.warning("發送系統狀態通知至頻道 %s 失敗: 頻道不可發送訊息", ch_id)
                return False
            await asyncio.wait_for(
                channel.send(
                    content=_build_push_content(embed, mentions),
                    embed=embed,
                    allowed_mentions=build_allowed_mentions([uid] if uid else []),
                ),
                timeout=timeout,
            )
            return True
        except Exception as exc:
            log.warning("發送系統狀態通知至頻道 %s 失敗: %s", ch_id, exc)
            return False

    @staticmethod
    def _read_linux_boot_id() -> str:
        """讀取 Linux 核心 boot_id（非 Linux 環境安全回傳空字串）。"""
        boot_path = "/proc/sys/kernel/random/boot_id"
        try:
            if os.path.isfile(boot_path):
                with open(boot_path, encoding="utf-8", errors="replace") as fh:
                    return fh.read().strip()
        except OSError:
            pass
        return ""

    @staticmethod
    def _read_git_short_sha() -> str:
        """以純檔案讀取取得目前儲存庫 HEAD 短 SHA（免啟動子行程）。"""
        try:
            head_file = os.path.join(".git", "HEAD")
            if not os.path.isfile(head_file):
                return ""
            with open(head_file, encoding="utf-8", errors="replace") as fh:
                head_txt = fh.read().strip()
            if head_txt.startswith("ref:"):
                ref_rel = head_txt.split(":", 1)[1].strip()
                ref_file = os.path.join(".git", ref_rel)
                if os.path.isfile(ref_file):
                    with open(ref_file, encoding="utf-8", errors="replace") as rfh:
                        return rfh.read().strip()[:7]
                packed = os.path.join(".git", "packed-refs")
                if os.path.isfile(packed):
                    with open(packed, encoding="utf-8", errors="replace") as pfh:
                        for line in pfh:
                            line = line.strip()
                            if line.startswith("#") or " " not in line:
                                continue
                            sha, rname = line.split(" ", 1)
                            if rname.strip() == ref_rel:
                                return sha.strip()[:7]
                return ""
            if len(head_txt) >= 7:
                return head_txt[:7]
        except OSError:
            pass
        return ""

    @staticmethod
    def _format_restart_marker(marker: dict[str, Any]) -> str:
        reason = str(marker.get("reason") or "").strip().lower()
        sha = str(marker.get("sha") or "").strip()[:7]
        bfile = str(marker.get("backup_file") or "").strip()
        detail = str(marker.get("detail") or "").strip()[:120]
        if reason == "auto_deploy":
            return f"自動部署更新（deploy.yml，提交 `{sha}`）" if sha else "自動部署更新（deploy.yml）"
        if reason == "deploy_rollback":
            return f"自動部署失敗回滾（deploy.yml，回退至 `{sha}`）" if sha else "自動部署失敗回滾（deploy.yml）"
        if reason == "db_restore":
            return f"資料庫還原重啟（db-restore.yml，備份 `{bfile}`）" if bfile else "資料庫還原重啟（db-restore.yml）"
        if reason == "restore_rollback":
            return f"資料庫還原失敗回滾（db-restore.yml，備份 `{bfile}`）" if bfile else "資料庫還原失敗回滾（db-restore.yml）"
        if detail:
            return detail
        return f"外部維護作業（{reason}）" if reason else ""

    def _read_restart_reason_marker(self: _OperationalLifecycleHost, *, consume: bool = False, max_age_sec: float = 180.0) -> dict[str, Any] | None:
        """讀取部署或還原工作流程寫入的短時效重啟原因標記檔。"""
        mpath = str(getattr(self, "_restart_marker_path", ".restart_reason.json") or ".restart_reason.json")
        if not os.path.isfile(mpath):
            return None
        try:
            with open(mpath, encoding="utf-8") as fh:
                raw = json.load(fh)
        except Exception:
            if consume:
                try:
                    os.unlink(mpath)
                except OSError:
                    pass
            return None
        if consume:
            try:
                os.unlink(mpath)
            except OSError:
                pass
        if not isinstance(raw, dict):
            return None
        raw_ts = raw.get("ts")
        if raw_ts is None or raw_ts == "":
            ts = 0.0
        elif isinstance(raw_ts, bool):
            return None
        else:
            try:
                ts = float(raw_ts)
            except (TypeError, ValueError):
                return None
            if not math.isfinite(ts) or ts < 0.0:
                return None
        if ts > 0.0 and (time.time() - ts) > max_age_sec:
            return None
        return raw

    async def _detect_shutdown_reason(self: _OperationalLifecycleHost) -> str:
        """於優雅關機當下快速判定觸發原因（標記檔 → systemd 整機重開機／安全更新 → 訊號類型）。"""
        marker = self._read_restart_reason_marker(consume=False)
        if marker:
            label = self._format_restart_marker(marker)
            if label:
                return label

        if sys.platform.startswith("linux"):
            try:
                proc = await asyncio.create_subprocess_exec(
                    "systemctl",
                    "show",
                    "-p",
                    "ActiveState",
                    "reboot.target",
                    "poweroff.target",
                    "halt.target",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=0.35)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                    stdout_b = b""
                states = [
                    line.split("=", 1)[1].strip().lower()
                    for line in (stdout_b or b"").decode("utf-8", errors="replace").splitlines()
                    if line.startswith("ActiveState=")
                ]
                reboot_state = states[0] if len(states) > 0 else ""
                poweroff_state = states[1] if len(states) > 1 else ""
                halt_state = states[2] if len(states) > 2 else ""
                if reboot_state in ("activating", "active"):
                    if os.path.exists("/var/run/reboot-required"):
                        pkgs: list[str] = []
                        pkgs_p = "/var/run/reboot-required.pkgs"
                        if os.path.isfile(pkgs_p):
                            try:
                                with open(pkgs_p, encoding="utf-8", errors="replace") as pfh:
                                    pkgs = [ln.strip() for ln in pfh if ln.strip()][:3]
                            except OSError:
                                pkgs = []
                        if pkgs:
                            return f"系統安全更新自動重開機（unattended-upgrades：`{', '.join(pkgs)}`）"
                        return "系統安全更新自動重開機（unattended-upgrades）"
                    return "VM 主機重新開機（System Reboot）"
                if poweroff_state in ("activating", "active") or halt_state in ("activating", "active"):
                    return "VM 主機關機（System Poweroff）"
            except Exception:
                pass

        if getattr(self, "_shutdown_signal_name", "") == "SIGTERM":
            return "手動重啟或 systemd 服務停止（SIGTERM）"
        return "手動中斷或程式關閉（SIGINT / Close）"

    def _resolve_startup_restart_reason(
        self: _OperationalLifecycleHost,
        *,
        curr_boot_id: str,
        curr_sha: str,
        marker: dict[str, Any] | None,
    ) -> str:
        """於啟動完成時綜合標記檔、Linux boot_id、Git SHA 與上次關機狀態判定重啟來源。"""
        prev_boot = str(self._prev_boot_id or "").strip()
        prev_sha = str(self._prev_git_sha or "").strip()
        prev_clean = str(self._prev_shutdown_clean or "").strip()
        prev_reason = str(self._prev_shutdown_reason or "").strip()

        if marker:
            reason_code = str(marker.get("reason") or "").strip().lower()
            if reason_code == "auto_deploy" and prev_sha and curr_sha and prev_sha != curr_sha:
                return f"自動部署更新（`{prev_sha}` → `{curr_sha}`）"
            label = self._format_restart_marker(marker)
            if label:
                return label

        if prev_boot and curr_boot_id and prev_boot != curr_boot_id:
            if "安全更新" in prev_reason or "unattended-upgrades" in prev_reason:
                return "VM 整機重開機（系統安全更新）"
            if prev_clean == "1":
                return "VM 整機重開機（System Reboot）"
            return "⚠️ VM 異常重開機（未經優雅關機，可能為主機重啟或異常中斷）"

        if prev_sha and curr_sha and prev_sha != curr_sha:
            return f"程式碼版本更新重啟（`{prev_sha}` → `{curr_sha}`）"

        if self._prev_alive_ts_raw and prev_clean != "1":
            return "⚠️ 異常中斷後自動拉起（未經優雅關機，可能為 OOM / SIGKILL / 閃退）"

        if prev_reason:
            return prev_reason
        if not self._prev_alive_ts_raw:
            return "首次啟動"
        return "服務正常重啟（systemctl restart）"

    async def _notify_startup_ready(self: _OperationalLifecycleHost) -> None:
        await self.wait_until_ready()
        await asyncio.sleep(2.0)
        now = time.time()
        last_alive_raw = self._prev_alive_ts_raw
        curr_boot_id = self._read_linux_boot_id()
        curr_sha = self._read_git_short_sha()
        marker = self._read_restart_reason_marker(consume=True)
        restart_reason = self._resolve_startup_restart_reason(
            curr_boot_id=curr_boot_id,
            curr_sha=curr_sha,
            marker=marker,
        )
        await self._run_db(
            self.store.set_meta_many,
            {
                "last_alive_ts": str(int(now)),
                "last_boot_id": curr_boot_id,
                "last_git_sha": curr_sha,
                "last_shutdown_clean": "0",
                "last_shutdown_reason": "",
            },
        )
        sys_notify_cfg = await self._run_db(self.get_system_notify_config)

        # 資料庫自動還原屬於高嚴重度警報：無論是否設定系統通知頻道，都必須私訊 Bot 擁有者
        restore_info = self.store.last_restore_info
        if isinstance(restore_info, dict) and "backup_name" in restore_info and restore_info["backup_name"]:
            r_embed = discord.Embed(
                title="⚠️ [系統警報] 啟動時偵測到資料庫異常並已自動還原",
                color=discord.Color.orange(),
                description="Bot 啟動前檢查到 SQLite 主資料庫異常，已自動隔離損毀檔案並從最新驗證通過的熱備份還原。",
            )
            r_embed.add_field(name="還原來源備份", value=f"`{restore_info['backup_name']}`", inline=False)
            if restore_info.get("backup_age_sec") is not None:
                try:
                    age_txt = _fmt_uptime(float(restore_info["backup_age_sec"]))
                    r_embed.add_field(name="備份年齡（潛在資料回溯窗口）", value=f"約 `{age_txt}`", inline=True)
                except Exception:
                    pass
            r_reason = str(restore_info["reason"])[:200] if "reason" in restore_info and restore_info["reason"] else ""
            r_qdir = str(restore_info["quarantine_dir"]) if "quarantine_dir" in restore_info and restore_info["quarantine_dir"] else ""
            r_embed.add_field(name="觸發原因", value=f"`{r_reason}`", inline=False)
            r_embed.add_field(name="隔離目錄", value=f"`{r_qdir}`", inline=False)
            _set_timed_footer(r_embed, "ACGN Stock Bot 資料庫防護")
            if sys_notify_cfg:
                await self._send_system_status_notice(r_embed)
            await self._notify_owners_dm(r_embed)

        if not sys_notify_cfg:
            return

        downtime_txt = "首次啟動（尚無上次運行紀錄）"
        if last_alive_raw:
            try:
                prev_ts = float(last_alive_raw)
                gap = max(0.0, now - prev_ts)
                downtime_txt = f"約 `{_fmt_uptime(gap)}`（上次心跳 <t:{int(prev_ts)}:T>）"
            except Exception:
                pass

        embed = discord.Embed(
            title="🚀 [系統通知] Bot 已啟動／重啟完成",
            color=discord.Color.green(),
            description="服務已恢復上線，常駐 DDP 即時推播與斷線期間通知補回檢查已自動啟動。",
        )
        embed.add_field(name="重啟來源", value=restart_reason, inline=False)
        embed.add_field(name="推估離線時間", value=downtime_txt, inline=True)
        embed.add_field(name="常駐訂閱數", value=f"`{len(self.realtime._desired_subs)}` 項", inline=True)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        await self._send_system_status_notice(embed)

    async def _notify_owners_dm(self: _OperationalLifecycleHost, embed: discord.Embed) -> None:
        """嘗試以私訊通知所有 Bot 擁有者（僅用於高嚴重度系統警報，例如啟動自動還原或備份連續失敗）。"""
        owner_ids: set[int] = set(self._get_env_owner_ids())
        cached_owners = self._owner_ids
        if cached_owners is None:
            try:
                await self.is_bot_owner(0)
            except Exception:
                pass
            cached_owners = self._owner_ids
        if cached_owners:
            owner_ids.update(cached_owners)
        for oid in sorted(owner_ids):
            try:
                user = self.get_user(oid) or await self.fetch_user(oid)
                if user is not None:
                    await user.send(embed=embed)
            except Exception as exc:
                log.warning("私訊通知 Bot 擁有者 %s 失敗: %s", oid, exc)

    def _get_db_backup_lock(self: _OperationalLifecycleHost) -> asyncio.Lock:
        if self._db_backup_lock is None:
            self._db_backup_lock = asyncio.Lock()
        return self._db_backup_lock

    @staticmethod
    async def _run_gcloud_subprocess(*args: str, timeout: float = 60.0) -> tuple[int, str, str]:
        """執行 gcloud 子行程；若逾時或取消必先 kill 並 wait 回收，避免孤兒行程殘留。"""
        proc = await asyncio.create_subprocess_exec(
            "gcloud",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                await proc.wait()
            except Exception:
                pass
            raise
        return (
            int(proc.returncode or 0),
            (stdout_b or b"").decode("utf-8", errors="replace"),
            (stderr_b or b"").decode("utf-8", errors="replace"),
        )

    async def _sync_backup_to_gcs(self: _OperationalLifecycleHost, gz_path: str, sha_path: str) -> tuple[bool, str | None]:
        """若設定 _get_gcs_backup_bucket()，先傳 .db.gz 再傳 .sha256（以 .sha256 作為完整上傳完成標記）。"""
        bucket = str(_get_gcs_backup_bucket() or "").strip().rstrip("/")
        if not bucket:
            return (False, None)
        dest = f"{bucket}/" if bucket.startswith("gs://") else f"gs://{bucket}/"
        try:
            rc_gz, _, err_gz = await self._run_gcloud_subprocess("storage", "cp", gz_path, dest, timeout=60.0)
            if rc_gz != 0:
                return (False, err_gz.strip()[:300] or f"exit code {rc_gz}")
            rc_sha, _, err_sha = await self._run_gcloud_subprocess("storage", "cp", sha_path, dest, timeout=60.0)
            if rc_sha != 0:
                return (False, err_sha.strip()[:300] or f"sha256 cp exit code {rc_sha}")
            return (True, None)
        except FileNotFoundError:
            return (False, "gcloud CLI 未安裝")
        except asyncio.TimeoutError:
            return (False, "gcloud storage cp 超時 (60s)")
        except Exception as exc:
            return (False, str(exc)[:300])

    async def _prune_gcs_backups(
        self: _OperationalLifecycleHost,
        *,
        retention_days: int | None = None,
        non_daily_max_days: int = SubscriptionStore.NON_DAILY_BACKUP_MAX_DAYS,
    ) -> tuple[int, str | None]:
        """若設定 GCS_BACKUP_BUCKET 且啟用 GCS_BACKUP_PRUNE_ENABLED，依保留期限清理過期遠端副本。"""
        if retention_days is None:
            retention_days = int(_get_db_backup_retention_days())
        bucket = str(_get_gcs_backup_bucket() or "").strip().rstrip("/")
        if not bucket or not _get_gcs_backup_prune_enabled():
            return (0, None)
        prune_hold = await self._run_db(self.store.is_backup_prune_held)
        if prune_hold is not None:
            log.warning("備份異常保護鎖生效中，跳過 GCS 過期備份清理: %s", prune_hold)
            return (0, None)
        dest = f"{bucket}/" if bucket.startswith("gs://") else f"gs://{bucket}/"
        try:
            rc_ls, out_ls, err_ls = await self._run_gcloud_subprocess(
                "storage",
                "ls",
                "--all-versions",
                dest,
                timeout=60.0,
            )
            if rc_ls != 0:
                return (0, err_ls.strip()[:300] or f"gcloud storage ls exit code {rc_ls}")
            uris = [
                line.strip()
                for line in out_ls.splitlines()
                if line.strip().startswith("gs://")
            ]
            expired_uris = SubscriptionStore.select_expired_remote_backups(
                uris,
                retention_days=retention_days,
                non_daily_max_days=non_daily_max_days,
            )
            if not expired_uris:
                return (0, None)
            deleted = 0
            for idx in range(0, len(expired_uris), 50):
                prune_hold_now = await self._run_db(self.store.is_backup_prune_held)
                if prune_hold_now is not None:
                    log.warning("備份異常保護鎖已於清理中途生效，立即中止剩餘 GCS 過期備份刪除: %s", prune_hold_now)
                    return (deleted, None)
                chunk = expired_uris[idx : idx + 50]
                rc_rm, _, err_rm = await self._run_gcloud_subprocess(
                    "storage",
                    "rm",
                    "--all-versions",
                    "--",
                    *chunk,
                    timeout=60.0,
                )
                if rc_rm != 0:
                    return (deleted, err_rm.strip()[:300] or f"gcloud storage rm exit code {rc_rm}")
                deleted += len(chunk)
            return (deleted, None)
        except FileNotFoundError:
            return (0, "gcloud CLI 未安裝")
        except asyncio.TimeoutError:
            return (0, "gcloud storage 過期清理超時 (60s)")
        except Exception as exc:
            return (0, str(exc)[:300])

    async def _record_backup_health(
        self: _OperationalLifecycleHost,
        *,
        ok: bool,
        detail: str = "",
        scope: str = "all",
        gcs_synced: bool = False,
    ) -> None:
        """記錄備份成功／連續失敗狀態（區分本機與 GCS 同步）；連續失敗達 2 次以上時每 12 小時私訊提醒擁有者。"""
        now = time.time()
        try:
            if ok:
                if scope == "local":
                    await self._run_db(
                        self.store.set_meta_many,
                        {"last_db_local_backup_ok_ts": str(int(now))},
                    )
                    return
                if scope == "gcs":
                    await self._run_db(
                        self.store.set_meta_many,
                        {
                            "last_db_gcs_sync_ok_ts": str(int(now)),
                            "last_db_backup_ok_ts": str(int(now)),
                            "db_backup_fail_streak": "0",
                        },
                    )
                    return
                updates_ok = {
                    "last_db_local_backup_ok_ts": str(int(now)),
                    "last_db_backup_ok_ts": str(int(now)),
                    "db_backup_fail_streak": "0",
                }
                if gcs_synced:
                    updates_ok["last_db_gcs_sync_ok_ts"] = str(int(now))
                await self._run_db(self.store.set_meta_many, updates_ok)
                return
            streak_raw = await self._run_db(self.store.get_meta, "db_backup_fail_streak")
            streak = int(streak_raw or "0") + 1
            last_alert_raw = await self._run_db(self.store.get_meta, "db_backup_fail_alert_ts")
            last_alert_ts = float(last_alert_raw or "0")
            updates = {"db_backup_fail_streak": str(streak)}
            should_alert = streak >= 2 and (now - last_alert_ts) >= 12 * 3600
            if should_alert:
                updates["db_backup_fail_alert_ts"] = str(int(now))
            await self._run_db(self.store.set_meta_many, updates)
            if should_alert:
                embed = discord.Embed(
                    title="⚠️ [系統警報] SQLite 備份／異地同步連續失敗",
                    color=discord.Color.orange(),
                    description=f"備份作業已連續失敗 `{streak}` 次，請檢查磁碟空間或 GCS 權限。",
                )
                if detail:
                    embed.add_field(name="最近錯誤", value=f"`{detail[:250]}`", inline=False)
                _set_timed_footer(embed, "ACGN Stock Bot 資料庫防護")
                await self._notify_owners_dm(embed)
        except Exception as exc:
            log.debug("更新備份健康狀態失敗: %s", exc)

    async def _handle_corrupt_gcs_queue(self: _OperationalLifecycleHost, corrupt_entries: list[dict[str, Any]]) -> None:
        """處理已隔離之損壞或缺欄位 GCS 佇列紀錄：記錄告警、更新健康度並私訊擁有者。"""
        if not corrupt_entries:
            return
        reasons = ", ".join(str(e.get("reason") or "unknown") for e in corrupt_entries[:3])
        log.warning("GCS 待補傳佇列偵測到 %d 筆損壞或缺欄位資料（已隔離至 pending_gcs_backup_uploads_corrupt）: %s", len(corrupt_entries), reasons)
        await self._record_backup_health(
            ok=False,
            detail=f"GCS 待補傳佇列損壞或缺欄位（已隔離 {len(corrupt_entries)} 筆）: {reasons}",
            scope="gcs",
        )
        corrupt_embed = discord.Embed(
            title="⚠️ [系統警報] GCS 待補傳佇列偵測到損壞資料（已隔離）",
            color=discord.Color.orange(),
            description=f"系統讀取 GCS 待補傳佇列時發現 `{len(corrupt_entries)}` 筆損壞或缺少必要欄位的紀錄，已隔離保存於 `pending_gcs_backup_uploads_corrupt`，請人工確認異地備份狀態。",
        )
        corrupt_embed.add_field(name="異常摘要", value=f"`{reasons[:250]}`", inline=False)
        _set_timed_footer(corrupt_embed, "ACGN Stock Bot 資料庫防護")
        await self._notify_owners_dm(corrupt_embed)

    async def _load_pending_gcs_uploads(self: _OperationalLifecycleHost) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        corrupt: list[dict[str, Any]] = []
        try:
            items, corrupt = await self._run_db(self.store.load_pending_gcs_uploads)
        except Exception as exc:
            log.warning("讀取 SQLite GCS 待補傳佇列失敗，將僅讀取檔案系統備援清單: %s", exc)
        if corrupt:
            await self._handle_corrupt_gcs_queue(corrupt)
        fb_items, fb_corrupt = await asyncio.to_thread(self.store.load_pending_gcs_fallback)
        if fb_corrupt:
            await self._handle_corrupt_gcs_queue(fb_corrupt)
        if fb_items:
            seen = {str(it.get("filename") or "") for it in items}
            for fb in fb_items:
                fn = str(fb.get("filename") or "")
                if fn and fn not in seen:
                    items.append(fb)
                    seen.add(fn)
        return items

    async def _get_pending_gcs_upload_filenames(self: _OperationalLifecycleHost) -> set[str]:
        items = await self._load_pending_gcs_uploads()
        return {str(it.get("filename") or "") for it in items if it.get("filename")}

    async def _save_pending_gcs_uploads(self: _OperationalLifecycleHost, items: list[dict[str, Any]]) -> None:
        if len(items) > 50:
            log.warning("GCS 待補傳佇列已累積 %d 份備份，請儘速檢查異地備份連線或權限", len(items))
        await self._run_db(
            self.store.set_meta_many,
            {"pending_gcs_backup_uploads": json.dumps(items, ensure_ascii=False, separators=(",", ":"))},
        )

    async def _enqueue_pending_gcs_upload(
        self: _OperationalLifecycleHost,
        *,
        filename: str,
        gz_path: str,
        sha256_path: str,
        prefix: str = "daily",
    ) -> bool:
        try:
            count, corrupt = await self._run_db(
                self.store.enqueue_pending_gcs_upload,
                filename=filename,
                gz_path=gz_path,
                sha256_path=sha256_path,
                prefix=prefix,
            )
            if count > 50:
                log.warning("GCS 待補傳佇列已累積 %d 份備份，請儘速檢查異地備份連線或權限", count)
            if corrupt:
                await self._handle_corrupt_gcs_queue(corrupt)
            return True
        except Exception as exc:
            log.warning("寫入 GCS 待補傳佇列失敗 (%s): %s", filename, exc)
            await self._record_backup_health(
                ok=False,
                detail=f"寫入 GCS 待補傳佇列失敗 ({filename}): {exc}",
                scope="gcs",
            )
            err_embed = discord.Embed(
                title="⚠️ [系統警報] GCS 待補傳佇列寫入失敗",
                color=discord.Color.orange(),
                description="系統無法將異地備份任務寫入持久化待補傳佇列，若背景上傳中斷將無法自動補傳，請檢查 SQLite 狀態。",
            )
            err_embed.add_field(name="備份檔名", value=f"`{filename}`", inline=False)
            err_embed.add_field(name="錯誤訊息", value=f"`{str(exc)[:250]}`", inline=False)
            _set_timed_footer(err_embed, "ACGN Stock Bot 資料庫防護")
            await self._notify_owners_dm(err_embed)
            return False

    async def _remove_pending_gcs_upload(self: _OperationalLifecycleHost, filename: str) -> bool:
        db_removed = False
        try:
            db_removed, corrupt = await self._run_db(self.store.remove_pending_gcs_upload, filename)
            if corrupt:
                await self._handle_corrupt_gcs_queue(corrupt)
        except Exception as exc:
            log.warning("移除 GCS 待補傳項目失敗 (%s): %s", filename, exc)
            await self._record_backup_health(
                ok=False,
                detail=f"移除 GCS 待補傳項目失敗 ({filename}): {exc}",
                scope="gcs",
            )
        fb_removed, fb_corrupt = await asyncio.to_thread(self.store.remove_pending_gcs_fallback, filename)
        if fb_corrupt:
            await self._handle_corrupt_gcs_queue(fb_corrupt)
        return bool(db_removed or fb_removed)

    async def _retry_pending_gcs_uploads(self: _OperationalLifecycleHost) -> tuple[int, int]:
        """重試先前因關機中斷或暫時錯誤而未完成的 GCS 異地備份上傳（單項原子移除，不覆蓋並發新增）。"""
        if not str(_get_gcs_backup_bucket() or "").strip():
            return (0, 0)
        items = await self._load_pending_gcs_uploads()
        if not items:
            return (0, 0)
        succeeded = 0
        failed = 0
        for item in items:
            fname = str(item.get("filename") or "")
            gz_path = str(item.get("gz_path") or "")
            sha_path = str(item.get("sha256_path") or "")
            if not (os.path.isfile(gz_path) and os.path.isfile(sha_path)):
                failed += 1
                log.warning("GCS 待補傳備份本機檔案遺失，無法補傳：%s", fname)
                await self._run_db(self.store.record_missing_gcs_upload, item)
                await self._record_backup_health(
                    ok=False,
                    detail=f"GCS 待補傳備份本機檔案遺失: {fname}",
                    scope="gcs",
                )
                miss_embed = discord.Embed(
                    title="⚠️ [系統警報] GCS 待補傳備份的本機檔案已遺失",
                    color=discord.Color.orange(),
                    description="系統嘗試補傳未完成同步的 SQLite 備份至 GCS 時，發現本機備份或 `.sha256` 檔案已不存在，請人工確認異地備份完整性。",
                )
                miss_embed.add_field(name="遺失檔名", value=f"`{fname}`", inline=False)
                _set_timed_footer(miss_embed, "ACGN Stock Bot 資料庫防護")
                await self._notify_owners_dm(miss_embed)
                continue
            ok_s, err_s = await self._sync_backup_to_gcs(gz_path, sha_path)
            if ok_s:
                await self._remove_pending_gcs_upload(fname)
                succeeded += 1
                await self._record_backup_health(ok=True, scope="gcs")
                log.info("已完成 GCS 異地備份補傳：%s", fname)
            else:
                failed += 1
                err_msg = err_s or "unknown error"
                log.warning("GCS 異地備份補傳失敗 (%s): %s", fname, err_msg)
                await self._record_backup_health(
                    ok=False,
                    detail=f"GCS 補傳失敗 ({fname}): {err_msg}",
                    scope="gcs",
                )
        return (succeeded, failed)

    async def run_db_backup(
        self: _OperationalLifecycleHost,
        *,
        prefix: str = "daily",
        sync_gcs: bool = True,
        sync_gcs_in_background: bool = False,
    ) -> dict[str, Any]:
        """受並發鎖保護地執行 SQLite 線上熱備份，並視設定同步至 GCS 與清理過期遠端副本。"""
        async with self._get_db_backup_lock():
            protected_pending = await self._get_pending_gcs_upload_filenames()
            info = await asyncio.to_thread(
                self.store.create_hot_backup,
                prefix=prefix,
                retention_days=_get_db_backup_retention_days(),
                protected_filenames=protected_pending,
            )
            prune_skipped = info.get("prune_skipped_reason")
            if prune_skipped:
                warn_embed = discord.Embed(
                    title="⚠️ [系統警報] 新備份體積異常，已暫停自動清理舊備份",
                    color=discord.Color.orange(),
                    description="為防止異常或空資料庫覆蓋歷史健康備份，系統已保留既有本機與遠端備份，請人工確認。",
                )
                warn_embed.add_field(name="新備份檔名", value=f"`{info['filename']}`", inline=False)
                warn_embed.add_field(name="偵測原因", value=f"`{str(prune_skipped)[:250]}`", inline=False)
                _set_timed_footer(warn_embed, "ACGN Stock Bot 資料庫防護")
                await self._notify_owners_dm(warn_embed)

            gcs_enabled = bool(sync_gcs and str(_get_gcs_backup_bucket() or "").strip())
            gcs_synced = False
            gcs_sync_pending = False
            gcs_error: str | None = None
            gcs_pruned = 0
            gcs_prune_error: str | None = None
            gcs_queue_persisted = True
            gcs_fallback_persisted = False
            if gcs_enabled and sync_gcs_in_background:
                gcs_queue_persisted = await self._enqueue_pending_gcs_upload(
                    filename=str(info["filename"]),
                    gz_path=str(info["path"]),
                    sha256_path=str(info["sha256_path"]),
                    prefix=prefix,
                )
                if gcs_queue_persisted:
                    gcs_sync_pending = True

                    async def _bg_gcs_sync() -> None:
                        try:
                            ok_s, err_s = await self._sync_backup_to_gcs(str(info["path"]), str(info["sha256_path"]))
                        except asyncio.CancelledError:
                            log.warning("背景 SQLite 熱備份異地同步 GCS 被取消 (%s)，已保留於待補傳佇列", info["filename"])
                            raise
                        if not ok_s:
                            err_msg = err_s or "unknown error"
                            log.warning("背景 SQLite 熱備份異地同步 GCS 失敗 (%s): %s（已保留於待補傳佇列）", info["filename"], err_msg)
                            await self._record_backup_health(ok=False, detail=f"GCS 同步失敗: {err_msg}", scope="gcs")
                            return
                        await self._remove_pending_gcs_upload(str(info["filename"]))
                        await self._record_backup_health(ok=True, scope="gcs")
                        if not prune_skipped:
                            async with self._get_db_backup_lock():
                                _, err_p = await self._prune_gcs_backups(retention_days=_get_db_backup_retention_days())
                            if err_p:
                                log.warning("背景 GCS 過期備份清理失敗: %s", err_p)

                    _t = asyncio.create_task(_bg_gcs_sync())
                    self._bg_tasks.add(_t)
                    _t.add_done_callback(self._bg_tasks.discard)
                else:
                    # 待補傳佇列無法寫入 SQLite：不可啟動無持久化保障的背景任務，改為同步上傳並視需要寫入檔案系統備援保護
                    log.warning("GCS 待補傳佇列寫入失敗 (%s)，改為同步執行異地備份上傳以確保完成", info["filename"])
                    gcs_synced, gcs_error = await self._sync_backup_to_gcs(
                        str(info["path"]),
                        str(info["sha256_path"]),
                    )
                    if gcs_synced:
                        await self._remove_pending_gcs_upload(str(info["filename"]))
                    else:
                        gcs_fallback_persisted, fb_corrupt = await asyncio.to_thread(
                            self.store.enqueue_pending_gcs_fallback,
                            filename=str(info["filename"]),
                            gz_path=str(info["path"]),
                            sha256_path=str(info["sha256_path"]),
                            prefix=prefix,
                        )
                        if fb_corrupt:
                            await self._handle_corrupt_gcs_queue(fb_corrupt)
                        if gcs_fallback_persisted:
                            log.warning(
                                "SQLite 熱備份同步 GCS 失敗 (%s): %s（DB 佇列不可用，已寫入本機備援保護檔待下次補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                        else:
                            log.error(
                                "SQLite 熱備份同步 GCS 失敗且無法寫入任何待補傳佇列 (%s): %s（下次啟動不會自動補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                            unpersisted_embed = discord.Embed(
                                title="🚨 [系統警報] GCS 同步失敗且待補傳佇列均無法持久化",
                                color=discord.Color.red(),
                                description="本次異地備份上傳失敗，且 SQLite 與本機備援保護檔皆無法寫入，下次啟動將**不會**自動補傳，請立即人工處理。",
                            )
                            unpersisted_embed.add_field(name="備份檔名", value=f"`{info['filename']}`", inline=False)
                            unpersisted_embed.add_field(name="同步錯誤", value=f"`{str(gcs_error or 'unknown error')[:250]}`", inline=False)
                            _set_timed_footer(unpersisted_embed, "ACGN Stock Bot 資料庫防護")
                            await self._notify_owners_dm(unpersisted_embed)
                    if not prune_skipped:
                        gcs_pruned, gcs_prune_error = await self._prune_gcs_backups(
                            retention_days=_get_db_backup_retention_days(),
                        )
                        if gcs_prune_error:
                            log.warning("GCS 過期備份清理失敗: %s", gcs_prune_error)
            elif gcs_enabled:
                gcs_synced, gcs_error = await self._sync_backup_to_gcs(
                    str(info["path"]),
                    str(info["sha256_path"]),
                )
                if gcs_synced:
                    await self._remove_pending_gcs_upload(str(info["filename"]))
                else:
                    gcs_queue_persisted = await self._enqueue_pending_gcs_upload(
                        filename=str(info["filename"]),
                        gz_path=str(info["path"]),
                        sha256_path=str(info["sha256_path"]),
                        prefix=prefix,
                    )
                    if gcs_queue_persisted:
                        if gcs_error:
                            log.warning("SQLite 熱備份異地同步 GCS 失敗 (%s): %s（已寫入待補傳佇列）", info["filename"], gcs_error)
                    else:
                        gcs_fallback_persisted, fb_corrupt = await asyncio.to_thread(
                            self.store.enqueue_pending_gcs_fallback,
                            filename=str(info["filename"]),
                            gz_path=str(info["path"]),
                            sha256_path=str(info["sha256_path"]),
                            prefix=prefix,
                        )
                        if fb_corrupt:
                            await self._handle_corrupt_gcs_queue(fb_corrupt)
                        if gcs_fallback_persisted:
                            log.warning(
                                "SQLite 熱備份異地同步 GCS 失敗 (%s): %s（DB 佇列不可用，已寫入本機備援保護檔待下次補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                        else:
                            log.error(
                                "SQLite 熱備份異地同步 GCS 失敗且無法寫入任何待補傳佇列 (%s): %s（下次啟動不會自動補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                if not prune_skipped:
                    gcs_pruned, gcs_prune_error = await self._prune_gcs_backups(
                        retention_days=_get_db_backup_retention_days(),
                    )
                    if gcs_prune_error:
                        log.warning("GCS 過期備份清理失敗: %s", gcs_prune_error)
            info["gcs_enabled"] = gcs_enabled
            info["gcs_synced"] = gcs_synced
            info["gcs_sync_pending"] = gcs_sync_pending
            info["gcs_queue_persisted"] = gcs_queue_persisted
            info["gcs_fallback_persisted"] = gcs_fallback_persisted
            info["gcs_error"] = gcs_error
            info["gcs_pruned"] = gcs_pruned
            info["gcs_prune_error"] = gcs_prune_error
            if gcs_enabled and gcs_sync_pending:
                await self._record_backup_health(ok=True, scope="local")
            elif gcs_enabled and not gcs_synced:
                await self._record_backup_health(ok=True, scope="local")
                await self._record_backup_health(ok=False, detail=f"GCS 同步失敗: {gcs_error or 'unknown error'}", scope="gcs")
            else:
                await self._record_backup_health(ok=True, scope="all", gcs_synced=gcs_synced)
            return info

    @tasks.loop(hours=min(24, DB_BACKUP_INTERVAL_HOURS))
    async def daily_db_backup_loop(self: _OperationalLifecycleHost) -> None:
        try:
            if str(_get_gcs_backup_bucket() or "").strip():
                async with self._get_db_backup_lock():
                    await self._retry_pending_gcs_uploads()
            existing = await self._run_db(self.store.list_backups)
            now = time.time()
            recent_daily_candidates = [
                b for b in existing
                if str(b.get("filename", "")).startswith("daily_")
                and bool(b.get("has_sha256"))
                and (now - float(b.get("mtime") or 0.0)) < max(3600.0, _get_db_backup_interval_hours() * 1800.0)
            ]
            verified_recent_daily = None
            for cand in recent_daily_candidates:
                if await self._run_db(self.store.verify_backup_sha256, str(cand["path"])):
                    verified_recent_daily = cand
                    break
            if verified_recent_daily is not None:
                async with self._get_db_backup_lock():
                    can_prune, skip_reason = await self._run_db(
                        self.store.is_recent_backup_healthy_for_prune,
                        str(verified_recent_daily["filename"]),
                    )
                    if not can_prune:
                        log.warning(
                            "近期每日備份 %s 未通過健康基準或保護鎖生效中（%s），已跳過本機與 GCS 過期備份清理。",
                            verified_recent_daily["filename"],
                            skip_reason,
                        )
                        return
                    protected_pending = await self._get_pending_gcs_upload_filenames()
                    pruned_local = await self._run_db(
                        self.store.prune_expired_backups,
                        retention_days=_get_db_backup_retention_days(),
                        protected_filenames=protected_pending,
                    )
                    gcs_pruned = 0
                    if str(_get_gcs_backup_bucket() or "").strip():
                        gcs_pruned, gcs_prune_err = await self._prune_gcs_backups(
                            retention_days=_get_db_backup_retention_days(),
                        )
                        if gcs_prune_err:
                            log.warning("排程跳過新備份後清理 GCS 過期備份失敗: %s", gcs_prune_err)
                if pruned_local or gcs_pruned:
                    log.info(
                        "排程跳過重複每日備份，已完成過期備份清理 (local_pruned=%d, gcs_pruned=%d)",
                        len(pruned_local),
                        gcs_pruned,
                    )
                return
            info = await self.run_db_backup(prefix="daily")
            log.info(
                "每日 SQLite 熱備份完成：%s (%.1f KB, %.2fs, pruned=%d, gcs=%s, gcs_pruned=%d)",
                info["filename"],
                float(info["size_bytes"]) / 1024.0,
                float(info.get("duration_sec") or 0.0),
                int(info["pruned"]),
                "ok" if info.get("gcs_synced") else ("disabled" if not info.get("gcs_enabled") else "failed"),
                int(info.get("gcs_pruned") or 0),
            )
        except Exception as exc:
            log.warning("每日 SQLite 熱備份排程失敗: %s", exc)
            await self._record_backup_health(ok=False, detail=str(exc))

    @daily_db_backup_loop.before_loop
    async def _before_daily_db_backup_loop(self: _OperationalLifecycleHost) -> None:
        await self.wait_until_ready()

    def _write_health_status(self: _OperationalLifecycleHost, *, discord_ready: bool | None = None) -> None:
        """原子寫入應用層健康狀態檔（供部署腳本確認 Discord Ready 與 DDP Connected）。"""
        if discord_ready is not None:
            self._discord_ready = bool(discord_ready)
        health_path = getattr(self, "_health_file", "") or "bot_health.json"
        realtime = getattr(self, "realtime", None)
        payload = {
            "pid": os.getpid(),
            "started_at": round(float(getattr(self, "started_at", time.time())), 3),
            "updated_at": round(time.time(), 3),
            "discord_ready": bool(getattr(self, "_discord_ready", False)),
            "ddp_connected": bool(getattr(realtime, "is_connected", False)) if realtime else False,
            "active_subs": int(getattr(realtime, "active_sub_count", 0)) if realtime else 0,
            "ready_subs": int(getattr(realtime, "ready_sub_count", 0)) if realtime else 0,
            "desired_subs": int(getattr(realtime, "desired_sub_count", 0)) if realtime else 0,
            "failed_subs": int(getattr(realtime, "failed_sub_count", 0)) if realtime else 0,
            "ddp_subs_synced": bool(getattr(realtime, "is_subscriptions_synced", False)) if realtime else False,
            "ddp_resub_state": str(getattr(realtime, "resub_state", "idle")) if realtime else "idle",
        }
        tmp_path = f"{health_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_path, health_path)
        except Exception as exc:
            log.debug("寫入健康狀態檔 %s 失敗: %s", health_path, exc)

