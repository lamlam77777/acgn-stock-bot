"""ACGNStockBot DDP 長連線健康監控、斷線寬限告警與同步看門狗 Mixin（Phase 10）。

抽出原 ``bot.py`` 內 13 個 DDP 連線狀態處理、斷線寬限計時器、恢復通知、
同步看門狗（固定 30 秒 ``ddp_sync_watchdog_loop``）與限流通知方法，
遵循嚴格單向相依原則（執行期禁止 ``import bot``）。
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import tasks

from acgnbot.formatting import (
    _fmt_uptime,
    _set_timed_footer,
    truncate_label,
)
from acgnbot.logsetup import log
from acgnbot.operational_lifecycle import OperationalLifecycleMixin

if TYPE_CHECKING:
    from typing import Protocol
    from acgnbot.protocols import BotHost

    class _DDPHealthHost(BotHost, Protocol):
        @staticmethod
        def _calc_ddp_sync_timeout_sec(desired_subs: int) -> float: ...
        def _cancel_ddp_disconnect_grace_task(self) -> None: ...
        async def _check_ddp_sync_watchdog(self, *, now_mono: float | None = None, now_wall: float | None = None) -> str: ...
        async def _ddp_disconnect_grace_worker(self, gen: int, delay_sec: float) -> None: ...
        async def _dispatch_ddp_disconnect_alert(self, gen: int) -> None: ...
        async def _send_ddp_recovery_notice(self, metric_sec: float, *, expected_gen: int | None = None) -> None: ...
        async def _send_deferred_ddp_recovery_notice(self, in_flight_fut: asyncio.Future[bool], metric_sec: float, expected_gen: int) -> None: ...


class DDPHealthMixin:
    """ACGNStockBot DDP 即時長連線狀態、寬限告警與固定 30 秒同步看門狗 Mixin。"""

    async def _on_realtime_connection_state(
        self: _DDPHealthHost,
        state: str,
        reason: str | None,
        metric_sec: float,
    ) -> None:
        self._write_health_status()
        if state == "synced":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            self._last_ddp_partial_failure_notice_ts = 0.0
            if getattr(self, "_ddp_sync_stalled_alerted", False):
                await self._check_ddp_sync_watchdog()
            else:
                self._ddp_sync_pending_since_mono = 0.0
            return
        if state == "connected":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            self._cancel_ddp_disconnect_grace_task()
            if self._ddp_recovery_tasks:
                for rt in list(self._ddp_recovery_tasks):
                    if not rt.done():
                        rt.cancel()
                self._ddp_recovery_tasks.clear()
            self._ddp_disconnect_generation = int(getattr(self, "_ddp_disconnect_generation", 0)) + 1
            self._ddp_disconnect_in_flight_gen = None
            self._ddp_disconnect_in_flight_future = None
            self._last_ddp_disconnect_notice_ts = 0.0
            self._last_ddp_disconnect_retry_ts = 0.0
            self._ddp_disconnect_started_mono = 0.0
            return
        if state == "sync_progress":
            return
        if state == "reconnected":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            prev_gen = int(getattr(self, "_ddp_disconnect_generation", 0))
            already_alerted = float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0
            in_flight_fut = (
                self._ddp_disconnect_in_flight_future
                if getattr(self, "_ddp_disconnect_in_flight_gen", None) == prev_gen
                else None
            )
            # 無論系統通知目前是否啟用，重連恢復時皆須先取消寬限計時、遞增世代並重置斷線去重狀態
            self._cancel_ddp_disconnect_grace_task()
            new_gen = prev_gen + 1
            self._ddp_disconnect_generation = new_gen
            self._ddp_disconnect_in_flight_gen = None
            self._ddp_disconnect_in_flight_future = None
            self._last_ddp_disconnect_notice_ts = 0.0
            self._last_ddp_disconnect_retry_ts = 0.0
            self._ddp_disconnect_started_mono = 0.0
            if already_alerted:
                # 納入 _ddp_recovery_tasks 管理，確保非同步查詢設定或頻道期間若再次斷線可立即取消
                task = asyncio.create_task(
                    self._send_ddp_recovery_notice(metric_sec, expected_gen=new_gen)
                )
                if self._ddp_recovery_tasks is None:
                    self._ddp_recovery_tasks = set()
                self._ddp_recovery_tasks.add(task)
                task.add_done_callback(self._ddp_recovery_tasks.discard)
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            elif in_flight_fut is not None:
                # 斷線警報尚在發送中：待該次發送確認成功後再決定是否補發恢復通知，避免警報失敗卻誤發恢復
                task = asyncio.create_task(
                    self._send_deferred_ddp_recovery_notice(in_flight_fut, metric_sec, new_gen)
                )
                if self._ddp_recovery_tasks is None:
                    self._ddp_recovery_tasks = set()
                self._ddp_recovery_tasks.add(task)
                task.add_done_callback(self._ddp_recovery_tasks.discard)
            return
        if state == "disconnected":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            if self._ddp_recovery_tasks:
                for rt in list(self._ddp_recovery_tasks):
                    if not rt.done():
                        rt.cancel()
                self._ddp_recovery_tasks.clear()
            gen = int(getattr(self, "_ddp_disconnect_generation", 0))
            self._ddp_disconnect_latest_reason = str(reason or "連線異常")
            self._ddp_disconnect_latest_retry_sec = float(metric_sec or 0.0)
            if float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) <= 0.0:
                self._ddp_disconnect_started_mono = time.monotonic()
            if float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0:
                return
            if getattr(self, "_ddp_disconnect_in_flight_gen", None) == gen:
                return
            cfg_ver_before = int(getattr(self, "_ddp_disconnect_grace_config_version", 0))
            grace_sec = await self._run_db(self._get_ddp_disconnect_grace_sec)
            if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
                return
            if (
                int(getattr(self, "_ddp_disconnect_grace_config_version", 0)) != cfg_ver_before
                and getattr(self, "_ddp_disconnect_grace_latest_sec", None) is not None
            ):
                grace_sec = int(self._ddp_disconnect_grace_latest_sec)
            started_mono = float(getattr(self, "_ddp_disconnect_started_mono", 0.0))
            elapsed = max(0.0, time.monotonic() - started_mono) if started_mono > 0.0 else 0.0
            remaining = float(grace_sec) - elapsed
            if remaining > 0.0:
                existing_task = self._ddp_disconnect_grace_task
                if (
                    existing_task is None
                    or existing_task.done()
                    or getattr(self, "_ddp_disconnect_grace_gen", None) != gen
                ):
                    self._cancel_ddp_disconnect_grace_task()
                    self._ddp_disconnect_grace_gen = gen
                    self._ddp_disconnect_grace_task = asyncio.create_task(
                        self._ddp_disconnect_grace_worker(gen, remaining)
                    )
                return
            await self._dispatch_ddp_disconnect_alert(gen)
            return
        pf_gen = int(getattr(self, "_ddp_partial_failure_generation", 0))
        rt_seq = int(getattr(getattr(self, "realtime", None), "_state_event_seq", 0))
        if not (await self._run_db(self.get_system_notify_config)):
            return
        if (
            int(getattr(self, "_ddp_partial_failure_generation", 0)) != pf_gen
            or int(getattr(getattr(self, "realtime", None), "_state_event_seq", 0)) != rt_seq
        ):
            return
        if state == "partial_failure":
            now = time.time()
            last_pf = float(getattr(self, "_last_ddp_partial_failure_notice_ts", 0.0))
            if (now - last_pf) < 300.0:
                return
            self._last_ddp_partial_failure_notice_ts = now
            failed_map = dict(getattr(self.realtime, "failed_subs", {}) or {})
            ready_cnt = int(getattr(self.realtime, "ready_sub_count", 0))
            desired_cnt = int(getattr(self.realtime, "desired_sub_count", 0))
            detail_lines = [
                f"• `{truncate_label(k, 48)}`：{truncate_label(v, 100)}"
                for k, v in list(failed_map.items())[:5]
            ]
            if len(failed_map) > 5:
                detail_lines.append(f"• …其餘 `{len(failed_map) - 5}` 項失敗")
            embed = discord.Embed(
                title="🚨 [系統警報] DDP 部分即時訂閱失敗",
                color=discord.Color.red(),
                description="部分 DDP 即時訂閱遭伺服器拒絕或多次重試仍失敗，該些公司／類型的即時推播可能受影響。",
            )
            embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
            embed.add_field(name="失敗數量", value=f"`{len(failed_map)}` 項", inline=True)
            if detail_lines:
                embed.add_field(name="失敗明細", value="\n".join(detail_lines), inline=False)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            await self._send_system_status_notice(embed)

    @staticmethod
    def _calc_ddp_sync_timeout_sec(desired_subs: int) -> float:
        """依 DDP 每分鐘 18 條訂閱限流推算批次完整同步的合理超時門檻（至少 300 秒）。"""
        desired = max(1, int(desired_subs))
        return max(300.0, math.ceil(desired / 18) * 60.0 + 180.0)


    def _cancel_ddp_disconnect_grace_task(self: _DDPHealthHost) -> None:
        task = self._ddp_disconnect_grace_task
        if task is not None and not task.done():
            task.cancel()
        self._ddp_disconnect_grace_task = None
        self._ddp_disconnect_grace_gen = None

    def reschedule_ddp_disconnect_grace_timer(self: _DDPHealthHost, grace_sec: int) -> bool:
        """寬限期設定即時變更時，遞增設定版本並重建待執行的寬限計時任務。"""
        clamped_sec = max(0, min(300, int(grace_sec)))
        self._ddp_disconnect_grace_config_version = (
            int(getattr(self, "_ddp_disconnect_grace_config_version", 0)) + 1
        )
        self._ddp_disconnect_grace_latest_sec = clamped_sec
        task = self._ddp_disconnect_grace_task
        gen = int(getattr(self, "_ddp_disconnect_generation", 0))
        if (
            task is None
            or task.done()
            or getattr(self, "_ddp_disconnect_grace_gen", None) != gen
            or float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) <= 0.0
            or float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0
        ):
            return False
        elapsed = max(0.0, time.monotonic() - float(self._ddp_disconnect_started_mono))
        remaining = max(0.0, float(clamped_sec) - elapsed)
        self._cancel_ddp_disconnect_grace_task()
        self._ddp_disconnect_grace_gen = gen
        self._ddp_disconnect_grace_task = asyncio.create_task(
            self._ddp_disconnect_grace_worker(gen, remaining)
        )
        return True

    def _is_ddp_recovery_valid(self: _DDPHealthHost, expected_gen: int) -> bool:
        return (
            int(getattr(self, "_ddp_disconnect_generation", 0)) == expected_gen
            and float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) <= 0.0
        )

    async def _send_ddp_recovery_notice(
        self: _DDPHealthHost,
        metric_sec: float,
        *,
        expected_gen: int | None = None,
    ) -> None:
        if not (await self._run_db(self.get_system_notify_config)):
            return
        if expected_gen is not None and not self._is_ddp_recovery_valid(expected_gen):
            return
        embed = discord.Embed(
            title="✅ [系統恢復] DDP 即時長連線已恢復",
            color=discord.Color.green(),
            description="已重新連線至 ACGN Stock，正在背景恢復即時訂閱並觸發斷線期間通知補回檢查。",
        )
        embed.add_field(name="斷線持續時間", value=f"`{_fmt_uptime(metric_sec)}`", inline=True)
        embed.add_field(name="目標訂閱數", value=f"`{len(self.realtime._desired_subs)}` 項", inline=True)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        if (
            expected_gen is not None
            and getattr(self._send_system_status_notice, "__func__", None)
            is OperationalLifecycleMixin._send_system_status_notice
        ):
            await self._send_system_status_notice(
                embed,
                ddp_recovery_expected_gen=expected_gen,
            )
        else:
            await self._send_system_status_notice(embed)

    async def _send_deferred_ddp_recovery_notice(
        self: _DDPHealthHost,
        in_flight_fut: asyncio.Future[bool],
        metric_sec: float,
        expected_gen: int,
    ) -> None:
        try:
            sent = bool(await in_flight_fut)
        except asyncio.CancelledError:
            return
        except Exception:
            return
        if not sent:
            return
        if (
            int(getattr(self, "_ddp_disconnect_generation", 0)) != expected_gen
            or float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) > 0.0
        ):
            return
        try:
            await self._send_ddp_recovery_notice(metric_sec, expected_gen=expected_gen)
        except Exception as exc:
            log.warning("延後發送 DDP 恢復通知異常: %s", exc)

    async def _ddp_disconnect_grace_worker(self: _DDPHealthHost, gen: int, delay_sec: float) -> None:
        try:
            if delay_sec > 0.0:
                await asyncio.sleep(delay_sec)
        except asyncio.CancelledError:
            return
        finally:
            if self._ddp_disconnect_grace_task is asyncio.current_task():
                self._ddp_disconnect_grace_task = None
                self._ddp_disconnect_grace_gen = None
        if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
            return
        try:
            await self._dispatch_ddp_disconnect_alert(gen)
        except Exception as exc:
            log.warning("DDP 斷線寬限期告警任務異常: %s", exc)

    async def _dispatch_ddp_disconnect_alert(self: _DDPHealthHost, gen: int) -> None:
        if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
            return
        if not (await self._run_db(self.get_system_notify_config)):
            return
        # 若 await 讀取設定期間已恢復連線，直接放棄過期斷線回呼
        if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
            return
        # 同一輪斷線期間僅於成功送出首報後鎖定，避免網站下線連續洗版；若首報發送失敗則以 60 秒退避重試
        if float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0:
            return
        if getattr(self, "_ddp_disconnect_in_flight_gen", None) == gen:
            return
        now = time.time()
        last_retry_ts = float(getattr(self, "_last_ddp_disconnect_retry_ts", 0.0))
        if last_retry_ts > 0.0 and (now - last_retry_ts) < 60.0:
            return
        reason = getattr(self, "_ddp_disconnect_latest_reason", "連線異常")
        retry_sec = float(getattr(self, "_ddp_disconnect_latest_retry_sec", 0.0))
        short_reason = truncate_label(str(reason or "連線異常"), 200)
        embed = discord.Embed(
            title="⚠️ [系統警報] DDP 即時長連線中斷",
            color=discord.Color.orange(),
            description=(
                "與 ACGN Stock 伺服器的 WebSocket 即時連線已中斷，系統將自動重連並在恢復後補回遺漏通知"
                "（本次斷線期間不重複告警，恢復連線後將另行通知）。"
            ),
        )
        embed.add_field(name="斷線原因", value=f"`{short_reason}`", inline=False)
        embed.add_field(name="預計重連", value=f"約 `{int(round(retry_sec))}` 秒後重試", inline=True)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        send_fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._ddp_disconnect_in_flight_gen = gen
        self._ddp_disconnect_in_flight_future = send_fut
        sent = False
        try:
            sent = bool(await self._send_system_status_notice(embed))
        finally:
            if not send_fut.done():
                send_fut.set_result(sent)
            if getattr(self, "_ddp_disconnect_in_flight_gen", None) == gen:
                self._ddp_disconnect_in_flight_gen = None
                self._ddp_disconnect_in_flight_future = None
        # 僅於世代未變時寫回成功／重試狀態，防止已恢復前的舊回呼重新鎖定新世代
        if int(getattr(self, "_ddp_disconnect_generation", 0)) == gen:
            if sent:
                self._last_ddp_disconnect_notice_ts = time.time()
                self._last_ddp_disconnect_retry_ts = 0.0
            else:
                self._last_ddp_disconnect_retry_ts = time.time()

    async def _check_ddp_sync_watchdog(
        self: _DDPHealthHost,
        *,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> str:
        """監察 DDP 已連線後的 syncing／degraded 批次同步進度，逾時未達 synced 時主動告警並於完成後回報恢復。"""
        realtime = getattr(self, "realtime", None)
        mono = time.monotonic() if now_mono is None else float(now_mono)
        wall = time.time() if now_wall is None else float(now_wall)
        if not realtime or not bool(getattr(realtime, "is_connected", False)):
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "inactive"

        desired_cnt = int(getattr(realtime, "desired_sub_count", 0))
        ready_cnt = int(getattr(realtime, "ready_sub_count", 0))
        failed_cnt = int(getattr(realtime, "failed_sub_count", 0))
        resub_state = str(getattr(realtime, "resub_state", "idle"))
        is_synced = bool(getattr(realtime, "is_subscriptions_synced", False))

        if desired_cnt <= 0:
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "inactive"

        if is_synced:
            if getattr(self, "_ddp_sync_stalled_alerted", False):
                started_mono = float(getattr(self, "_ddp_sync_pending_since_mono", 0.0))
                elapsed = max(0.0, mono - started_mono) if started_mono > 0.0 else 0.0
                if await self._run_db(self.get_system_notify_config):
                    embed = discord.Embed(
                        title="✅ [系統恢復] DDP 批次即時訂閱已完成同步",
                        color=discord.Color.green(),
                        description="所有背景批次即時訂閱均已就緒，推播監控恢復完整覆蓋。",
                    )
                    embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
                    embed.add_field(name="同步耗時", value=f"`{_fmt_uptime(elapsed)}`", inline=True)
                    _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
                    sent = await self._send_system_status_notice(embed)
                    if not sent:
                        return "recovery_notify_failed"
                log.info("DDP 批次訂閱已完成完整同步（%d/%d，耗時 %.0fs）", ready_cnt, desired_cnt, elapsed)
                self._ddp_sync_pending_since_mono = 0.0
                self._ddp_sync_stalled_alerted = False
                self._last_ddp_sync_stalled_notice_ts = 0.0
                self._last_ddp_sync_stalled_log_ts = 0.0
                return "recovered"
            self._ddp_sync_pending_since_mono = 0.0
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "synced"

        # 僅監察仍在進行中或暫時降級的同步狀態；partial_failure 已有專屬失敗警報，idle 則非同步中
        if resub_state not in ("syncing", "degraded"):
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return f"ignored:{resub_state}"

        started_mono = float(getattr(self, "_ddp_sync_pending_since_mono", 0.0))
        if started_mono <= 0.0:
            self._ddp_sync_pending_since_mono = mono
            return "pending"

        elapsed = max(0.0, mono - started_mono)
        timeout_sec = self._calc_ddp_sync_timeout_sec(desired_cnt)
        if elapsed < timeout_sec:
            return "pending"

        # Discord 通知節流與無通知時的日誌節流各自獨立，避免關閉通知期間的日誌阻擋重新開啟後的首次告警
        if await self._run_db(self.get_system_notify_config):
            last_notice = float(getattr(self, "_last_ddp_sync_stalled_notice_ts", 0.0))
            if last_notice > 0.0 and (wall - last_notice) < 600.0:
                return "stalled_throttled"
            embed = discord.Embed(
                title="⚠️ [系統警報] DDP 批次即時訂閱同步超時",
                color=discord.Color.orange(),
                description=(
                    "DDP 連線正常，但背景批次訂閱在預期時間內尚未全部就緒，"
                    "部分公司的即時推播可能暫時延遲。系統仍會持續重試並於完成後通知。"
                ),
            )
            embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
            embed.add_field(name="失敗數量", value=f"`{failed_cnt}` 項", inline=True)
            embed.add_field(name="同步狀態", value=f"`{resub_state}`", inline=True)
            embed.add_field(name="已等待時間", value=f"`{_fmt_uptime(elapsed)}`", inline=True)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            sent = await self._send_system_status_notice(embed)
            if not sent:
                log.warning(
                    "DDP 批次訂閱同步超時通知發送失敗，將於下輪排程重試（就緒 %d/%d，狀態=%s）",
                    ready_cnt,
                    desired_cnt,
                    resub_state,
                )
                return "stalled_notify_failed"
            self._ddp_sync_stalled_alerted = True
            self._last_ddp_sync_stalled_notice_ts = wall
            log.warning(
                "DDP 批次訂閱同步超時：已持續 %.0fs（門檻 %.0fs），就緒 %d/%d（失敗 %d，狀態=%s）",
                elapsed,
                timeout_sec,
                ready_cnt,
                desired_cnt,
                failed_cnt,
                resub_state,
            )
            return "stalled_alerted"

        # 系統通知未啟用：僅寫入獨立節流後的 warning 日誌，不影響日後開啟通知時的首次告警
        last_log = float(getattr(self, "_last_ddp_sync_stalled_log_ts", 0.0))
        if last_log > 0.0 and (wall - last_log) < 600.0:
            return "stalled_throttled"
        self._last_ddp_sync_stalled_log_ts = wall
        log.warning(
            "DDP 批次訂閱同步超時（系統通知未啟用）：已持續 %.0fs（門檻 %.0fs），就緒 %d/%d（失敗 %d，狀態=%s）",
            elapsed,
            timeout_sec,
            ready_cnt,
            desired_cnt,
            failed_cnt,
            resub_state,
        )
        return "stalled_logged"

    async def _on_rate_limited(
        self: _DDPHealthHost,
        source: str,
        target: str,
        reason: str,
        retry_sec: float,
    ) -> None:
        if not (await self._run_db(self.get_system_notify_config)):
            return
        now = time.time()
        rl_key = f"{source}:{target}"
        # 同一來源＋目標 120 秒內僅發一次，避免多條訂閱同時被限流造成洗版
        self._last_rate_limit_notice_ts = {
            k: v for k, v in self._last_rate_limit_notice_ts.items() if (now - v) < 300.0
        }
        if (now - self._last_rate_limit_notice_ts.get(rl_key, 0.0)) < 120.0:
            return
        self._last_rate_limit_notice_ts[rl_key] = now

        src_label = "DDP 常駐長連線訂閱" if source == "ddp_realtime" else "DDP 即時查詢"
        action_txt = (
            f"已自動排定約 `{int(round(retry_sec))}` 秒後重試補訂"
            if retry_sec > 0
            else "本次查詢暫時受限，建議稍候數秒再試"
        )
        embed = discord.Embed(
            title="🚦 [系統警報] 觸發伺服器限流（Rate Limit）",
            color=discord.Color.gold(),
            description="ACGN Stock 伺服器暫時拒絕訂閱請求（每分鐘上限保護），系統已自動節流處理。",
        )
        embed.add_field(name="觸發來源", value=src_label, inline=True)
        embed.add_field(name="目標項目", value=f"`{truncate_label(target, 80)}`", inline=True)
        embed.add_field(name="伺服器回應", value=f"`{truncate_label(reason, 180)}`", inline=False)
        embed.add_field(name="自動處置", value=action_txt, inline=False)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        await self._send_system_status_notice(embed)

    @tasks.loop(seconds=30)
    async def ddp_sync_watchdog_loop(self: _DDPHealthHost) -> None:
        """固定 30 秒週期監察 DDP 批次訂閱同步與健康狀態，不受 /set_intervals 推播週期影響。"""
        try:
            await self._retry_dirty_realtime_watchers_if_needed()
            await self._retry_foundation_invest_snapshots_if_needed()
            self._write_health_status()
            await self._check_ddp_sync_watchdog()
        except Exception as exc:
            log.exception("ddp_sync_watchdog_loop 發生未預期例外: %s", exc)

    @ddp_sync_watchdog_loop.before_loop
    async def before_ddp_sync_watchdog(self: _DDPHealthHost) -> None:
        await self.wait_until_ready()
