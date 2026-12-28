"""ACGNStockBot 即時事件派發、通知投遞、水位線與市場視窗提醒 Mixin（Phase 11）。

抽出原 ``bot.py`` 內 33 個即時 DDP 股價／委單／成交／市場事件回呼、
通知投遞與重試佇列、訂閱起始水位線、黑名單同步與排程迴圈
（``scheduled_push_loop`` 與 ``vip_watch_loop`` 配對）方法，
遵循嚴格單向相依原則（執行期禁止 ``import bot``）。
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
import contextlib
import json
import time
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import tasks

from acgnbot.company_views import build_company_embed
from acgnbot.config import (
    CATCHUP_MAX_AGE_SEC,
    CATCHUP_MAX_ITEMS_PER_COMPANY,
    DIRECTION_LABEL,
    MARKET_BEGIN_KEY_TO_EVENT,
    MARKET_EVENT_META,
    MARKET_EVENT_ORDER,
    PRICE_FIELD_LABEL,
    SCHEDULE_CHECK_SECONDS,
    VIP_WATCH_MINUTES,
)
from acgnbot.formatting import (
    _build_push_content,
    _ejson_unix_ms,
    build_allowed_mentions,
    chunk_mention_user_ids,
    _ejson_unix_sec,
    _set_timed_footer,
    _var_unix_sec,
    escape_markdown_link_label,
    fmt_num,
    format_mentions,
    format_user_display,
    is_special_account_id,
)
from acgnbot.logsetup import log
from acgnbot.vip_alerts import run_vip_watch_cycle
from ddp_client import BASE_URL

if TYPE_CHECKING:
    from typing import Protocol
    from acgnbot.protocols import BotHost

    class _RealtimeDispatcherHost(BotHost, Protocol):
        async def _dispatch_market_event_notice(self, event_type: str, trigger_kind: str, begin_sec: int | None, end_sec: int | None, snapshot: dict, lead_minutes: int | None = None, is_catchup: bool = False) -> None: ...
        def _get_delivery_lock(self, lock_key: str) -> asyncio.Lock: ...
        def _get_market_window_leads(self, event_type: str) -> set[int]: ...
        def _get_user_delivery_locks(self, user_ids: list[int] | set[int] | tuple[int, ...]) -> list[asyncio.Lock]: ...
        def _install_market_window_reminder_tasks(self, event_type: str, begin_sec: int | None, end_sec: int | None, lead_set: set[int]) -> None: ...
        def _load_log_watermarks(self) -> dict[str, dict]: ...
        def _load_market_begins(self) -> dict[str, int]: ...
        def _merge_market_begins(self, updates: dict[str, int]) -> dict[str, int]: ...
        async def _on_realtime_company_changed_locked(self, cid: str, company: dict, old_last: int | None, old_list: int | None) -> None: ...
        async def _on_realtime_order_added(self, order: dict) -> bool: ...
        async def _on_realtime_order_cancelled(self, cancel_log: dict) -> bool: ...
        async def _on_realtime_trade_added(self, trade_log: dict) -> bool: ...
        @staticmethod
        def _order_passes_sub_start_watermark(order_sub_starts: dict[str, Any], channel_id: int, user_id: int, order_side: str, order_created_ms: int) -> bool: ...
        def _record_log_watermark(self, cid: str, kind: str, doc_id: str | None = None, created_ms: int | None = None, advance_ms: bool = True) -> None: ...
        async def _retry_pending_deliveries(self) -> None: ...
        def _save_log_watermarks(self, watermarks: dict[str, dict]) -> None: ...
        def _save_market_begins(self, begins: dict[str, int]) -> None: ...
        def _schedule_market_window_reminder(self, event_type: str, begin_sec: int | None, end_sec: int | None) -> None: ...
        async def _schedule_market_window_reminder_async(self, event_type: str, begin_sec: int | None, end_sec: int | None) -> None: ...
        async def _send_catchup_overflow_summary(self, *, cid: str, kind: str, overflow_count: int, may_have_more: bool, cutoff_ms: int, first_overflow_id: str, cancel_side: str = "", overflow_items: tuple[tuple[str, int], ...] = (), oldest_log_ms: int = 0) -> None: ...
        async def _send_channel_notification(self, channel_id: int, *, content: str | None = None, embed: discord.Embed, allowed_mentions: discord.AllowedMentions | None = None, max_attempts: int = 3, recipient_user_ids: list[int] | None = None, content_without_mentions: str | None = None) -> tuple[discord.Message | None, str]: ...
        @staticmethod
        def _trade_passes_sub_start_watermark(trade_sub_starts: dict[str, Any], channel_id: int, user_id: int, total_money: int, trade_created_ms: int) -> bool: ...


def _resolve_order_sub_start_cutoff_ms(
    order_sub_starts: dict[str, Any],
    channel_id: int,
    user_id: int,
    order_side: str,
) -> int:
    """回傳指定 (channel_id, user_id) 在特定買賣方向上的個別訂閱起始水位（毫秒，無限制則回傳 0）。"""
    if not order_sub_starts:
        return 0
    rule = order_sub_starts.get(f"{channel_id}:{user_id}")
    if rule is None:
        return 0
    if isinstance(rule, dict):
        if order_side in ("buy", "sell"):
            return int(rule.get(order_side) or 0)
        return max(
            int(rule.get("buy") or 0),
            int(rule.get("sell") or 0),
            int(rule.get(order_side) or 0) if order_side else 0,
        )
    return int(rule or 0)


def _parse_cancel_log_payload(cancel_log: dict) -> tuple[str, Any, int]:
    """解析 companyLog『取消下單』紀錄中的買賣方向（'buy' | 'sell' | ''）、單價與股數。"""
    raw_data = cancel_log.get("data")
    data = raw_data if isinstance(raw_data, dict) else {}
    raw_type = str(data.get("orderType") or data.get("type") or "").strip()
    if raw_type in ("購入", "買入", "買單", "buy", "BUY"):
        t_key = "buy"
    elif raw_type in ("賣出", "販賣", "賣單", "sell", "SELL"):
        t_key = "sell"
    else:
        t_key = ""
    price = data.get("price") if data.get("price") is not None else data.get("unitPrice")
    try:
        amount = max(0, int(data.get("amount") or 0))
    except (TypeError, ValueError):
        amount = 0
    return t_key, price, amount


class RealtimeDispatcherMixin:
    """ACGNStockBot 即時事件派發、頻道投遞、水位線與市場視窗提醒 Mixin。"""

    async def _retry_pending_deliveries(self: _RealtimeDispatcherHost) -> None:
        """從 SQLite 持久化送達佇列定期補發所有到期（next_retry_at <= now）的失敗通知，並每 6 小時清理超過 7 天的舊送達與掛單配對紀錄。"""
        try:
            now_ts = time.time()
            if (now_ts - self._last_delivery_prune_ts) >= 6 * 3600:
                self._last_delivery_prune_ts = now_ts
                try:
                    pruned = await self._run_db(self.store.prune_old_notification_deliveries, max_age_sec=7 * 86400)
                    if pruned > 0:
                        log.info("定期清理完成：已清除 %d 筆超過 7 天之舊通知送達／掛單配對紀錄", pruned)
                except Exception as prune_exc:
                    log.warning("定期清理舊通知與掛單配對紀錄失敗: %s", prune_exc)
                try:
                    await self.storyteller.prune_persisted_state()
                except Exception as ai_prune_exc:
                    log.warning("定期清理過期 AI 說書人冷卻紀錄失敗: %s", ai_prune_exc)
            await self._run_db(self.store.recover_expired_sending_deliveries)
            await self._run_db(self.store.expire_stale_pending_deliveries, max_age_sec=CATCHUP_MAX_AGE_SEC)
            due_rows = await self._run_db(
                self.store.list_due_pending_deliveries,
                max_age_sec=CATCHUP_MAX_AGE_SEC,
                limit=20,
            )
            if not due_rows:
                return
            for row in due_rows:
                ev_key = str(row["event_key"])
                ch_id = int(row["channel_id"])
                lock_key = f"{ev_key}#{ch_id}"
                if ev_key in self._in_flight_events or lock_key in self._in_flight_events:
                    continue
                async with self._get_delivery_lock(lock_key):
                    # 進鎖後原子認領 pending -> sending（附租約），並依最新訂閱表複查有效收件人
                    claimed = await self._run_db(self.store.claim_pending_delivery, ev_key, ch_id, lease_sec=60.0)
                    if not claimed:
                        continue
                    raw_payload = str(claimed.get("payload_json") or "")
                    if not raw_payload:
                        await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "dead_letter")
                        log.warning("通知 %s（頻道 %s）缺少持久化 payload，已轉為 dead_letter", ev_key, ch_id)
                        continue
                    try:
                        data = json.loads(raw_payload)
                        embed_dict = data.get("embed")
                        if not isinstance(embed_dict, dict):
                            raise ValueError("missing embed dict")
                        embed = discord.Embed.from_dict(embed_dict)
                        content = data.get("content")
                    except Exception as parse_exc:
                        await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "dead_letter")
                        log.warning("通知 %s（頻道 %s）payload 解析失敗，已轉為 dead_letter: %s", ev_key, ch_id, parse_exc)
                        continue

                    active_recips_for_send: list[int] | None = None
                    base_content_for_send: str | None = (
                        data.get("content_without_mentions")
                        if isinstance(data.get("content_without_mentions"), str)
                        else None
                    )
                    try:
                        recips = data.get("recipient_user_ids")
                        if isinstance(recips, list):
                            norm_recips = [int(x) for x in recips if str(x).isdigit()]
                            mem_bl = getattr(self, "blacklisted_user_ids", set())
                            db_bl = await self._run_db(self.store.list_blacklisted_user_ids)
                            all_bl = mem_bl | db_bl
                            if bool(data.get("skip_subscription_recheck")):
                                active_recips = [u for u in norm_recips if u not in all_bl]
                            else:
                                active_list = await self._run_db(
                                    self.store.filter_active_recipients_for_event,
                                    ev_key,
                                    ch_id,
                                    norm_recips,
                                )
                                active_recips = [u for u in active_list if u not in all_bl]
                            if not active_recips:
                                await self._run_db(self.store.delete_pending_delivery, ev_key, ch_id)
                                continue
                            active_recips_for_send = active_recips
                            if active_recips != norm_recips:
                                mention_str = format_mentions(active_recips)
                                if base_content_for_send is not None:
                                    content = f"{base_content_for_send} {mention_str}".strip() if base_content_for_send else mention_str
                                else:
                                    content = _build_push_content(embed, mention_str)
                    except Exception as db_exc:
                        # SQLite 暫時性錯誤不得誤判為 payload 損壞，也不得消耗 Discord 發送重試額度
                        log.warning("通知 %s（頻道 %s）查詢有效收件人時資料庫暫時失敗，保留待重試: %s", ev_key, ch_id, db_exc)
                        try:
                            await self._run_db(
                                self.store.release_sending_delivery_without_penalty,
                                ev_key,
                                ch_id,
                                retry_delay_sec=30.0,
                            )
                        except Exception:
                            pass
                        continue

                    self._in_flight_events.add(lock_key)
                    try:
                        _, send_status = await self._send_channel_notification(
                            ch_id,
                            content=content,
                            embed=embed,
                            allowed_mentions=build_allowed_mentions(active_recips_for_send),
                            recipient_user_ids=active_recips_for_send,
                            content_without_mentions=base_content_for_send,
                        )
                        if send_status == "ok":
                            await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "delivered")
                            log.info("背景補發成功：%s → 頻道 %s", ev_key, ch_id)
                        elif send_status == "cancelled":
                            await self._run_db(self.store.delete_pending_delivery, ev_key, ch_id)
                        elif send_status == "permanent":
                            await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "permanent")
                            log.warning("背景補發頻道 %s 永久失效（403/404），停止重試 (%s)", ch_id, ev_key)
                        else:
                            final_st = await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "pending")
                            if final_st == "dead_letter":
                                log.warning("通知 %s（頻道 %s）已達重試上限，轉為 dead_letter", ev_key, ch_id)
                    finally:
                        self._in_flight_events.discard(lock_key)
        except Exception as exc:
            log.warning("背景補發 pending 通知時發生錯誤: %s", exc)

    @tasks.loop(seconds=SCHEDULE_CHECK_SECONDS)
    async def scheduled_push_loop(self: _RealtimeDispatcherHost) -> None:
        try:
            await self._run_db(self.store.set_meta, "last_alive_ts", str(int(time.time())))
            self._write_health_status()
            await self._retry_pending_deliveries()
            due_subs = await self._run_db(self.store.list_due_scheduled_subs)
            if not due_subs:
                return

            log.info("定時推播檢查：發現 %d 筆到期訂閱。", len(due_subs))
            by_company: dict[str, list] = defaultdict(list)
            for sub in due_subs:
                by_company[sub.company_id].append(sub)

            for cid, subs in by_company.items():
                try:
                    company = self.realtime.get_company_snapshot(cid) or await self.api.get_company_detail(cid, use_cache=False)
                    if not company:
                        log.warning("定時推播略過：找不到公司資料 (%s)", cid)
                        continue

                    try:
                        vip_extra = await self.api.get_company_vip_extra_shares(cid, use_cache=True)
                    except Exception as vip_exc:
                        log.warning("定時推播取得 VIP 加權失敗 (%s)，改以 0 繼續推播: %s", cid, vip_exc)
                        vip_extra = 0.0

                    embed = build_company_embed(
                        company,
                        title_prefix="[定時推播] ",
                        vip_level=0,
                        vip_extra_shares=vip_extra,
                    )

                    by_channel: dict[int, list] = defaultdict(list)
                    for sub in subs:
                        by_channel[sub.channel_id].append(sub)

                    mem_bl = getattr(self, "blacklisted_user_ids", set())
                    db_bl = await self._run_db(self.store.list_blacklisted_user_ids)
                    all_bl = mem_bl | db_bl
                    for ch_id, ch_subs in by_channel.items():
                        active_subs = [s for s in ch_subs if s.user_id not in all_bl]
                        if not active_subs:
                            continue
                        try:
                            recip_ids = [s.user_id for s in active_subs]
                            mentions = format_mentions(recip_ids)
                            _, send_status = await self._send_channel_notification(
                                ch_id,
                                content=_build_push_content(embed, mentions),
                                embed=embed,
                                allowed_mentions=build_allowed_mentions(recip_ids),
                                recipient_user_ids=recip_ids,
                                content_without_mentions=_build_push_content(embed, ""),
                            )
                            if send_status == "ok":
                                log.info("定時推播已發送：公司=%s 頻道=%s 訂閱數=%d", cid, ch_id, len(active_subs))
                                for s in active_subs:
                                    await self._run_db(self.store.mark_scheduled_sent, s.channel_id, s.user_id, cid)
                            else:
                                log.warning("定時推播未成功送達（%s）：公司=%s 頻道=%s，保留到期狀態待下次重試", send_status, cid, ch_id)
                        except Exception as ch_exc:
                            log.warning("定時推播發送至頻道 %s 失敗 (%s): %s", ch_id, cid, ch_exc)
                except Exception as exc:
                    log.warning("定時推播失敗 (%s): %s", cid, exc)
                await asyncio.sleep(3.5)
        except Exception as outer_exc:
            log.exception("scheduled_push_loop 發生未預期例外: %s", outer_exc)

    @scheduled_push_loop.before_loop
    async def before_scheduled_push(self: _RealtimeDispatcherHost) -> None:
        await self.wait_until_ready()

    @tasks.loop(minutes=VIP_WATCH_MINUTES)
    async def vip_watch_loop(self: _RealtimeDispatcherHost) -> None:
        """定期輪詢 VIP 實際升級／Lv.5 降級、公司 Lv.5 名單異動與第 7 名專屬全數 Lv.4 威脅提醒。"""
        try:
            await run_vip_watch_cycle()
        except Exception as exc:
            log.exception("vip_watch_loop 發生未預期例外: %s", exc)

    @vip_watch_loop.before_loop
    async def before_vip_watch(self: _RealtimeDispatcherHost) -> None:
        await self.wait_until_ready()
        # 啟動後稍候 30 秒再啟動首次 VIP 輪詢，避免與啟動階段 DDP 訂閱與排行榜同步競爭配額
        await asyncio.sleep(30.0)

    # ---------- 即時長連線回呼 1：股價更新 + 指定價位達標（毫秒級推播，0 重複訂閱） ----------
    async def _on_realtime_company_changed(
        self: _RealtimeDispatcherHost,
        company: dict,
        old_last: int | None,
        old_list: int | None,
    ) -> None:
        cid = str(company.get("_id") or "")
        if not cid:
            return
        # 依公司 ID 串行化處理，避免多 worker 並行時較舊事件晚完成而倒退覆寫 SQLite 價格快照
        async with self._company_price_locks[cid]:
            await self._on_realtime_company_changed_locked(cid, company, old_last, old_list)

    async def _on_realtime_company_changed_locked(
        self: _RealtimeDispatcherHost,
        cid: str,
        company: dict,
        old_last: int | None,
        old_list: int | None,
    ) -> None:
        try:
            new_last = company.get("lastPrice")
            new_list = company.get("listPrice")

            # 同步更新公司下拉選單快取中的即時價格
            for item in self.company_catalog:
                if item.get("_id") == cid:
                    item["lastPrice"] = new_last
                    item["listPrice"] = new_list
                    if company.get("totalValue") is not None:
                        item["totalValue"] = company.get("totalValue")
                    break

            price_subs = [
                a for a in await self._run_db(self.store.list_all_price_alerts) if a.company_id == cid
            ]
            target_subs = [
                t for t in await self._run_db(self.store.list_all_target_price_alerts) if t.company_id == cid
            ]
            if not price_subs and not target_subs:
                return

            # 1) 股價變動通知（精簡卡片：只顯示價格變動與漲跌幅，不重複輸出完整公司資料）
            changed_subs = [
                s for s in price_subs if (s.last_price != new_last or s.list_price != new_list)
            ]
            if changed_subs:
                ref = changed_subs[0]
                cname = company.get("companyName") or ref.company_name or cid

                def _fmt_price_delta(old_v: int | None, new_v: int | None) -> str:
                    if old_v is None or new_v is None or old_v == new_v:
                        return ""
                    diff = new_v - old_v
                    sign = "+" if diff > 0 else ""
                    if old_v > 0:
                        pct = diff / old_v * 100.0
                        return f"（`{sign}{fmt_num(diff)}` / `{sign}{pct:.1f}%`）"
                    return f"（`{sign}{fmt_num(diff)}`）"

                diff_last = (
                    (new_last - ref.last_price)
                    if (new_last is not None and ref.last_price is not None)
                    else 0
                )
                diff_list = (
                    (new_list - ref.list_price)
                    if (new_list is not None and ref.list_price is not None)
                    else 0
                )
                trend = diff_last if diff_last != 0 else diff_list
                if trend > 0:
                    icon, color = "📈", discord.Color.green()
                elif trend < 0:
                    icon, color = "📉", discord.Color.red()
                else:
                    icon, color = "📊", discord.Color.gold()

                embed = discord.Embed(
                    title=f"{icon} [股價即時更新] {cname}",
                    url=f"{BASE_URL}/company/detail/{cid}",
                    description=(
                        f"• 最後價格：`${fmt_num(ref.last_price)}` → **`${fmt_num(new_last)}`**"
                        f"{_fmt_price_delta(ref.last_price, new_last)}\n"
                        f"• 參考價格：`${fmt_num(ref.list_price)}` → **`${fmt_num(new_list)}`**"
                        f"{_fmt_price_delta(ref.list_price, new_list)}"
                    ),
                    color=color,
                )
                pic = company.get("pictureSmall") or company.get("pictureBig")
                if pic:
                    embed.set_thumbnail(url=pic)
                _set_timed_footer(embed, f"Company ID: {cid}")

                by_channel: dict[int, list] = defaultdict(list)
                for sub in changed_subs:
                    by_channel[sub.channel_id].append(sub)

                price_event_key = f"price:{cid}:{ref.last_price}->{new_last}:{ref.list_price}->{new_list}:{int(time.time() * 1000)}"
                for ch_id, ch_subs in by_channel.items():
                    mentions = format_mentions([s.user_id for s in ch_subs])
                    recip_ids = [s.user_id for s in ch_subs]
                    _, send_status = await self._deliver_to_channel(
                        price_event_key,
                        ch_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=build_allowed_mentions(recip_ids),
                        recipient_user_ids=recip_ids,
                    )
                    if send_status == "permanent":
                        log.warning("即時股價通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, cid)

                await self._run_db(self.store.update_price_alert_snapshot, cid, new_last, new_list)

            # 2) 指定價位達標通知
            need_resync = False
            vip_extra: float | None = None
            for alert in target_subs:
                current_val = new_last if alert.price_field == "lastPrice" else new_list
                if current_val is None:
                    continue

                hit = (
                    current_val >= alert.target_price
                    if alert.direction == "above"
                    else current_val <= alert.target_price
                )

                if hit and not alert.triggered:
                    if vip_extra is None:
                        try:
                            vip_extra = await self.api.get_company_vip_extra_shares(cid, use_cache=True)
                        except Exception:
                            vip_extra = 0.0
                    field_name = PRICE_FIELD_LABEL.get(alert.price_field, alert.price_field)
                    dir_name = DIRECTION_LABEL.get(alert.direction, alert.direction)
                    embed = build_company_embed(
                        company,
                        title_prefix="[指定價位達標] ",
                        vip_level=0,
                        vip_extra_shares=vip_extra,
                    )
                    embed.color = (
                        discord.Color.green() if alert.direction == "above" else discord.Color.red()
                    )
                    embed.description = (
                        f"觸發條件：{field_name} **{dir_name} `${fmt_num(alert.target_price)}`**\n"
                        f"目前 {field_name}：**`${fmt_num(current_val)}`**"
                        + ("（單次觸發，已自動移除此提醒）" if alert.one_shot else "（持續監控中）")
                    )
                    mentions = format_mentions([alert.user_id])
                    target_event_key = f"target:{alert.id}:{current_val}:{int(time.time() * 1000)}"
                    _, send_status = await self._deliver_to_channel(
                        target_event_key,
                        alert.channel_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=build_allowed_mentions([alert.user_id]),
                        recipient_user_ids=[alert.user_id],
                        skip_subscription_recheck=bool(alert.one_shot),
                    )
                    if send_status == "permanent":
                        log.warning("指定價位通知頻道 %s 無法存取（已刪除或無權限）(%s)", alert.channel_id, cid)
                    if alert.one_shot:
                        await self._run_db(self.store.delete_target_price_alert_by_id, alert.id)
                        need_resync = True
                    else:
                        await self._run_db(self.store.set_target_price_triggered, alert.id, True)
                elif not hit and alert.triggered:
                    await self._run_db(self.store.set_target_price_triggered, alert.id, False)

            if need_resync:
                await self.sync_realtime_watchers()
        except Exception as exc:
            log.warning("處理即時股價事件失敗 (%s): %s", cid, exc)

    # ---------- 即時長連線回呼 2：新買賣單推播 ----------
    # ---------- 斷線／重啟通知補回水位管理 ----------
    def _load_log_watermarks(self: _RealtimeDispatcherHost) -> dict[str, dict]:
        raw = self.store.get_meta("catchup_log_watermarks")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_log_watermarks(self: _RealtimeDispatcherHost, watermarks: dict[str, dict]) -> None:
        try:
            self.store.set_meta(
                "catchup_log_watermarks",
                json.dumps(watermarks, ensure_ascii=False, separators=(",", ":")),
            )
        except Exception as exc:
            log.warning("儲存通知補回水位失敗: %s", exc)

    def _record_log_watermark(
        self: _RealtimeDispatcherHost,
        cid: str,
        kind: str,  # "order" | "trade"
        doc_id: str | None = None,
        created_ms: int | None = None,
        advance_ms: bool = True,
    ) -> None:
        if not cid:
            return
        with self._get_meta_json_lock():
            wm = self._load_log_watermarks()
            entry = wm.get(cid)
            if not isinstance(entry, dict):
                entry = {"last_order_ms": 0, "last_trade_ms": 0, "seen_ids": []}
            if advance_ms:
                ts_ms = int(created_ms or 0) or int(time.time() * 1000)
                key_ms = "last_order_ms" if kind == "order" else "last_trade_ms"
                if ts_ms > int(entry.get(key_ms) or 0):
                    entry[key_ms] = ts_ms
            if doc_id:
                seen = [str(x) for x in (entry.get("seen_ids") or []) if x]
                if doc_id not in seen:
                    seen.append(doc_id)
                entry["seen_ids"] = seen[-40:]
            if advance_ms:
                # 僅清理明顯早於公司共用水位（超過 5 分鐘緩衝）的個別訂閱起始水位，避免延遲抵達的即時事件繞過保護
                cur_ms = int(entry.get("last_order_ms" if kind == "order" else "last_trade_ms") or 0)
                prune_before = cur_ms - 300_000
                sub_key = "order_sub_starts" if kind == "order" else "trade_sub_starts"
                sub_map = entry.get(sub_key)
                if isinstance(sub_map, dict) and prune_before > 0:
                    pruned_map: dict[str, Any] = {}
                    for k, v in sub_map.items():
                        if isinstance(v, dict):
                            if kind == "order":
                                kept_sides = {
                                    s: int(ts)
                                    for s, ts in v.items()
                                    if int(ts or 0) > prune_before
                                }
                                if kept_sides:
                                    pruned_map[k] = kept_sides
                            else:
                                if int(v.get("start_ms") or 0) > prune_before:
                                    pruned_map[k] = v
                        elif int(v or 0) > prune_before:
                            pruned_map[k] = int(v)
                    if pruned_map:
                        entry[sub_key] = pruned_map
                    else:
                        entry.pop(sub_key, None)
            wm[cid] = entry
            self._save_log_watermarks(wm)

    def _record_subscriber_start_watermarks(
        self: _RealtimeDispatcherHost,
        cid: str,
        kind: str,  # "order" | "trade"
        rules: dict[tuple[int, int], Any],
        start_ms: int,
        *,
        advance_company_if_empty: bool = False,
    ) -> None:
        """記錄個別訂閱者 (channel_id, user_id) 的訂閱／範圍擴大起始水位，避免覆寫公司共用水位。"""
        if not cid or not rules:
            return
        ts_ms = int(start_ms or 0) or int(time.time() * 1000)
        map_key = "order_sub_starts" if kind == "order" else "trade_sub_starts"
        comp_key = "last_order_ms" if kind == "order" else "last_trade_ms"
        with self._get_meta_json_lock():
            wm = self._load_log_watermarks()
            entry = wm.get(cid)
            if not isinstance(entry, dict):
                entry = {"last_order_ms": 0, "last_trade_ms": 0, "seen_ids": []}
            sub_map = entry.get(map_key)
            if not isinstance(sub_map, dict):
                sub_map = {}
            for (ch_id, uid), rule in rules.items():
                k = f"{int(ch_id)}:{int(uid)}"
                if kind == "order" and isinstance(rule, dict):
                    existing = sub_map.get(k)
                    merged = dict(existing) if isinstance(existing, dict) else (
                        {"buy": int(existing), "sell": int(existing)} if existing else {}
                    )
                    for side, side_ts in rule.items():
                        if int(side_ts) > int(merged.get(side) or 0):
                            merged[side] = int(side_ts)
                    sub_map[k] = merged
                elif kind == "trade" and isinstance(rule, dict):
                    sub_map[k] = {
                        "start_ms": int(rule.get("start_ms") or ts_ms),
                        "prev_min_total": rule.get("prev_min_total"),
                    }
                else:
                    prev_val = int(sub_map.get(k) or 0) if not isinstance(sub_map.get(k), dict) else 0
                    if ts_ms > prev_val:
                        sub_map[k] = ts_ms
            entry[map_key] = sub_map
            if advance_company_if_empty and ts_ms > int(entry.get(comp_key) or 0):
                entry[comp_key] = ts_ms
            wm[cid] = entry
            self._save_log_watermarks(wm)

    @staticmethod
    def _order_passes_sub_start_watermark(
        order_sub_starts: dict[str, Any],
        channel_id: int,
        user_id: int,
        order_side: str,
        order_created_ms: int,
    ) -> bool:
        if not order_sub_starts or order_created_ms <= 0:
            return True
        cutoff = _resolve_order_sub_start_cutoff_ms(order_sub_starts, channel_id, user_id, order_side)
        return cutoff <= 0 or order_created_ms > cutoff

    @staticmethod
    def _trade_passes_sub_start_watermark(
        trade_sub_starts: dict[str, Any],
        channel_id: int,
        user_id: int,
        total_money: int,
        trade_created_ms: int,
    ) -> bool:
        if not trade_sub_starts or trade_created_ms <= 0:
            return True
        rule = trade_sub_starts.get(f"{channel_id}:{user_id}")
        if rule is None:
            return True
        if isinstance(rule, dict):
            start_ms = int(rule.get("start_ms") or 0)
            prev_min = rule.get("prev_min_total")
            if start_ms <= 0 or trade_created_ms > start_ms:
                return True
            return prev_min is not None and total_money >= int(prev_min)
        cutoff = int(rule or 0)
        return cutoff <= 0 or trade_created_ms > cutoff

    def _load_market_begins(self: _RealtimeDispatcherHost) -> dict[str, int]:
        raw = self.store.get_meta("catchup_market_begins")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return {str(k): int(v) for k, v in data.items() if v} if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_market_begins(self: _RealtimeDispatcherHost, begins: dict[str, int]) -> None:
        try:
            self.store.set_meta(
                "catchup_market_begins",
                json.dumps(begins, ensure_ascii=False, separators=(",", ":")),
            )
        except Exception as exc:
            log.warning("儲存系統事件水位失敗: %s", exc)

    def _merge_market_begins(self: _RealtimeDispatcherHost, updates: dict[str, int]) -> dict[str, int]:
        """在鎖內原子合併 catchup_market_begins，並強制同一事件鍵水位僅單調遞增，防止亂序回呼倒退覆蓋。"""
        with self._get_meta_json_lock():
            current = self._load_market_begins()
            changed = False
            for ev_key, ts in updates.items():
                val = int(ts)
                prev = int(current.get(ev_key, 0) or 0)
                if val > prev:
                    current[ev_key] = val
                    changed = True
            if changed:
                self._save_market_begins(current)
            return current

    async def _on_realtime_log_ready(self: _RealtimeDispatcherHost, cid: str, logs: list[dict]) -> None:
        """
        companyLog 訂閱就緒時，依 SQLite 水位時間戳自動補回斷線／重啟期間遺漏的：
        1) 新買賣單（含公司釋股）
        2) 即時成交紀錄
        僅補回 CATCHUP_MAX_AGE_SEC（6 小時）內且未通知過的紀錄，避免首次訂閱或長時關機洗版。
        """
        try:
            now_ms = int(time.time() * 1000)
            min_allowed_ms = now_ms - CATCHUP_MAX_AGE_SEC * 1000
            wm = await self._run_db(self._load_log_watermarks)
            entry = wm.get(cid) if isinstance(wm.get(cid), dict) else {}
            seen_ids = set(str(x) for x in (entry.get("seen_ids") or []))
            last_order_ms = int(entry.get("last_order_ms") or 0)
            last_trade_ms = int(entry.get("last_trade_ms") or 0)

            order_subs_for_cid = [s for s in await self._run_db(self.store.list_all_order_alerts) if s.company_id == cid]
            has_order_sub = bool(order_subs_for_cid)
            has_trade_sub = any(s.company_id == cid for s in await self._run_db(self.store.list_all_trade_alerts))

            # 若離線期間熱門股超過預設 30 筆 companyLog 視窗，最多向後補查 1 頁（offset=30，共約 60 筆）
            extra_page_failed = False
            active_cutoffs = []
            if has_order_sub and last_order_ms > 0:
                active_cutoffs.append(max(last_order_ms, min_allowed_ms))
            if has_trade_sub and last_trade_ms > 0:
                active_cutoffs.append(max(last_trade_ms, min_allowed_ms))
            if active_cutoffs and len(logs) >= 28:
                earliest_cutoff = min(active_cutoffs)
                oldest_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                if oldest_ms > earliest_cutoff:
                    try:
                        extra_logs = await self.api.get_company_logs_page(cid, offset=30)
                        if extra_logs:
                            merged_by_id = {str(d.get("_id") or ""): d for d in logs if d.get("_id")}
                            for ed in extra_logs:
                                eid = str(ed.get("_id") or "")
                                if eid and eid not in merged_by_id:
                                    merged_by_id[eid] = ed
                            logs = sorted(
                                merged_by_id.values(),
                                key=lambda d: _ejson_unix_ms(d.get("createdAt")),
                            )
                    except Exception as page_exc:
                        extra_page_failed = True
                        log.debug("補查公司 %s 較早一頁 companyLog 失敗，沿用預設 30 筆視窗並保留水位: %s", cid, page_exc)

            # 1) 補回新買賣單（含公司釋股）
            if has_order_sub:
                order_catchup_ok = True
                order_catchup_max_ms = now_ms
                if last_order_ms > 0:
                    cutoff_o = max(last_order_ms, min_allowed_ms)
                    missed_orders: list[dict] = []
                    for doc in logs:
                        ltype = doc.get("logType")
                        if ltype not in ("購買下單", "販賣下單", "公司釋股"):
                            continue
                        doc_id = str(doc.get("_id") or "")
                        synth_id = f"log:{doc_id}"
                        doc_ms = _ejson_unix_ms(doc.get("createdAt"))
                        order_catchup_max_ms = max(order_catchup_max_ms, doc_ms)
                        has_pending = doc_id and doc_ms >= min_allowed_ms and (await self._run_db(self.store.has_pending_delivery, f"order:{cid}:{synth_id}"))
                        if not doc_id or (not has_pending and (doc_ms <= cutoff_o or synth_id in seen_ids)):
                            continue
                        if ltype == "公司釋股":
                            uid = "!system"
                        else:
                            raw_uids = doc.get("userId")
                            uid = raw_uids[0] if isinstance(raw_uids, list) and raw_uids else str(raw_uids or "")
                        data = doc.get("data") or {}
                        missed_orders.append(
                            {
                                "_id": synth_id,
                                "companyId": cid,
                                "orderType": "購入" if ltype == "購買下單" else "賣出",
                                "userId": str(uid),
                                "unitPrice": data.get("price"),
                                "amount": data.get("amount", 0),
                                "done": 0,
                                "createdAt": doc.get("createdAt"),
                                "_source": "log",
                                "_catchup": True,
                                "_preserve_watermark": True,
                            }
                        )
                    for item in missed_orders[-CATCHUP_MAX_ITEMS_PER_COMPANY:]:
                        if not await self._on_realtime_order_added(item):
                            order_catchup_ok = False
                    if len(missed_orders) > CATCHUP_MAX_ITEMS_PER_COMPANY:
                        overflow_orders = missed_orders[:-CATCHUP_MAX_ITEMS_PER_COMPANY]
                        oldest_log_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                        may_have_more = extra_page_failed or (len(logs) >= 58 and oldest_log_ms > cutoff_o)
                        await self._send_catchup_overflow_summary(
                            cid=cid,
                            kind="order",
                            overflow_count=len(overflow_orders),
                            may_have_more=may_have_more,
                            cutoff_ms=cutoff_o,
                            first_overflow_id=str(overflow_orders[0].get("_id") or ""),
                        )
                # 1b) 補回玩家主動撤單（僅限開啟 watch_cancel 的訂閱者，依買／賣方向獨立計數與補發）
                cancel_subs_for_cid = [s for s in order_subs_for_cid if s.watch_cancel]
                if cancel_subs_for_cid and last_order_ms > 0:
                    cutoff_c = max(last_order_ms, min_allowed_ms)
                    raw_o_starts_c = entry.get("order_sub_starts") if isinstance(entry, dict) else None
                    order_sub_starts_c: dict[str, Any] = raw_o_starts_c if isinstance(raw_o_starts_c, dict) else {}
                    missed_cancels_by_side: dict[str, list[dict]] = {
                        "buy": [],
                        "sell": [],
                        "unknown": [],
                    }
                    for doc in logs:
                        if doc.get("logType") != "取消下單":
                            continue
                        doc_id = str(doc.get("_id") or "")
                        cancel_seen_id = f"cancel:{doc_id}"
                        doc_ms = _ejson_unix_ms(doc.get("createdAt"))
                        order_catchup_max_ms = max(order_catchup_max_ms, doc_ms)
                        t_key_c, price_c, amount_c = _parse_cancel_log_payload(doc)
                        if price_c is None and amount_c <= 0:
                            continue
                        side_key = t_key_c or "unknown"
                        has_eligible_sub = any(
                            (s.watch_type == "both" or (t_key_c and s.watch_type == t_key_c))
                            and self._order_passes_sub_start_watermark(
                                order_sub_starts_c, s.channel_id, s.user_id, t_key_c, doc_ms
                            )
                            for s in cancel_subs_for_cid
                        )
                        if not has_eligible_sub:
                            continue
                        has_pending = (
                            doc_id
                            and doc_ms >= min_allowed_ms
                            and (
                                await self._run_db(
                                    self.store.has_pending_delivery,
                                    f"cancel:{cid}:{side_key}:{doc_id}",
                                )
                                or await self._run_db(
                                    self.store.has_pending_delivery,
                                    f"cancel:{cid}:{doc_id}",
                                )
                            )
                        )
                        if not doc_id or (not has_pending and (doc_ms <= cutoff_c or cancel_seen_id in seen_ids)):
                            continue
                        item = dict(doc)
                        item["_catchup"] = True
                        item["_preserve_watermark"] = True
                        missed_cancels_by_side[side_key].append(item)

                    to_replay_cancels: list[dict] = []
                    for side_key in ("buy", "sell", "unknown"):
                        side_items = missed_cancels_by_side[side_key]
                        if side_items:
                            to_replay_cancels.extend(side_items[-CATCHUP_MAX_ITEMS_PER_COMPANY:])
                    to_replay_cancels.sort(key=lambda d: _ejson_unix_ms(d.get("createdAt")))
                    for item in to_replay_cancels:
                        if not await self._on_realtime_order_cancelled(item):
                            order_catchup_ok = False

                    oldest_log_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                    may_have_more_c = extra_page_failed or (len(logs) >= 58 and oldest_log_ms > cutoff_c)
                    for side_key in ("buy", "sell", "unknown"):
                        side_items = missed_cancels_by_side[side_key]
                        if len(side_items) > CATCHUP_MAX_ITEMS_PER_COMPANY:
                            overflow_cancels = side_items[:-CATCHUP_MAX_ITEMS_PER_COMPANY]
                            ovf_tuples = tuple(
                                (str(d.get("_id") or ""), _ejson_unix_ms(d.get("createdAt")))
                                for d in overflow_cancels
                            )
                            await self._send_catchup_overflow_summary(
                                cid=cid,
                                kind="cancel",
                                overflow_count=len(overflow_cancels),
                                may_have_more=may_have_more_c,
                                cutoff_ms=cutoff_c,
                                first_overflow_id=str(overflow_cancels[0].get("_id") or ""),
                                cancel_side=side_key,
                                overflow_items=ovf_tuples,
                                oldest_log_ms=oldest_log_ms,
                            )
                if order_catchup_ok and not extra_page_failed:
                    await self._run_db(self._record_log_watermark, cid, "order", created_ms=order_catchup_max_ms)

            # 2) 補回即時成交
            if has_trade_sub:
                trade_catchup_ok = True
                if last_trade_ms > 0:
                    cutoff_t = max(last_trade_ms, min_allowed_ms)
                    missed_trades: list[dict] = []
                    for doc in logs:
                        if doc.get("logType") != "交易紀錄":
                            continue
                        doc_id = str(doc.get("_id") or "")
                        doc_ms = _ejson_unix_ms(doc.get("createdAt"))
                        has_pending = doc_id and doc_ms >= min_allowed_ms and (await self._run_db(self.store.has_pending_delivery, f"trade:{cid}:{doc_id}"))
                        if not doc_id or (not has_pending and (doc_ms <= cutoff_t or doc_id in seen_ids)):
                            continue
                        item = dict(doc)
                        item["_catchup"] = True
                        item["_preserve_watermark"] = extra_page_failed
                        missed_trades.append(item)
                    for item in missed_trades[-CATCHUP_MAX_ITEMS_PER_COMPANY:]:
                        if not await self._on_realtime_trade_added(item):
                            trade_catchup_ok = False
                    if len(missed_trades) > CATCHUP_MAX_ITEMS_PER_COMPANY:
                        overflow_trades = missed_trades[:-CATCHUP_MAX_ITEMS_PER_COMPANY]
                        oldest_log_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                        may_have_more = extra_page_failed or (len(logs) >= 58 and oldest_log_ms > cutoff_t)
                        await self._send_catchup_overflow_summary(
                            cid=cid,
                            kind="trade",
                            overflow_count=len(overflow_trades),
                            may_have_more=may_have_more,
                            cutoff_ms=cutoff_t,
                            first_overflow_id=str(overflow_trades[0].get("_id") or ""),
                        )
                if trade_catchup_ok and not extra_page_failed:
                    await self._run_db(self._record_log_watermark, cid, "trade", created_ms=now_ms)
        except Exception as exc:
            log.warning("補回公司 %s 斷線期間掛單／成交紀錄失敗: %s", cid, exc)

    async def _send_catchup_overflow_summary(
        self: _RealtimeDispatcherHost,
        *,
        cid: str,
        kind: str,
        overflow_count: int,
        may_have_more: bool,
        cutoff_ms: int,
        first_overflow_id: str,
        cancel_side: str = "",
        overflow_items: tuple[tuple[str, int], ...] = (),
        oldest_log_ms: int = 0,
    ) -> None:
        """當斷線補發事件超過單公司防洗版上限（8 筆）時，補發一張精簡摘要卡提示訂閱者尚有較舊紀錄未逐筆展開。"""
        if overflow_count <= 0:
            return
        if kind == "order":
            subs = [s for s in await self._run_db(self.store.list_all_order_alerts) if s.company_id == cid]
            kind_label = "新買賣單"
        elif kind == "cancel":
            all_cancel_subs = [
                s for s in await self._run_db(self.store.list_all_order_alerts) if s.company_id == cid and s.watch_cancel
            ]
            if cancel_side == "buy":
                subs = [s for s in all_cancel_subs if s.watch_type in ("both", "buy")]
                kind_label = "買單撤單紀錄"
            elif cancel_side == "sell":
                subs = [s for s in all_cancel_subs if s.watch_type in ("both", "sell")]
                kind_label = "賣單撤單紀錄"
            elif cancel_side == "unknown":
                subs = [s for s in all_cancel_subs if s.watch_type == "both"]
                kind_label = "撤單紀錄"
            else:
                subs = all_cancel_subs
                kind_label = "撤單紀錄"
        else:
            subs = [s for s in await self._run_db(self.store.list_all_trade_alerts) if s.company_id == cid]
            kind_label = "即時成交紀錄"
        if not subs:
            return

        cname = subs[0].company_name

        def _build_overflow_embed(cnt: int, has_more: bool) -> discord.Embed:
            cnt_txt = f"至少 `{cnt}` 筆" if has_more else f"`{cnt}` 筆"
            emb = discord.Embed(
                title=f"[補發超額摘要] {cname}",
                url=f"{BASE_URL}/company/detail/{cid}",
                description=(
                    f"斷線／重啟期間此公司遺漏的{kind_label}超過防洗版上限；"
                    f"已逐筆補發最新 `{CATCHUP_MAX_ITEMS_PER_COMPANY}` 筆，另有 {cnt_txt} 較舊紀錄未逐筆展開。\n"
                    f"請點擊上方標題前往公司頁面查看完整紀錄。"
                ),
                color=discord.Color.orange(),
            )
            _set_timed_footer(emb, f"Company ID: {cid}")
            return emb

        if kind == "cancel" and overflow_items:
            wm_entry_ovf = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
            raw_o_starts_ovf = wm_entry_ovf.get("order_sub_starts") if isinstance(wm_entry_ovf, dict) else None
            order_sub_starts_ovf: dict[str, Any] = raw_o_starts_ovf if isinstance(raw_o_starts_ovf, dict) else {}
            side_for_wm = cancel_side if cancel_side in ("buy", "sell") else ""
            total_ovf = len(overflow_items)
            grouped_cancel: dict[tuple[int, int, str, bool], list] = defaultdict(list)
            for s in subs:
                sub_cutoff = _resolve_order_sub_start_cutoff_ms(
                    order_sub_starts_ovf, s.channel_id, s.user_id, side_for_wm
                )
                sub_ovf = [
                    (oid, oms)
                    for oid, oms in overflow_items
                    if oms <= 0 or sub_cutoff <= 0 or oms > sub_cutoff
                ]
                if not sub_ovf:
                    continue
                sub_count = len(sub_ovf)
                sub_first_id = sub_ovf[0][0]
                eff_cutoff = max(cutoff_ms, sub_cutoff)
                sub_may_have_more = (
                    bool(may_have_more)
                    and sub_count == total_ovf
                    and (oldest_log_ms <= 0 or oldest_log_ms > eff_cutoff)
                )
                grouped_cancel[(s.channel_id, sub_count, sub_first_id, sub_may_have_more)].append(s)

            for (ch_id, sub_count, sub_first_id, sub_may_have_more), ch_subs in grouped_cancel.items():
                grp_embed = _build_overflow_embed(sub_count, sub_may_have_more)
                mode_suffix = (
                    ":exact"
                    if (bool(may_have_more) and not sub_may_have_more and sub_count == total_ovf)
                    else ""
                )
                if cancel_side in ("buy", "sell", "unknown"):
                    grp_key = f"catchup_overflow:cancel:{cid}:{cancel_side}:{cutoff_ms}:{sub_first_id}{mode_suffix}"
                else:
                    grp_key = f"catchup_overflow:cancel:{cid}:{cutoff_ms}:{sub_first_id}{mode_suffix}"
                mentions = format_mentions([s.user_id for s in ch_subs])
                recip_ids = [s.user_id for s in ch_subs]
                await self._deliver_to_channel(
                    grp_key,
                    ch_id,
                    content=_build_push_content(grp_embed, mentions),
                    embed=grp_embed,
                    allowed_mentions=build_allowed_mentions(recip_ids),
                    recipient_user_ids=recip_ids,
                )
            return

        embed = _build_overflow_embed(overflow_count, bool(may_have_more))

        by_channel: dict[int, list] = defaultdict(list)
        for s in subs:
            by_channel[s.channel_id].append(s)

        if kind == "cancel" and cancel_side in ("buy", "sell", "unknown"):
            summary_key = f"catchup_overflow:cancel:{cid}:{cancel_side}:{cutoff_ms}:{first_overflow_id}"
        else:
            summary_key = f"catchup_overflow:{kind}:{cid}:{cutoff_ms}:{first_overflow_id}"
        for ch_id, ch_subs in by_channel.items():
            mentions = format_mentions([s.user_id for s in ch_subs])
            recip_ids = [s.user_id for s in ch_subs]
            await self._deliver_to_channel(
                summary_key,
                ch_id,
                content=_build_push_content(embed, mentions),
                embed=embed,
                allowed_mentions=build_allowed_mentions(recip_ids),
                recipient_user_ids=recip_ids,
            )

    def _get_user_delivery_locks(self: _RealtimeDispatcherHost, user_ids: list[int] | set[int] | tuple[int, ...]) -> list[asyncio.Lock]:
        """以固定 64 條 User ID 條紋鎖池回傳遞增排序後的鎖清單，協調黑名單操作與在途發送並避免死鎖。"""
        stripes = getattr(self, "_user_delivery_lock_stripes", None)
        if not stripes:
            stripes = tuple(asyncio.Lock() for _ in range(64))
            self._user_delivery_lock_stripes = stripes
        indices = sorted({int(u) % len(stripes) for u in user_ids if int(u) > 0})
        return [stripes[i] for i in indices]

    async def add_user_to_blacklist_and_sync(
        self: _RealtimeDispatcherHost,
        target_id: int,
        *,
        reason: str = "",
        added_by: int = 0,
        clear_subs: bool = True,
    ) -> tuple[bool, int]:
        """將使用者加入黑名單、清理待發佇列並等待該使用者的在途發送鎖釋放，防止黑名單競態。"""
        is_new = await self._run_db(self.store.add_blacklisted_user, 
            target_id,
            reason=reason,
            added_by=added_by,
        )
        self.blacklisted_user_ids.add(target_id)
        removed_subs = 0
        try:
            if clear_subs:
                removed_subs = await self._run_db(self.store.remove_all_user_subscriptions, target_id)
                if removed_subs > 0:
                    await self.sync_realtime_watchers()
            else:
                await self._run_db(self.store.prune_user_from_pending_deliveries, target_id)
        finally:
            # 柵欄等待放進 finally：即使訂閱同步發生例外，仍必須等待該使用者的在途發送鎖結算
            async with contextlib.AsyncExitStack() as stack:
                for lock in self._get_user_delivery_locks([target_id]):
                    await stack.enter_async_context(lock)
        return is_new, removed_subs

    async def _send_channel_notification(
        self: _RealtimeDispatcherHost,
        channel_id: int,
        *,
        content: str | None = None,
        embed: discord.Embed,
        allowed_mentions: discord.AllowedMentions | None = None,
        max_attempts: int = 3,
        recipient_user_ids: list[int] | None = None,
        content_without_mentions: str | None = None,
    ) -> tuple[discord.Message | None, str]:
        """發送頻道通知，區分永久失效（403/404）、已取消（黑名單阻斷）與暫時性失敗（自動短退避重試）。
        每次實際呼叫 channel.send() 前皆於使用者鎖內複核黑名單，避免黑名單與在途發送競態。
        回傳 (message_or_none, status)，status 為 'ok' | 'cancelled' | 'permanent' | 'transient'。
        """
        norm_recips: list[int] = (
            list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
            if recipient_user_ids is not None
            else []
        )
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            try:
                channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
                if not isinstance(channel, discord.abc.Messageable):
                    return (None, "permanent")
                extra_batches: list[list[int]] = []
                prefix_str = str(
                    content_without_mentions
                    if content_without_mentions is not None
                    else (embed.title or "")
                ).strip()
                async with contextlib.AsyncExitStack() as stack:
                    if norm_recips:
                        for lock in self._get_user_delivery_locks(norm_recips):
                            await stack.enter_async_context(lock)
                        mem_bl = getattr(self, "blacklisted_user_ids", set())
                        active_recips = [u for u in norm_recips if u not in mem_bl]
                        if not active_recips:
                            return (None, "cancelled")
                        batches = chunk_mention_user_ids(
                            active_recips,
                            title=prefix_str,
                            max_content_len=2000,
                            max_users_per_batch=80,
                        )
                        first_batch = batches[0] if batches else active_recips
                        extra_batches = batches[1:] if len(batches) > 1 else []
                        if extra_batches or active_recips != norm_recips or (content is not None and len(content) > 2000):
                            mention_str = format_mentions(first_batch)
                            if content_without_mentions is not None:
                                attempt_content = (
                                    f"{content_without_mentions} {mention_str}".strip()[:2000]
                                    if content_without_mentions
                                    else (mention_str[:2000] if mention_str else None)
                                )
                            else:
                                attempt_content = _build_push_content(embed, mention_str)
                        else:
                            attempt_content = content
                        effective_allowed_mentions = build_allowed_mentions(first_batch)
                    else:
                        attempt_content = content
                        raw_users = getattr(allowed_mentions, "users", None)
                        if raw_users is None and allowed_mentions is not None:
                            raw_users = getattr(allowed_mentions, "kwargs", {}).get("users")
                        if isinstance(raw_users, (list, tuple)):
                            effective_allowed_mentions = allowed_mentions
                        else:
                            effective_allowed_mentions = build_allowed_mentions([])
                    msg_obj = await channel.send(
                        content=attempt_content,
                        embed=embed,
                        allowed_mentions=effective_allowed_mentions,
                    )
                    for extra_batch in extra_batches:
                        extra_mentions = format_mentions(extra_batch)
                        if not extra_mentions:
                            continue
                        extra_content = (
                            f"{prefix_str} {extra_mentions}".strip()[:2000]
                            if prefix_str
                            else extra_mentions[:2000]
                        )
                        try:
                            await channel.send(
                                content=extra_content,
                                allowed_mentions=build_allowed_mentions(extra_batch),
                            )
                        except Exception as extra_exc:
                            log.warning("頻道 %s 分批補發 @通知失敗: %s", channel_id, extra_exc)
                return (msg_obj, "ok")
            except discord.NotFound as exc:
                err_code = getattr(exc, "code", None)
                if err_code in (None, 10003, 10004):
                    await self._cleanup_dead_channels(
                        [channel_id],
                        reason=f"discord_404_{err_code or 'unknown_channel'}",
                    )
                return (None, "permanent")
            except discord.Forbidden:
                return (None, "permanent")
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(1.0 * (2 ** attempt))
        log.warning("頻道 %s 通知重試 %d 次後仍暫時失敗: %s", channel_id, max_attempts, last_exc)
        return (None, "transient")

    def _get_delivery_lock(self: _RealtimeDispatcherHost, lock_key: str) -> asyncio.Lock:
        """以固定 256 條條紋鎖池提供單頻道送達序列化，避免鎖字典隨事件鍵無界增長。"""
        return self._delivery_lock_stripes[hash(lock_key) % len(self._delivery_lock_stripes)]

    async def _deliver_to_channel(
        self: _RealtimeDispatcherHost,
        event_key: str,
        channel_id: int,
        *,
        content: str | None = None,
        embed: discord.Embed,
        allowed_mentions: discord.AllowedMentions | None = None,
        recipient_user_ids: list[int] | None = None,
        skip_subscription_recheck: bool = False,
    ) -> tuple[discord.Message | None, str]:
        """統一單頻道發送、共用 (event_key, channel_id) 鎖定與 SQLite 持久化送達狀態寫入。"""
        if not event_key:
            return await self._send_channel_notification(
                channel_id,
                content=content,
                embed=embed,
                allowed_mentions=allowed_mentions,
            )

        lock_key = f"{event_key}#{channel_id}"
        async with self._get_delivery_lock(lock_key):
            if channel_id in (await self._run_db(self.store.get_delivered_channel_ids, event_key)):
                return (None, "ok")
            if recipient_user_ids is not None:
                uniq_recips = list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
                if uniq_recips:
                    mem_bl = getattr(self, "blacklisted_user_ids", set())
                    active_recips = [
                        u for u in await self._run_db(self.store.filter_active_recipients_for_event, event_key, channel_id, uniq_recips)
                        if u not in mem_bl
                    ]
                    if not active_recips:
                        return (None, "ok")
                    if active_recips != uniq_recips:
                        recipient_user_ids = active_recips
                        content = _build_push_content(embed, format_mentions(active_recips))
            self._in_flight_events.add(lock_key)
            try:
                msg_obj, send_status = await self._send_channel_notification(
                    channel_id,
                    content=content,
                    embed=embed,
                    allowed_mentions=allowed_mentions,
                    recipient_user_ids=recipient_user_ids,
                    content_without_mentions=_build_push_content(embed, ""),
                )
                if send_status == "ok":
                    await self._run_db(self.store.mark_notification_delivery, event_key, channel_id, "delivered")
                elif send_status == "cancelled":
                    await self._run_db(self.store.delete_pending_delivery, event_key, channel_id)
                    return (None, "ok")
                elif send_status == "permanent":
                    await self._run_db(self.store.mark_notification_delivery, event_key, channel_id, "permanent")
                else:
                    payload_obj: dict[str, Any] = {
                        "content": content,
                        "embed": embed.to_dict(),
                    }
                    if recipient_user_ids is not None:
                        uniq_recips = list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
                        payload_obj["recipient_user_ids"] = uniq_recips
                        payload_obj["content_without_mentions"] = _build_push_content(embed, "")
                    if skip_subscription_recheck:
                        payload_obj["skip_subscription_recheck"] = True
                    payload_json = json.dumps(
                        payload_obj,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    await self._run_db(self.store.mark_notification_delivery, 
                        event_key,
                        channel_id,
                        "pending",
                        payload_json=payload_json,
                    )
                return (msg_obj, send_status)
            finally:
                self._in_flight_events.discard(lock_key)

    async def _on_realtime_order_added(self: _RealtimeDispatcherHost, order: dict) -> bool:
        oid = str(order.get("_id") or "")
        cid = str(order.get("companyId") or "")
        otype_raw = order.get("orderType", "")
        t_key = "buy" if otype_raw == "購入" else ("sell" if otype_raw == "賣出" else "")
        if not oid or not cid or not t_key:
            return True
        event_key = f"order:{cid}:{oid}"

        source = str(order.get("_source") or "orders")
        uid = str(order.get("userId") or "")
        total_amount = max(0, int(order.get("amount", 0)))
        remain = max(0, total_amount - int(order.get("done", 0)))
        price = order.get("unitPrice")

        # 跨來源配對去重（companyOrders 與 companyLog 若在短時間內命中同一筆下單，僅通知一次）
        # 以訂單 createdAt 時差（±15 秒內，與 SQLite 持久化配對窗口一致）挑選最接近的異來源候選，
        # 並於配對成功後一次性消耗，避免多筆同條件訂單交錯到達時錯配。
        now_ts = time.time()
        order_created_ms = _ejson_unix_ms(order.get("createdAt")) or int(now_ts * 1000)
        self._recent_order_fingerprints = [
            e for e in self._recent_order_fingerprints if (now_ts - e["ts"]) < 60.0
        ]
        matched_idx: int | None = None
        best_sort_key: tuple[int, float] | None = None
        for idx, e in enumerate(self._recent_order_fingerprints):
            if e.get("consumed"):
                continue
            if e["source"] == source:
                continue
            if (
                e["cid"] != cid
                or e["t_key"] != t_key
                or e["uid"] != uid
                or e["price"] != price
            ):
                continue
            created_diff_ms = abs(order_created_ms - int(e.get("created_ms") or 0))
            if created_diff_ms > 15_000:
                continue
            exact_match = (remain == e["remain"]) or (total_amount > 0 and total_amount == e["amount"])
            partial_fill_match = (
                (source == "orders" and e["source"] == "log" and remain <= e["amount"])
                or (source == "log" and e["source"] == "orders" and e["remain"] <= total_amount)
            )
            if exact_match or partial_fill_match:
                sort_key = (created_diff_ms, float(e.get("ts") or 0.0))
                if best_sort_key is None or sort_key < best_sort_key:
                    best_sort_key = sort_key
                    matched_idx = idx

        def _format_order_value(orig_qty: int, rem_qty: int, display_name: str) -> str:
            safe_name = escape_markdown_link_label(display_name)
            if orig_qty > rem_qty:
                prefix = "原釋出" if uid == "!system" else "原掛單"
                return f"`${fmt_num(price)}` × {prefix} `{fmt_num(orig_qty)}` 股（剩 `{fmt_num(rem_qty)}` 股｜{safe_name}）"
            return f"`${fmt_num(price)}` × `{fmt_num(rem_qty)}` 股（{safe_name}）"

        if matched_idx is not None:
            matched_entry = self._recent_order_fingerprints[matched_idx]
            # 一次性消耗此筆即時指紋，避免 60 秒內另一筆同條件的獨立訂單（例如瞬間成交的 log 單）被誤配對
            matched_entry["consumed"] = True
            partner_ids: list[str] = matched_entry.setdefault("partner_ids", [])
            if oid not in partner_ids:
                partner_ids.append(oid)
            # 若兩來源揭露了「原釋出／原掛單股數 > 盤口剩餘股數」（下單瞬間部分成交），
            # 原地更新已發送的卡片（或寫入合併股數給尚未送完的第一筆任務）
            merged_orig = max(int(matched_entry.get("amount") or 0), total_amount)
            merged_rem = min(int(matched_entry.get("remain") or 0), remain)
            if merged_orig > merged_rem:
                matched_entry["merged_qty"] = (merged_orig, merged_rem)
                sent_msgs = matched_entry.get("sent_messages") or []
                base_embed = matched_entry.get("embed")
                label_txt = matched_entry.get("label")
                uname_txt = matched_entry.get("uname")
                if sent_msgs and base_embed is not None and label_txt and uname_txt:
                    updated_embed = base_embed.copy()
                    updated_embed.set_field_at(
                        0,
                        name=label_txt,
                        value=_format_order_value(merged_orig, merged_rem, uname_txt),
                        inline=False,
                    )
                    for sent_msg in sent_msgs:
                        try:
                            await sent_msg.edit(embed=updated_embed)
                        except Exception:
                            pass
            # 僅在第一來源已完整送達時才補記第二來源送達狀態與水位；若第一來源仍在發送中，交由其完成後統一寫入
            if matched_entry.get("done"):
                primary_ek = str(matched_entry.get("event_key") or "")
                if primary_ek:
                    await self._run_db(self.store.record_order_source_link, 
                        event_key=event_key,
                        source=source,
                        company_id=cid,
                        order_type=t_key,
                        user_id=uid,
                        unit_price=price,
                        amount=total_amount,
                        remain=remain,
                        created_ms=order_created_ms,
                        matched_event_key=primary_ek,
                    )
                    await self._run_db(self.store.bind_order_source_pair, primary_ek, event_key)
                for ch_id in matched_entry.get("succeeded_channels") or []:
                    await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "delivered")
                for ch_id in matched_entry.get("permanent_channels") or []:
                    await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "permanent")
                # pending 由第一來源 event_key 持久化 payload 負責背景補發，不另建重複 pending
                if not matched_entry.get("had_transient_failure"):
                    try:
                        await self._run_db(self._record_log_watermark, 
                            cid,
                            "order",
                            doc_id=oid,
                            created_ms=order_created_ms,
                            advance_ms=not bool(order.get("_preserve_watermark")),
                        )
                    except Exception:
                        pass
                return not bool(matched_entry.get("had_transient_failure"))
            return True

        fp_entry: dict[str, Any] = {
            "event_key": event_key,
            "cid": cid,
            "t_key": t_key,
            "uid": uid,
            "price": price,
            "amount": total_amount,
            "remain": remain,
            "source": source,
            "ts": now_ts,
            "created_ms": order_created_ms,
            "sent_messages": [],
            "merged_qty": None,
            "embed": None,
            "label": None,
            "uname": None,
            "partner_ids": [],
            "consumed": False,
            "done": False,
            "had_transient_failure": False,
            "succeeded_channels": [],
            "permanent_channels": [],
            "pending_channels": [],
        }
        if event_key in self._in_flight_events:
            return True
        self._in_flight_events.add(event_key)
        self._recent_order_fingerprints.append(fp_entry)

        try:
            order_sub_starts: dict[str, Any] = {}
            if order_created_ms > 0:
                wm_entry = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
                raw_starts = wm_entry.get("order_sub_starts") if isinstance(wm_entry, dict) else None
                if isinstance(raw_starts, dict):
                    order_sub_starts = raw_starts
            subs = [
                s
                for s in await self._run_db(self.store.list_all_order_alerts)
                if s.company_id == cid
                and s.watch_type in ("both", t_key)
                and oid not in set(s.seen_order_ids)
                and self._order_passes_sub_start_watermark(
                    order_sub_starts, s.channel_id, s.user_id, t_key, order_created_ms
                )
            ]
            if not subs:
                fp_entry["done"] = True
                return True

            # 優先從本地 SQLite 名冊 0ms 取得玩家名稱，查不到才以 1.2 秒超時向遠端補查
            raw_uname: str | None = None
            if uid and not is_special_account_id(uid):
                try:
                    raw_uname = await self._run_db(self.store.get_saved_user_name, uid)
                except Exception:
                    raw_uname = None
                if not raw_uname:
                    try:
                        uinfo = await asyncio.wait_for(self.api.get_user_info_http(uid), timeout=1.2)
                        raw_uname = (uinfo or {}).get("name")
                        if raw_uname:
                            await self._run_db(self.store.upsert_user, user_id=uid, name=raw_uname)
                    except Exception:
                        raw_uname = None
            custom_names = getattr(self, "bound_display_names", None)
            uname = format_user_display(
                uid,
                raw_uname,
                fsc_member_ids=self.fsc_member_ids,
                user_roles_map=self.user_roles_map,
                custom_display_names=custom_names,
            )
            cname = subs[0].company_name

            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            if t_key == "buy":
                label = "🟢 新增買單"
            elif uid == "!system":
                label = "🔴 新增賣單（🏢 公司釋股）"
            else:
                label = "🔴 新增賣單"
            is_catchup = bool(order.get("_catchup"))
            title_prefix = "[補發新單通知]" if is_catchup else "[即時新單通知]"

            # 若另一來源已在送出前完成配對，直接套用合併後的原股數／剩餘股數
            merged_qty = fp_entry.get("merged_qty")
            if merged_qty:
                init_orig, init_rem = merged_qty
            else:
                init_orig = max(total_amount, remain)
                init_rem = remain

            embed = discord.Embed(
                title=f"{title_prefix} {cname}",
                url=f"{BASE_URL}/company/detail/{cid}",
                color=discord.Color.green() if t_key == "buy" else discord.Color.red(),
            )
            embed.add_field(
                name=label,
                value=_format_order_value(init_orig, init_rem, uname),
                inline=False,
            )
            _set_timed_footer(embed, f"Company ID: {cid}")

            fp_entry["embed"] = embed
            fp_entry["label"] = label
            fp_entry["uname"] = uname

            # 持久化一次性 1 對 1 跨來源掛單配對：重連補發時原子認領尚未配對的異來源紀錄並繼承其送達狀態，
            # 確保同一用戶在同分鐘內以相同價格掛出多筆同方向單時，第二筆補發不會被第一筆的紀錄誤跳過。
            already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, event_key)
            claimed_partner_key: str | None = None
            if is_catchup:
                claimed_partner_key = await self._run_db(self.store.claim_cross_source_order_link, 
                    event_key=event_key,
                    source=source,
                    company_id=cid,
                    order_type=t_key,
                    user_id=uid,
                    unit_price=price,
                    amount=total_amount,
                    remain=remain,
                    created_ms=order_created_ms,
                )
                if claimed_partner_key:
                    partner_done_chs = await self._run_db(self.store.get_delivered_channel_ids, claimed_partner_key)
                    for ch_id in partner_done_chs:
                        await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "delivered")
                    already_done_chs = already_done_chs | partner_done_chs
            sent_msgs: list[discord.Message] = []
            succeeded_chs: list[int] = []
            permanent_chs: list[int] = []
            pending_chs: list[int] = []
            had_transient_failure = False

            for ch_id, ch_subs in by_channel.items():
                if ch_id in already_done_chs:
                    succeeded_chs.append(ch_id)
                    continue
                ch_recip_uids = sorted({int(s.user_id) for s in ch_subs if int(s.user_id) > 0})
                ch_embed = embed
                if len(ch_recip_uids) == 1 and uid and not is_special_account_id(uid):
                    try:
                        p_aliases = await self._run_db(self.store.get_user_roster_aliases, ch_recip_uids[0])
                    except Exception:
                        p_aliases = {}
                    if p_aliases and uid in p_aliases:
                        ch_uname = format_user_display(
                            uid,
                            raw_uname,
                            fsc_member_ids=self.fsc_member_ids,
                            user_roles_map=self.user_roles_map,
                            custom_display_names=custom_names,
                            personal_aliases=p_aliases,
                        )
                        ch_embed = discord.Embed(
                            title=f"{title_prefix} {cname}",
                            url=f"{BASE_URL}/company/detail/{cid}",
                            color=discord.Color.green() if t_key == "buy" else discord.Color.red(),
                        )
                        ch_embed.add_field(
                            name=label,
                            value=_format_order_value(init_orig, init_rem, ch_uname),
                            inline=False,
                        )
                        _set_timed_footer(ch_embed, f"Company ID: {cid}")
                mentions = format_mentions([s.user_id for s in ch_subs])
                recip_ids = [s.user_id for s in ch_subs]
                msg_obj, send_status = await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(ch_embed, mentions),
                    embed=ch_embed,
                    allowed_mentions=build_allowed_mentions(recip_ids),
                    recipient_user_ids=recip_ids,
                )
                if send_status == "ok" and msg_obj is not None:
                    sent_msgs.append(msg_obj)
                    succeeded_chs.append(ch_id)
                elif send_status == "permanent":
                    permanent_chs.append(ch_id)
                    log.warning("即時新單通知頻道 %s 無法存取（已刪除或無權限，略過重試）(%s)", ch_id, cid)
                else:
                    had_transient_failure = True
                    pending_chs.append(ch_id)

            fp_entry["sent_messages"] = sent_msgs
            fp_entry["succeeded_channels"] = succeeded_chs
            fp_entry["permanent_channels"] = permanent_chs
            fp_entry["pending_channels"] = pending_chs
            fp_entry["had_transient_failure"] = had_transient_failure
            fp_entry["done"] = True

            # 持久化此筆掛單來源紀錄（若重連補發時已認領對方則記錄綁定關係）
            await self._run_db(self.store.record_order_source_link, 
                event_key=event_key,
                source=source,
                company_id=cid,
                order_type=t_key,
                user_id=uid,
                unit_price=price,
                amount=total_amount,
                remain=remain,
                created_ms=order_created_ms,
                matched_event_key=claimed_partner_key,
            )

            # 同步送達狀態與配對綁定至發送期間配對進來的跨來源 ID
            for p_oid in list(fp_entry.get("partner_ids") or []):
                p_key = f"order:{cid}:{p_oid}"
                await self._run_db(self.store.bind_order_source_pair, event_key, p_key)
                for ch_id in succeeded_chs:
                    await self._run_db(self.store.mark_notification_delivery, p_key, ch_id, "delivered")
                for ch_id in permanent_chs:
                    await self._run_db(self.store.mark_notification_delivery, p_key, ch_id, "permanent")
                # pending 由主事件 event_key 持久化 payload 負責背景補發，避免重複排入兩筆 pending

            # 若另一來源恰好在 channel.send 進行期間完成配對，補做一次原地更新
            late_merged = fp_entry.get("merged_qty")
            if late_merged and late_merged != (init_orig, init_rem) and sent_msgs:
                l_orig, l_rem = late_merged
                if l_orig > l_rem:
                    updated_embed = embed.copy()
                    updated_embed.set_field_at(
                        0,
                        name=label,
                        value=_format_order_value(l_orig, l_rem, uname),
                        inline=False,
                    )
                    for sent_msg in sent_msgs:
                        try:
                            await sent_msg.edit(embed=updated_embed)
                        except Exception:
                            pass

            # 僅在無暫時性發送失敗時才標記已送達與推進補發水位，避免暫時異常導致通知永久遺失
            if not had_transient_failure:
                current_ids = [
                    str(o["_id"])
                    for o in self.realtime.docs["orders"].values()
                    if o.get("companyId") == cid and o.get("_id")
                ]
                for done_oid in [oid] + list(fp_entry.get("partner_ids") or []):
                    if done_oid not in current_ids:
                        current_ids.append(done_oid)
                    await self._run_db(self._record_log_watermark, 
                        cid,
                        "order",
                        doc_id=done_oid,
                        created_ms=_ejson_unix_ms(order.get("createdAt")) or int(time.time() * 1000),
                        advance_ms=not bool(order.get("_preserve_watermark")),
                    )
                await self._run_db(self.store.update_order_alert_seen, cid, current_ids)
                return True
            log.warning("即時新單 %s (%s) 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", oid, cid)
            return False
        except Exception as exc:
            log.warning("處理即時新買賣單事件失敗 (%s): %s", cid, exc)
            return False
        finally:
            self._in_flight_events.discard(event_key)


    # ---------- 即時長連線回呼 4b：玩家主動撤單追蹤（取消下單） ----------
    async def _on_realtime_order_cancelled(self: _RealtimeDispatcherHost, cancel_log: dict) -> bool:
        cid = str(cancel_log.get("companyId") or "")
        if not cid:
            return True
        t_key, price, amount = _parse_cancel_log_payload(cancel_log)
        if price is None and amount <= 0:
            return True
        side_token = t_key or "unknown"
        doc_id = str(cancel_log.get("_id") or "")
        cancel_seen_id = f"cancel:{doc_id}" if doc_id else ""
        event_key = f"cancel:{cid}:{side_token}:{doc_id}" if doc_id else ""
        legacy_event_key = f"cancel:{cid}:{doc_id}" if doc_id else ""
        if doc_id:
            wm_entry = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
            if (
                cancel_seen_id in set(str(x) for x in (wm_entry.get("seen_ids") or []))
                and not (
                    await self._run_db(self.store.has_pending_delivery, event_key)
                    or await self._run_db(self.store.has_pending_delivery, legacy_event_key)
                )
            ):
                return True
        if event_key and event_key in self._in_flight_events:
            return True
        if event_key:
            self._in_flight_events.add(event_key)
        try:
            cancel_created_ms = _ejson_unix_ms(cancel_log.get("createdAt"))
            order_sub_starts: dict[str, Any] = {}
            if cancel_created_ms > 0:
                wm_entry_c = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
                raw_o_starts = wm_entry_c.get("order_sub_starts") if isinstance(wm_entry_c, dict) else None
                if isinstance(raw_o_starts, dict):
                    order_sub_starts = raw_o_starts

            subs = [
                s
                for s in await self._run_db(self.store.list_all_order_alerts)
                if s.company_id == cid
                and s.watch_cancel
                and (s.watch_type == "both" or (t_key and s.watch_type == t_key))
                and self._order_passes_sub_start_watermark(
                    order_sub_starts, s.channel_id, s.user_id, t_key, cancel_created_ms
                )
            ]
            if not subs:
                return True

            # 優先從本地 SQLite 名冊 0ms 取得玩家名稱，查不到才以 1.2 秒超時向遠端補查
            raw_uids = cancel_log.get("userId")
            uid = str(raw_uids[0]) if isinstance(raw_uids, list) and raw_uids and raw_uids[0] else str(raw_uids or "")
            uname: str | None = None
            if uid and not is_special_account_id(uid):
                try:
                    uname = await self._run_db(self.store.get_saved_user_name, uid)
                except Exception:
                    uname = None
                if not uname:
                    try:
                        info = await asyncio.wait_for(self.api.get_user_info_http(uid), timeout=1.2)
                        uname = (info or {}).get("name")
                        if uname:
                            await self._run_db(self.store.upsert_user, user_id=uid, name=uname)
                    except Exception:
                        uname = None

            custom_names = getattr(self, "bound_display_names", None)
            display_name = format_user_display(
                uid,
                uname,
                fsc_member_ids=self.fsc_member_ids,
                user_roles_map=self.user_roles_map,
                custom_display_names=custom_names,
            )
            cname = subs[0].company_name
            created_sec = _ejson_unix_sec(cancel_log.get("createdAt"))
            cancel_prefix = "🚫 [補發撤單]" if cancel_log.get("_catchup") else "🚫 [即時撤單通知]"
            side_label = "撤銷買單" if t_key == "buy" else ("撤銷賣單" if t_key == "sell" else "撤銷掛單")

            def _build_cancel_embed(actor_display: str) -> discord.Embed:
                emb = discord.Embed(
                    title=f"{cancel_prefix} {cname}",
                    url=f"{BASE_URL}/company/detail/{cid}",
                    color=discord.Color.light_grey(),
                )
                price_txt = f"`${fmt_num(price)}`" if price is not None else "未知單價"
                qty_txt = f"`{fmt_num(amount)}` 股" if amount > 0 else "未知股數"
                emb.add_field(
                    name=side_label,
                    value=f"{price_txt} × {qty_txt}（{escape_markdown_link_label(actor_display)}）",
                    inline=False,
                )
                if created_sec:
                    emb.add_field(name="撤單時間", value=f"<t:{created_sec}:T>", inline=True)
                _set_timed_footer(emb, f"Company ID: {cid}")
                return emb

            embed = _build_cancel_embed(display_name)
            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            already_done_chs = (
                (await self._run_db(self.store.get_delivered_channel_ids, event_key))
                | (await self._run_db(self.store.get_delivered_channel_ids, legacy_event_key))
                if doc_id
                else set()
            )
            had_transient_failure = False
            for ch_id, ch_subs in by_channel.items():
                if ch_id in already_done_chs:
                    continue
                ch_recip_uids = sorted({int(s.user_id) for s in ch_subs if int(s.user_id) > 0})
                ch_embed = embed
                if len(ch_recip_uids) == 1 and uid and not is_special_account_id(uid):
                    try:
                        p_aliases = await self._run_db(self.store.get_user_roster_aliases, ch_recip_uids[0])
                    except Exception:
                        p_aliases = {}
                    if p_aliases and uid in p_aliases:
                        ch_actor = format_user_display(
                            uid,
                            uname,
                            fsc_member_ids=self.fsc_member_ids,
                            user_roles_map=self.user_roles_map,
                            custom_display_names=custom_names,
                            personal_aliases=p_aliases,
                        )
                        ch_embed = _build_cancel_embed(ch_actor)
                mentions = format_mentions([s.user_id for s in ch_subs])
                recip_ids = [s.user_id for s in ch_subs]
                _, send_status = await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(ch_embed, mentions),
                    embed=ch_embed,
                    allowed_mentions=build_allowed_mentions(recip_ids),
                    recipient_user_ids=recip_ids,
                )
                if send_status == "permanent":
                    log.warning("即時撤單通知頻道 %s 無法存取（已刪除或無權限，略過重試）(%s)", ch_id, cid)
                elif send_status == "transient":
                    had_transient_failure = True

            if not had_transient_failure:
                await self._run_db(
                    self._record_log_watermark,
                    cid,
                    "order",
                    doc_id=cancel_seen_id or None,
                    created_ms=cancel_created_ms or int(time.time() * 1000),
                    advance_ms=not bool(cancel_log.get("_preserve_watermark")),
                )
                return True
            log.warning("即時撤單 %s (%s) 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", doc_id or "-", cid)
            return False
        except Exception as exc:
            log.warning("處理即時撤單事件失敗 (%s): %s", cid, exc)
            return False
        finally:
            if event_key:
                self._in_flight_events.discard(event_key)

    # ---------- 即時長連線回呼 4：即時成交交易追蹤 ----------
    async def _on_realtime_trade_added(self: _RealtimeDispatcherHost, trade_log: dict) -> bool:
        cid = str(trade_log.get("companyId") or "")
        if not cid:
            return True
        trade_id = str(trade_log.get("_id") or "")
        event_key = f"trade:{cid}:{trade_id}" if trade_id else ""
        if trade_id:
            wm_entry = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
            if (
                trade_id in set(str(x) for x in (wm_entry.get("seen_ids") or []))
                and not (await self._run_db(self.store.has_pending_delivery, event_key))
            ):
                return True
        if event_key and event_key in self._in_flight_events:
            return True
        if event_key:
            self._in_flight_events.add(event_key)
        try:
            data = trade_log.get("data") or {}
            price = int(data.get("price") or 0)
            amount = int(data.get("amount") or 0)
            total_money = price * amount
            if price <= 0 or amount <= 0:
                return True

            trade_created_ms = _ejson_unix_ms(trade_log.get("createdAt"))
            trade_sub_starts: dict[str, Any] = {}
            if trade_created_ms > 0:
                wm_entry_t = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
                raw_t_starts = wm_entry_t.get("trade_sub_starts") if isinstance(wm_entry_t, dict) else None
                if isinstance(raw_t_starts, dict):
                    trade_sub_starts = raw_t_starts
            subs = [
                s
                for s in await self._run_db(self.store.list_all_trade_alerts)
                if s.company_id == cid
                and total_money >= s.min_total
                and self._trade_passes_sub_start_watermark(
                    trade_sub_starts, s.channel_id, s.user_id, total_money, trade_created_ms
                )
            ]
            if not subs:
                return True

            uids = trade_log.get("userId") or []
            buyer_uid = str(uids[0]) if len(uids) >= 1 and uids[0] else ""
            seller_uid = str(uids[1]) if len(uids) >= 2 and uids[1] else ""

            lookup_uids = [u for u in (buyer_uid, seller_uid) if u and not u.startswith("!")]
            name_map: dict[str, str] = {}
            if lookup_uids:
                infos = await asyncio.gather(*(self.api.get_user_info_http(u) for u in lookup_uids))
                for u, info in zip(lookup_uids, infos):
                    uname = (info or {}).get("name")
                    name_map[u] = uname or u[:8]
                    if uname:
                        await self._run_db(self.store.upsert_user, user_id=u, name=uname)

            custom_names = getattr(self, "bound_display_names", None)
            buyer_name = format_user_display(
                buyer_uid,
                name_map.get(buyer_uid),
                fsc_member_ids=self.fsc_member_ids,
                user_roles_map=self.user_roles_map,
                custom_display_names=custom_names,
            )
            if not seller_uid:
                seller_name = "🏢 公司釋股"
            else:
                seller_name = format_user_display(
                    seller_uid,
                    name_map.get(seller_uid),
                    fsc_member_ids=self.fsc_member_ids,
                    user_roles_map=self.user_roles_map,
                    custom_display_names=custom_names,
                )
            cname = subs[0].company_name
            created_sec = _ejson_unix_sec(trade_log.get("createdAt"))
            time_txt = f"<t:{created_sec}:T>" if created_sec else "剛剛"

            trade_prefix = "🤝 [補發成交]" if trade_log.get("_catchup") else "🤝 [即時成交]"
            embed = discord.Embed(
                title=f"{trade_prefix} {cname}",
                url=f"{BASE_URL}/company/detail/{cid}",
                color=discord.Color.gold(),
            )
            embed.add_field(name="成交單價", value=f"`${fmt_num(price)}`", inline=True)
            embed.add_field(name="成交股數", value=f"`{fmt_num(amount)}` 股", inline=True)
            embed.add_field(name="成交總額", value=f"**`${fmt_num(total_money)}`**", inline=True)
            embed.add_field(name="買方", value=escape_markdown_link_label(buyer_name), inline=True)
            embed.add_field(name="賣方", value=escape_markdown_link_label(seller_name), inline=True)
            embed.add_field(name="成交時間", value=time_txt, inline=True)
            _set_timed_footer(embed, f"Company ID: {cid}")

            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            already_done_chs = (await self._run_db(self.store.get_delivered_channel_ids, event_key)) if event_key else set()
            had_transient_failure = False
            for ch_id, ch_subs in by_channel.items():
                if ch_id in already_done_chs:
                    continue
                ch_recip_uids = sorted({int(s.user_id) for s in ch_subs if int(s.user_id) > 0})
                ch_embed = embed
                if len(ch_recip_uids) == 1:
                    try:
                        p_aliases = await self._run_db(self.store.get_user_roster_aliases, ch_recip_uids[0])
                    except Exception:
                        p_aliases = {}
                    if p_aliases and ((buyer_uid and buyer_uid in p_aliases) or (seller_uid and seller_uid in p_aliases)):
                        ch_buyer = format_user_display(
                            buyer_uid,
                            name_map.get(buyer_uid),
                            fsc_member_ids=self.fsc_member_ids,
                            user_roles_map=self.user_roles_map,
                            custom_display_names=custom_names,
                            personal_aliases=p_aliases,
                        )
                        ch_seller = (
                            "🏢 公司釋股"
                            if not seller_uid
                            else format_user_display(
                                seller_uid,
                                name_map.get(seller_uid),
                                fsc_member_ids=self.fsc_member_ids,
                                user_roles_map=self.user_roles_map,
                                custom_display_names=custom_names,
                                personal_aliases=p_aliases,
                            )
                        )
                        ch_embed = discord.Embed(
                            title=f"{trade_prefix} {cname}",
                            url=f"{BASE_URL}/company/detail/{cid}",
                            color=discord.Color.gold(),
                        )
                        ch_embed.add_field(name="成交單價", value=f"`${fmt_num(price)}`", inline=True)
                        ch_embed.add_field(name="成交股數", value=f"`{fmt_num(amount)}` 股", inline=True)
                        ch_embed.add_field(name="成交總額", value=f"**`${fmt_num(total_money)}`**", inline=True)
                        ch_embed.add_field(name="買方", value=escape_markdown_link_label(ch_buyer), inline=True)
                        ch_embed.add_field(name="賣方", value=escape_markdown_link_label(ch_seller), inline=True)
                        ch_embed.add_field(name="成交時間", value=time_txt, inline=True)
                        _set_timed_footer(ch_embed, f"Company ID: {cid}")
                mentions = format_mentions([s.user_id for s in ch_subs])
                recip_ids = [s.user_id for s in ch_subs]
                _, send_status = await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(ch_embed, mentions),
                    embed=ch_embed,
                    allowed_mentions=build_allowed_mentions(recip_ids),
                    recipient_user_ids=recip_ids,
                )
                if send_status == "permanent":
                    log.warning("即時成交通知頻道 %s 無法存取（已刪除或無權限，略過重試）(%s)", ch_id, cid)
                elif send_status == "transient":
                    had_transient_failure = True

            if not had_transient_failure:
                await self._run_db(self._record_log_watermark, 
                    cid,
                    "trade",
                    doc_id=trade_id or None,
                    created_ms=_ejson_unix_ms(trade_log.get("createdAt")) or int(time.time() * 1000),
                    advance_ms=not bool(trade_log.get("_preserve_watermark")),
                )
                return True
            log.warning("即時成交 %s (%s) 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", trade_id or "-", cid)
            return False
        except Exception as exc:
            log.warning("處理即時成交事件失敗 (%s): %s", cid, exc)
            return False
        finally:
            if event_key:
                self._in_flight_events.discard(event_key)


    # ---------- 即時長連線回呼 5：系統市場事件（股價更新／高價釋股／低量釋股） ----------
    async def _dispatch_market_event_notice(
        self: _RealtimeDispatcherHost,
        event_type: str,
        trigger_kind: str,  # 'triggered' | 'window_start'
        begin_sec: int | None,
        end_sec: int | None,
        snapshot: dict,
        lead_minutes: int | None = None,
        is_catchup: bool = False,
    ) -> None:
        subs = [
            s
            for s in await self._run_db(self.store.list_all_market_event_alerts, event_type=event_type)
            if s.notify_mode in ("both", trigger_kind)
            and (trigger_kind != "window_start" or lead_minutes is None or s.lead_minutes == lead_minutes)
        ]
        if not subs:
            return

        meta = MARKET_EVENT_META[event_type]
        ev_label = str(meta["label"])
        thresh_key = meta["threshold_key"]
        thresh_label = meta["threshold_label"]
        thresh_val = snapshot.get(thresh_key) if thresh_key else None

        window_txt = (
            f"<t:{begin_sec}:d> <t:{begin_sec}:T> ～ <t:{end_sec}:d> <t:{end_sec}:T>"
            if (begin_sec and end_sec)
            else "待官方更新"
        )

        if trigger_kind == "triggered":
            trig_prefix = "✅ [補發系統事件]" if is_catchup else "✅ [系統事件觸發]"
            trig_desc = (
                "系統於機器人斷線／重啟期間已完成本次結算／釋股作業，以下為最新一輪隨機區間。"
                if is_catchup
                else "官方剛剛完成本次結算／釋股作業，並已更新下一輪隨機區間。"
            )
            embed = discord.Embed(
                title=f"{trig_prefix} {ev_label}已執行",
                url=BASE_URL,
                description=trig_desc,
                color=discord.Color.green(),
            )
            embed.add_field(
                name="下一輪預計區間",
                value=f"{window_txt}" + (f"\n距離開始：<t:{begin_sec}:R>" if begin_sec else ""),
                inline=False,
            )
        elif lead_minutes and lead_minutes > 0:
            embed = discord.Embed(
                title=f"⏰ [提早 {lead_minutes} 分鐘預警] {ev_label}區間即將開始",
                url=BASE_URL,
                description=f"距離進入隨機觸發區間還有 **{lead_minutes} 分鐘**，可提前準備掛單或留意盤面。",
                color=discord.Color.orange(),
            )
            embed.add_field(
                name="即將開始的區間",
                value=f"{window_txt}" + (f"\n距離開始：<t:{begin_sec}:R>" if begin_sec else ""),
                inline=False,
            )
        else:
            embed = discord.Embed(
                title=f"🔔 [進入區間提醒] {ev_label}區間已開始",
                url=BASE_URL,
                description="目前已進入隨機觸發區間，系統將於本區間內隨時執行，請留意盤面與掛單。",
                color=discord.Color.gold(),
            )
            embed.add_field(
                name="本次預計區間",
                value=f"{window_txt}" + (f"\n區間截止：<t:{end_sec}:R>" if end_sec else ""),
                inline=False,
            )

        if thresh_label and thresh_val is not None:
            embed.add_field(name=str(thresh_label), value=f"`${fmt_num(thresh_val)}`", inline=True)
        _set_timed_footer(embed, "可使用 /market_events 查看全部系統區間與門檻")

        by_channel: dict[int, list] = defaultdict(list)
        for s in subs:
            by_channel[s.channel_id].append(s)

        mkt_event_key = f"market:{event_type}:{trigger_kind}:{begin_sec or 0}:{lead_minutes or 0}"
        already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, mkt_event_key)
        for ch_id, ch_subs in by_channel.items():
            if ch_id in already_done_chs:
                continue
            mentions = format_mentions([s.user_id for s in ch_subs])
            recip_ids = [s.user_id for s in ch_subs]
            _, send_status = await self._deliver_to_channel(
                mkt_event_key,
                ch_id,
                content=_build_push_content(embed, mentions),
                embed=embed,
                allowed_mentions=build_allowed_mentions(recip_ids),
                recipient_user_ids=recip_ids,
            )
            if send_status == "permanent":
                log.warning("系統市場事件通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, event_type)

    def _get_market_window_leads(self: _RealtimeDispatcherHost, event_type: str) -> set[int]:
        """查詢指定市場事件需要排程提早提醒的分鐘數集合（純同步，供 _run_db 呼叫）。"""
        return {
            s.lead_minutes
            for s in self.store.list_all_market_event_alerts(event_type=event_type)
            if s.notify_mode in ("both", "window_start")
        }

    def _install_market_window_reminder_tasks(
        self: _RealtimeDispatcherHost,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
        lead_set: set[int],
    ) -> None:
        """純事件迴圈排程安裝（不含任何 SQLite I/O）。"""
        for key in [k for k in list(self._market_window_tasks.keys()) if k[0] == event_type]:
            t = self._market_window_tasks.pop(key, None)
            if t and not t.done():
                t.cancel()
        if not begin_sec:
            return
        now = time.time()
        for lead_min in sorted(lead_set):
            wake_ts = float(begin_sec) - float(lead_min) * 60.0
            if wake_ts <= now:
                continue

            async def _runner(lm: int = lead_min, target_wake: float = wake_ts) -> None:
                try:
                    while not self.is_closed():
                        rem = target_wake - time.time()
                        if rem <= 0:
                            break
                        await asyncio.sleep(min(rem, 1800.0))
                    if self.is_closed():
                        return
                    snap = self.realtime.get_variables_snapshot()
                    meta = MARKET_EVENT_META[event_type]
                    cur_begin = _var_unix_sec(snap.get(meta["begin_key"])) or begin_sec
                    cur_end = _var_unix_sec(snap.get(meta["end_key"])) or end_sec
                    if cur_begin != begin_sec:
                        return
                    await self._dispatch_market_event_notice(
                        event_type=event_type,
                        trigger_kind="window_start",
                        begin_sec=cur_begin,
                        end_sec=cur_end,
                        snapshot=snap,
                        lead_minutes=lm,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("系統市場事件進入區間提醒失敗 (%s, -%dm): %s", event_type, lm, exc)
                finally:
                    key = (event_type, lm)
                    if self._market_window_tasks.get(key) is asyncio.current_task():
                        self._market_window_tasks.pop(key, None)

            self._market_window_tasks[(event_type, lead_min)] = asyncio.create_task(_runner())

    def _schedule_market_window_reminder(
        self: _RealtimeDispatcherHost,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
    ) -> None:
        lead_set = self._get_market_window_leads(event_type) if begin_sec else set()
        self._install_market_window_reminder_tasks(event_type, begin_sec, end_sec, lead_set)

    async def _schedule_market_window_reminder_async(
        self: _RealtimeDispatcherHost,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
    ) -> None:
        """非同步版本：先於背景執行緒查詢提早提醒設定，再於事件迴圈建立排程任務。"""
        lead_set = await self._run_db(self._get_market_window_leads, event_type) if begin_sec else set()
        self._install_market_window_reminder_tasks(event_type, begin_sec, end_sec, lead_set)

    def reschedule_market_window_reminders(self: _RealtimeDispatcherHost, event_types: list[str] | None = None) -> None:
        """訂閱或取消系統市場事件後，立即依目前快取的官方變數重整提早提醒排程。"""
        snap = self.realtime.get_variables_snapshot()
        if not snap:
            return
        for ev_key in (event_types or list(MARKET_EVENT_ORDER)):
            meta = MARKET_EVENT_META.get(ev_key)
            if not meta:
                continue
            b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
            e_sec = _var_unix_sec(snap.get(meta["end_key"]))
            self._schedule_market_window_reminder(ev_key, b_sec, e_sec)

    async def reschedule_market_window_reminders_async(self: _RealtimeDispatcherHost, event_types: list[str] | None = None) -> None:
        """非同步版本：於背景執行緒查詢設定後重整提早提醒排程。"""
        snap = self.realtime.get_variables_snapshot()
        if not snap:
            return
        for ev_key in (event_types or list(MARKET_EVENT_ORDER)):
            meta = MARKET_EVENT_META.get(ev_key)
            if not meta:
                continue
            b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
            e_sec = _var_unix_sec(snap.get(meta["end_key"]))
            await self._schedule_market_window_reminder_async(ev_key, b_sec, e_sec)

    async def _on_realtime_variable_changed(
        self: _RealtimeDispatcherHost,
        var_id: str,
        old_val: object,
        new_val: object,
        snapshot: dict,
    ) -> None:
        try:
            if var_id == "__ready__":
                saved_begins = await self._run_db(self._load_market_begins)
                pending_updates: dict[str, int] = {}
                now_sec = int(time.time())
                for ev_key, meta in MARKET_EVENT_META.items():
                    b_sec = _var_unix_sec(snapshot.get(meta["begin_key"]))
                    e_sec = _var_unix_sec(snapshot.get(meta["end_key"]))
                    prev_begin = saved_begins.get(ev_key)
                    if (
                        prev_begin
                        and b_sec
                        and b_sec > prev_begin
                        and (now_sec - prev_begin) <= (CATCHUP_MAX_AGE_SEC * 2)
                        and self._last_notified_market_begin.get(ev_key) != b_sec
                    ):
                        await self._dispatch_market_event_notice(
                            event_type=ev_key,
                            trigger_kind="triggered",
                            begin_sec=b_sec,
                            end_sec=e_sec,
                            snapshot=snapshot,
                            is_catchup=True,
                        )
                        self._last_notified_market_begin[ev_key] = b_sec
                    if b_sec and b_sec != prev_begin:
                        pending_updates[ev_key] = b_sec
                    await self._schedule_market_window_reminder_async(ev_key, b_sec, e_sec)
                if pending_updates:
                    await self._run_db(self._merge_market_begins, pending_updates)
                return

            ev_key = MARKET_BEGIN_KEY_TO_EVENT.get(var_id)
            if not ev_key:
                return

            meta = MARKET_EVENT_META[ev_key]
            new_begin = _var_unix_sec(new_val)
            if not new_begin:
                return

            # 稍等 1 秒讓同批更新的 End / Threshold 變數也同步到位
            await asyncio.sleep(1.0)
            latest_snap = self.realtime.get_variables_snapshot() or snapshot
            new_end = _var_unix_sec(latest_snap.get(meta["end_key"]))
            await self._schedule_market_window_reminder_async(ev_key, new_begin, new_end)

            if self._last_notified_market_begin.get(ev_key) == new_begin:
                return

            await self._dispatch_market_event_notice(
                event_type=ev_key,
                trigger_kind="triggered",
                begin_sec=new_begin,
                end_sec=new_end,
                snapshot=latest_snap,
            )
            self._last_notified_market_begin[ev_key] = new_begin
            await self._run_db(self._merge_market_begins, {ev_key: new_begin})
        except Exception as exc:
            log.warning("處理系統市場事件變動失敗 (%s): %s", var_id, exc)
