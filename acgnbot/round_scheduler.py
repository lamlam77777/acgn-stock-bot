"""ACGNStockBot 官方賽季切換排程、換季清理與退訂公告補發 Mixin（Phase 10）。

抽出原 ``bot.py`` 內 5 個精準賽季喚醒計算、換季基準備份建立、賽季狀態同步、
換季訂閱解除通知補發與背景排程主迴圈方法，遵循嚴格單向相依原則
（執行期禁止 ``import bot``），並透過 ``install(...)`` 動態讀取
``MUSEUM_SITES_CHECK_HOURS``。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import time
from typing import TYPE_CHECKING, Any

import discord

from acgnbot.config import (
    MUSEUM_SITES_CHECK_HOURS as _DEFAULT_MUSEUM_SITES_CHECK_HOURS,
)
from acgnbot.formatting import (
    _build_push_content,
    build_allowed_mentions,
    _ejson_unix_sec,
    _format_utc8_ts,
    _set_timed_footer,
    chunk_mention_user_ids,
    format_mentions,
)
from acgnbot.logsetup import log

if TYPE_CHECKING:
    from typing import Protocol
    from acgnbot.protocols import BotHost

    class _RoundSchedulerHost(BotHost, Protocol):
        def _compute_next_round_wake(self, end_sec: int | None, now_ts: float | None = None) -> tuple[float, str]: ...
        async def _establish_post_round_baseline_backup(self, *, old_round_id: str, new_round_id: str, max_attempts: int = 3, retry_delay_sec: float = 5.0) -> bool: ...
        async def _flush_pending_new_round_unsub_notices(self) -> None: ...
        async def _sync_round_state_once(self) -> tuple[int | None, int | None]: ...

_get_museum_sites_check_hours: Callable[[], int] = lambda: _DEFAULT_MUSEUM_SITES_CHECK_HOURS


def install(
    *,
    get_museum_sites_check_hours: Callable[[], int],
) -> None:
    """由 bot.py 啟動階段注入 MUSEUM_SITES_CHECK_HOURS 動態讀取器。"""
    global _get_museum_sites_check_hours
    _get_museum_sites_check_hours = get_museum_sites_check_hours


class RoundSchedulerMixin:
    """ACGNStockBot 賽季起訖精準排程、換季自動清理與退訂通知補發 Mixin。"""

    def _compute_next_round_wake(self: _RoundSchedulerHost, end_sec: int | None, now_ts: float | None = None) -> tuple[float, str]:
        """依據伺服器記錄的賽季結束時間與博物館 sites.ts 檢查週期，計算下一次精準喚醒時間點。"""
        now = time.time() if now_ts is None else now_ts
        candidates: list[tuple[float, str]] = []

        pending_round_key = (self.store.get_meta("museum_pending_round_key") or "").strip()
        pending_announce = (self.store.get_meta("museum_pending_announce_json") or "").strip()
        if pending_round_key:
            candidates.append((now + 600.0, "歷史博物館新賽季部署重試"))
        elif pending_announce:
            candidates.append((now + 600.0, "歷史博物館公告補發重試"))
        else:
            check_interval = float(_get_museum_sites_check_hours() * 3600)
            raw_last = (self.store.get_meta("museum_last_sites_check_ts") or "").strip()
            next_sites_check = now + check_interval
            if raw_last:
                try:
                    last_ts = float(raw_last)
                    next_sites_check = max(now + 600.0, last_ts + check_interval)
                except ValueError:
                    pass
            candidates.append((next_sites_check, "歷史博物館 sites.ts 更新檢查"))

        if self.store.list_pending_new_round_unsub_notices():
            candidates.append((now + 300.0, "換季訂閱解除通知補發"))

        if end_sec:
            rollover_ts = float(end_sec) + 15.0
            if rollover_ts > now:
                candidates.append((rollover_ts, "新賽季切換偵測"))
            else:
                # 已過官方結束時間但新賽季尚未建立，改為每 2 分鐘重試直到換季完成
                candidates.append((now + 120.0, "等待官方新賽季建立"))
        else:
            candidates.append((now + 6 * 3600.0, "補查官方賽季時間"))

        return min(candidates, key=lambda item: item[0])

    async def _establish_post_round_baseline_backup(
        self: _RoundSchedulerHost,
        *,
        old_round_id: str,
        new_round_id: str,
        max_attempts: int = 3,
        retry_delay_sec: float = 5.0,
    ) -> bool:
        """換季清理完成後立即建立新賽季基準快照；含有限重試，異常或全失敗時驗證清除／降級鎖定並誠實告警。"""
        attempts = max(1, int(max_attempts))
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                post_info = await self.run_db_backup(prefix="daily", sync_gcs_in_background=True)
                prune_skipped = post_info.get("prune_skipped_reason")
                if prune_skipped:
                    log.warning(
                        "換季清理後備份檔已建立（%s），但異常檢查未通過（%s），未更新新賽季健康基準",
                        post_info["filename"],
                        prune_skipped,
                    )
                    file_cleared, db_invalidated = await asyncio.to_thread(
                        self.store.invalidate_backup_round_reset,
                        self.store.backup_dir,
                    )
                    await self._record_backup_health(
                        ok=False,
                        detail=f"換季後基準快照觸發異常偵測 ({old_round_id} -> {new_round_id}): {prune_skipped}",
                        scope="local",
                    )
                    if not file_cleared and not db_invalidated:
                        crit_embed = discord.Embed(
                            title="🚨 [系統警報] 換季後基準快照異常且 fail-closed 標記清除失敗",
                            color=discord.Color.red(),
                            description="換季後備份觸發異常偵測未建立新基準，且無法刪除 `.backup_round_reset.json` 或寫入 SQLite 失效鍵，請立即人工處理。",
                        )
                        crit_embed.add_field(name="異常原因", value=f"`{str(prune_skipped)[:250]}`", inline=False)
                        _set_timed_footer(crit_embed, "ACGN Stock Bot 資料庫防護")
                        await self._notify_owners_dm(crit_embed)
                    return False
                log.info(
                    "換季清理後已建立新賽季基準快照：%s (%.1f KB)",
                    post_info["filename"],
                    float(post_info["size_bytes"]) / 1024.0,
                )
                return True
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    log.warning(
                        "換季清理後建立新賽季基準快照失敗（第 %d/%d 次），%.1f 秒後重試: %s",
                        attempt + 1,
                        attempts,
                        float(retry_delay_sec),
                        exc,
                    )
                    if retry_delay_sec > 0:
                        await asyncio.sleep(float(retry_delay_sec))

        err_txt = str(last_exc or "unknown error")
        file_cleared, db_invalidated = await asyncio.to_thread(
            self.store.invalidate_backup_round_reset,
            self.store.backup_dir,
        )
        await self._record_backup_health(
            ok=False,
            detail=f"換季後基準快照建立連續失敗 ({old_round_id} -> {new_round_id}): {err_txt}",
            scope="local",
        )
        if file_cleared:
            log.warning(
                "換季清理後建立新賽季基準快照連續失敗 %d 次（%s -> %s），已清除換季標記改採 fail-closed 保護: %s",
                attempts,
                old_round_id,
                new_round_id,
                err_txt,
            )
            alert_title = "⚠️ [系統警報] 換季後基準快照建立失敗（已採 fail-closed 保護）"
            alert_color = discord.Color.orange()
            alert_desc = (
                f"換季清理（`{old_round_id}` → `{new_round_id}`）已完成，但連續 `{attempts}` 次建立新賽季基準快照皆失敗。\n"
                "為避免後續新賽季資料流失逃過異常偵測，系統已清除 `.backup_round_reset.json` 標記（fail-closed），請檢查磁碟／SQLite 狀態並手動執行 `/db_backup`。"
            )
        elif db_invalidated:
            log.error(
                "換季清理後基準快照連續失敗 %d 次（%s -> %s），且無法刪除 .backup_round_reset.json；已改由 SQLite 失效鍵啟用降級 fail-closed 保護: %s",
                attempts,
                old_round_id,
                new_round_id,
                err_txt,
            )
            alert_title = "🚨 [系統警報] 換季後基準快照失敗且標記檔無法刪除（已降級鎖定）"
            alert_color = discord.Color.red()
            alert_desc = (
                f"換季清理（`{old_round_id}` → `{new_round_id}`）已完成，但連續 `{attempts}` 次建立新賽季基準快照皆失敗，且無法刪除 `.backup_round_reset.json` 標記檔。\n"
                "系統已改由 SQLite 失效鍵啟用降級 fail-closed 保護，請人工檢查備份目錄權限並移除標記檔後執行 `/db_backup`。"
            )
        else:
            log.error(
                "換季清理後基準快照連續失敗 %d 次（%s -> %s），且無法刪除 .backup_round_reset.json 或寫入 SQLite 失效鍵，fail-closed 未能成功建立: %s",
                attempts,
                old_round_id,
                new_round_id,
                err_txt,
            )
            alert_title = "🚨 [系統警報] 換季後基準快照失敗且 fail-closed 未能成功建立"
            alert_color = discord.Color.red()
            alert_desc = (
                f"換季清理（`{old_round_id}` → `{new_round_id}`）已完成，但連續 `{attempts}` 次建立新賽季基準快照皆失敗，且 `.backup_round_reset.json` 無法刪除、SQLite 降級鎖定亦寫入失敗（fail-closed 未能成功建立）。\n"
                "請立即人工檢查磁碟與資料庫狀態，並手動移除殘留標記檔。"
            )
        fail_embed = discord.Embed(
            title=alert_title,
            color=alert_color,
            description=alert_desc,
        )
        fail_embed.add_field(name="最近錯誤", value=f"`{err_txt[:250]}`", inline=False)
        _set_timed_footer(fail_embed, "ACGN Stock Bot 資料庫防護")
        await self._notify_owners_dm(fail_embed)
        return False

    async def _sync_round_state_once(self: _RoundSchedulerHost) -> tuple[int | None, int | None]:
        """向官方伺服器查詢一次當前賽季，同步起訖時間、檢查博物館 sites.ts 更新與換季自動清理。"""
        # 1) 檢查博物館 sites.ts 是否有新賽季上線，以及補發未完成的換季訂閱解除通知
        try:
            await self._check_and_run_museum_refresh()
        except Exception as m_exc:
            log.warning("博物館自動更新排程執行失敗: %s", m_exc)
        try:
            await self._flush_pending_new_round_unsub_notices()
        except Exception as u_exc:
            log.warning("補發換季訂閱解除通知失敗: %s", u_exc)

        # 2) 向官方查詢當前賽季紀錄（含 beginDate / endDate）
        round_doc = await self.api.get_current_round(use_cache=False)
        if not round_doc or not round_doc.get("_id"):
            return None, None

        new_round_id = str(round_doc["_id"])
        saved_round_id = await self._run_db(self.store.get_meta, "current_round_id")
        begin_sec = _ejson_unix_sec(round_doc.get("beginDate"))
        end_sec = _ejson_unix_sec(round_doc.get("endDate"))

        if begin_sec:
            await self._run_db(self.store.set_meta, "round_begin_ts", str(begin_sec))
        if end_sec:
            await self._run_db(self.store.set_meta, "round_end_ts", str(end_sec))

        # 首次啟動僅記錄當前賽季 ID
        if not saved_round_id:
            await self._run_db(self.store.set_meta, "current_round_id", new_round_id)
            log.info("首次記錄當前賽季 ID：%s（結束 %s）", new_round_id, end_sec)
            return begin_sec, end_sec

        if new_round_id == saved_round_id:
            return begin_sec, end_sec

        period_txt = (
            f"<t:{begin_sec}:d> <t:{begin_sec}:T> ～ <t:{end_sec}:d> <t:{end_sec}:T>"
            if (begin_sec and end_sec)
            else "已開始"
        )

        # 換賽季清理前先建立一份 pre_round 熱備份（失敗重試一次；GCS 改背景同步避免卡住換季流程）
        pre_err: Exception | None = None
        for attempt in range(2):
            try:
                pre_info = await self.run_db_backup(prefix="pre_round", sync_gcs_in_background=True)
                log.info("換賽季清理前已建立熱備份：%s (%.1f KB)", pre_info["filename"], float(pre_info["size_bytes"]) / 1024.0)
                pre_err = None
                break
            except Exception as bk_exc:
                pre_err = bk_exc
                if attempt == 0:
                    await asyncio.sleep(1.0)
        if pre_err is not None:
            log.warning("換賽季前建立熱備份連續失敗（不阻斷換季清理）: %s", pre_err)
            pre_alert = discord.Embed(
                title="⚠️ [系統警報] 換賽季前熱備份失敗",
                color=discord.Color.orange(),
                description="系統嘗試建立 `pre_round` 熱備份兩次皆失敗，已繼續執行換季清理，請儘速檢查資料庫狀態。",
            )
            pre_alert.add_field(name="錯誤訊息", value=f"`{str(pre_err)[:250]}`", inline=False)
            _set_timed_footer(pre_alert, "ACGN Stock Bot 資料庫防護")
            await self._notify_owners_dm(pre_alert)

        # 偵測到新賽季：清理非保留資料（同交易持久化通知 outbox）並更新賽季紀錄
        stats = await self._run_db(
            self.store.cleanup_for_new_round,
            saved_round_id,
            new_round_id,
            period_txt,
        )
        await self._run_db(self.store.set_meta, "current_round_id", new_round_id)
        if not stats.get("round_reset_marker_written", True):
            log.warning("換季備份基準標記寫入失敗，後續備份輪替可能因賽季表歸零暫停，請人工確認備份目錄權限。")
            rr_alert = discord.Embed(
                title="⚠️ [系統警報] 換季備份基準標記寫入失敗",
                color=discord.Color.orange(),
                description="新賽季資料清理已完成，但無法寫入 `.backup_round_reset.json` 標記，下一次備份可能誤觸發保護鎖並暫停舊備份輪替，請檢查磁碟空間或權限。",
            )
            _set_timed_footer(rr_alert, "ACGN Stock Bot 資料庫防護")
            await self._notify_owners_dm(rr_alert)
        else:
            # 換季清理完成後立即建立新賽季基準快照（含有限重試；全失敗時清除換季標記改採 fail-closed 並告警）
            await self._establish_post_round_baseline_backup(
                old_round_id=saved_round_id,
                new_round_id=new_round_id,
            )
        self.company_catalog = []
        self._settled_foundation_ids.clear()
        if await self._run_db(self._save_json_meta, "cache_company_catalog", []):
            self._persisted_company_catalog = []
        else:
            self._persisted_company_catalog = None
        self.api._cache.clear()
        await self.sync_realtime_watchers()
        affected_channels: dict[int, dict[int, dict[str, int]]] = stats.get("affected_channels") or {}
        stats_summary = {k: v for k, v in stats.items() if k != "affected_channels"}
        stats_summary["affected_channel_count"] = len(affected_channels)
        log.info(
            "偵測到新賽季 (%s -> %s)，已完成自動清理：%s",
            saved_round_id,
            new_round_id,
            stats_summary,
        )

        embed = discord.Embed(
            title="🔄 新賽季開始 — 已自動清理舊賽季資料",
            description=(
                f"偵測到賽季切換：`{saved_round_id}` → **`{new_round_id}`**\n"
                f"賽季時間：{period_txt}\n"
                f"博物館自動更新：每 `{_get_museum_sites_check_hours()}` 小時監看 `sites.ts`，新賽季上線後自動更新"
            ),
            color=discord.Color.green(),
        )
        embed.add_field(
            name="已自動清理項目",
            value=(
                f"• 定時推播訂閱：`{stats['deleted_scheduled']}` 筆\n"
                f"• 股價變動通知：`{stats['deleted_price_alerts']}` 筆\n"
                f"• 指定價位通知：`{stats['deleted_target_alerts']}` 筆\n"
                f"• 新買賣單追蹤：`{stats.get('deleted_order_alerts', 0)}` 筆\n"
                f"• 即時成交追蹤：`{stats.get('deleted_trade_alerts', 0)}` 筆\n"
                f"• 單一公司 VIP 監察通知：`{stats.get('deleted_vip_alerts', 0)}` 筆（並清空舊賽季 VIP 快照）\n"
                f"• 新創投資追蹤：`{stats.get('deleted_foundation_invest_alerts', 0)}` 筆\n"
                f"• 一般玩家名冊：`{stats['deleted_users']}` 筆（並重置舊排行榜名次）"
            ),
            inline=False,
        )
        embed.add_field(
            name="已完整保留項目",
            value=(
                f"• 帳號綁定（`/bind`）：`{stats['kept_bindings']}` 筆\n"
                f"• 已釘選／具自訂別稱／已綁定玩家名冊：`{stats['kept_users']}` 筆\n"
                "• 全部 VIP／全部持股監察（`/sub_vip`）、新創開辦通知（`/sub_foundation`）與市場事件通知（`/sub_market_events`）"
            ),
            inline=False,
        )
        _set_timed_footer(embed, "請於新賽季公司上市後重新訂閱所需通知。")

        if await self._run_db(self.get_system_notify_config):
            try:
                await self._send_system_status_notice(embed)
            except Exception as sys_exc:
                log.warning("發送換賽季系統公告失敗: %s", sys_exc)
        else:
            log.info("未開啟系統監控通知頻道，略過發送換賽季系統公告")

        await self._flush_pending_new_round_unsub_notices()
        return begin_sec, end_sec

    async def _flush_pending_new_round_unsub_notices(self: _RoundSchedulerHost) -> None:
        """從持久化 outbox 逐頻道補發／發送換季訂閱解除通知，並依字數與提及上限自動分批。"""
        flush_lock = getattr(self, "_new_round_unsub_flush_lock", None)
        if flush_lock is None:
            flush_lock = asyncio.Lock()
            self._new_round_unsub_flush_lock = flush_lock

        async with flush_lock:
            pending_outboxes = await self._run_db(self.store.list_pending_new_round_unsub_notices)
            if not pending_outboxes:
                return

            kind_labels = (
                ("scheduled", "定時推播訂閱"),
                ("price", "股價變動通知"),
                ("target", "指定價位通知"),
                ("order", "新買賣單追蹤"),
                ("trade", "即時成交追蹤"),
                ("vip", "單一公司 VIP 監察通知"),
                ("foundation_invest", "新創投資追蹤"),
            )
            base_title = "🔔 新賽季開始 — 舊賽季訂閱已自動解除"
            total_rounds = len(pending_outboxes)

            for r_idx, outbox in enumerate(pending_outboxes):
                old_round_id = str(outbox.get("old_round_id") or "").strip()
                new_round_id = str(outbox.get("new_round_id") or "").strip()
                period_txt = str(outbox.get("period_txt") or "").strip() or "已開始"
                raw_channels = outbox.get("channels") or {}
                if not new_round_id or not isinstance(raw_channels, dict):
                    continue

                base_event_key = f"new_round_unsub:{new_round_id}"
                channel_items: list[tuple[int, dict[str, Any]]] = []
                for ch_key, ch_entry in raw_channels.items():
                    try:
                        ch_id = int(ch_key)
                    except (TypeError, ValueError):
                        continue
                    if ch_id > 0 and isinstance(ch_entry, dict):
                        channel_items.append((ch_id, ch_entry))
                channel_items.sort(key=lambda item: item[0])
                total_channels = len(channel_items)

                for idx, (ch_id, ch_entry) in enumerate(channel_items):
                    target_user_ids = sorted(
                        {int(uid) for uid in (ch_entry.get("user_ids") or []) if int(uid or 0) > 0}
                    )
                    raw_counts = ch_entry.get("counts") or {}
                    channel_counts = {
                        str(k): int(v or 0)
                        for k, v in raw_counts.items()
                        if int(v or 0) > 0
                    }
                    total_cleared = sum(channel_counts.values())
                    if not target_user_ids and total_cleared <= 0:
                        await self._run_db(self.store.mark_new_round_unsub_channel_handled, new_round_id, ch_id)
                        continue

                    cleared_lines = [
                        f"• {label}：`{channel_counts[kind]}` 筆"
                        for kind, label in kind_labels
                        if channel_counts.get(kind, 0) > 0
                    ]

                    if target_user_ids:
                        batches = chunk_mention_user_ids(
                            target_user_ids,
                            title=base_title,
                            max_content_len=2000,
                            max_users_per_batch=80,
                        )
                        if len(batches) > 1:
                            batches = chunk_mention_user_ids(
                                target_user_ids,
                                title=f"{base_title}（第 999/999 批）",
                                max_content_len=2000,
                                max_users_per_batch=80,
                            )
                        summary_line = (
                            f"本頻道共 `{len(target_user_ids)}` 位使用者的 `{total_cleared}` 筆舊賽季訂閱已隨換季自動解除。"
                        )
                    else:
                        batches = [[]]
                        summary_line = f"本頻道共 `{total_cleared}` 筆舊賽季訂閱已隨換季自動解除。"

                    total_batches = len(batches)
                    channel_handled = True

                    for b_idx, batch_uids in enumerate(batches):
                        batch_title = (
                            base_title
                            if total_batches == 1
                            else f"{base_title}（第 {b_idx + 1}/{total_batches} 批）"
                        )
                        batch_event_key = (
                            base_event_key
                            if total_batches == 1
                            else f"{base_event_key}:b{b_idx + 1}"
                        )
                        embed = discord.Embed(
                            title=batch_title,
                            description=(
                                f"偵測到賽季切換：`{old_round_id}` → **`{new_round_id}`**\n"
                                f"賽季時間：{period_txt}\n"
                                f"{summary_line}"
                            ),
                            color=discord.Color.blue(),
                        )
                        embed.add_field(
                            name="本頻道已解除項目",
                            value="\n".join(cleared_lines) or "• 舊賽季公司／新創訂閱已清空",
                            inline=False,
                        )
                        embed.add_field(
                            name="已自動保留項目（無需重新設定）",
                            value=(
                                "• 帳號綁定（`/bind`）與已釘選／自訂別稱玩家名冊\n"
                                "• 新創開辦通知（`/sub_foundation`）與市場事件通知（`/sub_market_events`）\n"
                                "• 全部 VIP／全部持股監察（`/sub_vip`）"
                            ),
                            inline=False,
                        )
                        _set_timed_footer(
                            embed,
                            "新賽季公司上市後，歡迎使用 /sub、/sub_price、/sub_target 等指令重新訂閱。",
                        )

                        mentions = format_mentions(batch_uids) if batch_uids else None
                        try:
                            _, send_status = await self._deliver_to_channel(
                                batch_event_key,
                                ch_id,
                                content=_build_push_content(embed, mentions),
                                embed=embed,
                                allowed_mentions=build_allowed_mentions(batch_uids),
                                recipient_user_ids=batch_uids if batch_uids else None,
                                skip_subscription_recheck=True,
                            )
                            if send_status == "permanent":
                                log.warning("換季訂閱解除通知頻道 %s 無法存取（已刪除或無權限）", ch_id)
                                break
                            if send_status != "ok":
                                channel_handled = False
                                log.warning(
                                    "換季訂閱解除通知至頻道 %s（賽季 %s 第 %d/%d 批）暫時未送達 (%s)，保留 outbox 待補發",
                                    ch_id,
                                    new_round_id,
                                    b_idx + 1,
                                    total_batches,
                                    send_status,
                                )
                        except Exception as exc:
                            channel_handled = False
                            log.warning(
                                "發送換季訂閱解除通知至頻道 %s（賽季 %s 第 %d/%d 批）失敗，保留 outbox 待重試: %s",
                                ch_id,
                                new_round_id,
                                b_idx + 1,
                                total_batches,
                                exc,
                            )
                            break

                        if b_idx + 1 < total_batches:
                            await asyncio.sleep(0.3)

                    if channel_handled:
                        await self._run_db(
                            self.store.mark_new_round_unsub_channel_handled,
                            new_round_id,
                            ch_id,
                        )

                    if idx + 1 < total_channels or r_idx + 1 < total_rounds:
                        await asyncio.sleep(0.3)

    async def _run_round_scheduler(self: _RoundSchedulerHost) -> None:
        """依官方伺服器記錄的賽季起訖時間自動排程喚醒，平時零額外輪詢。"""
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                _begin_sec, end_sec = await self._sync_round_state_once()
                wake_ts, label = await self._run_db(self._compute_next_round_wake, end_sec)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("賽季自動排程同步失敗，5 分鐘後重試: %s", exc)
                wake_ts = time.time() + 300.0
                label = "連線重試"

            self._round_next_wake_ts = wake_ts
            self._round_next_event_label = label
            log.info("新賽季自動排程已就緒：下次喚醒=%s（%s）", _format_utc8_ts(wake_ts), label)

            try:
                while not self.is_closed():
                    remaining = wake_ts - time.time()
                    if remaining <= 0:
                        break
                    # 每小時分片休眠，避免超長 sleep 受系統時間調整影響並保持可即時取消
                    await asyncio.sleep(min(remaining, 3600.0))
            except asyncio.CancelledError:
                raise
