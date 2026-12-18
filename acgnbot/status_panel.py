from __future__ import annotations

import asyncio
import io
import time
from datetime import datetime
from typing import TYPE_CHECKING, cast

import discord

from acgnbot.config import (
    CATCHUP_MAX_AGE_SEC,
    CATCHUP_MAX_ITEMS_PER_COMPANY,
    MUSEUM_SITES_CHECK_HOURS,
    TZ_HKT,
)
from acgnbot.formatting import _fmt_uptime, _get_memory_mb, _set_timed_footer
from acgnbot.logsetup import MEMORY_LOG_HANDLER

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


def _build_round_countdown_text(now: float) -> str:
    round_id = bot.store.get_meta("current_round_id") or "尚未記錄"
    raw_begin = bot.store.get_meta("round_begin_ts")
    raw_end = bot.store.get_meta("round_end_ts")
    begin_ts = int(raw_begin) if (raw_begin and raw_begin.isdigit()) else None
    end_ts = int(raw_end) if (raw_end and raw_end.isdigit()) else None

    lines = [f"• 當前賽季 ID：`{round_id}`"]
    if begin_ts and end_ts:
        lines.append(f"• 賽季期間：<t:{begin_ts}:d> <t:{begin_ts}:T> ～ <t:{end_ts}:d> <t:{end_ts}:T>")
        remaining = end_ts - now
        if remaining > 0:
            total = max(1.0, float(end_ts - begin_ts))
            pct = max(0.0, min(100.0, ((now - begin_ts) / total) * 100.0))
            filled = round(pct / 10.0)
            bar = "🟩" * filled + "⬜" * (10 - filled)
            lines.append(f"• 距離賽季結束：**`{_fmt_uptime(remaining)}`**（<t:{end_ts}:R>）")
            lines.append(f"• 賽季進度：{bar} `{pct:.1f}%`")
        else:
            lines.append("• 距離賽季結束：**已達官方結束時間**（等待新賽季建立中）")
    else:
        lines.append("• 賽季時間：尚未同步官方賽季紀錄")
    return "\n".join(lines)


async def build_status_embed() -> discord.Embed:
    now = time.time()
    uptime_txt = _fmt_uptime(now - bot.started_at)
    start_unix = int(bot.started_at)
    latency_ms = round(bot.latency * 1000) if bot.latency is not None else -1
    mem_mb = _get_memory_mb()
    mem_txt = f"`{mem_mb:.1f} MB`" if mem_mb is not None else "`N/A`"

    cfg = await bot._run_db(bot.get_current_intervals)
    m_stats = {
        **bot.api.get_museum_memory_cache_stats(),
        **(await bot._run_db(bot.api.get_museum_disk_cache_stats)),
    }
    _cr = m_stats["company_rounds"]
    m_rounds_suffix = (
        f"；已載入 {', '.join(_cr[:5])}{'…' if len(_cr) > 5 else ''}"
        if _cr
        else ""
    )

    # 讀取資料庫各表筆數與檔案大小（移至背景執行緒，避免阻塞事件迴圈）
    db_counts = await bot._run_db(bot.store.get_status_db_counts)

    total_subs = sum(
        db_counts.get(t, 0)
        for t in (
            "scheduled_subs",
            "price_alerts",
            "target_price_alerts",
            "order_alerts",
            "foundation_alerts",
            "foundation_invest_alerts",
            "trade_alerts",
            "market_event_alerts",
            "vip_alerts",
        )
    )

    db_main_kb = float(db_counts.get("db_size_bytes", 0)) / 1024.0
    db_wal_shm_kb = float(
        db_counts.get("db_wal_size_bytes", 0) + db_counts.get("db_shm_size_bytes", 0)
    ) / 1024.0
    db_total_kb = float(
        db_counts.get("db_total_size_bytes", db_counts.get("db_size_bytes", 0))
    ) / 1024.0
    db_size_display = (
        f"`{db_total_kb:.1f} KB`（主庫 `{db_main_kb:.1f}` + WAL/SHM `{db_wal_shm_kb:.1f}` KB）"
        if db_wal_shm_kb > 0
        else f"`{db_main_kb:.1f} KB`"
    )

    rt_synced = getattr(bot.realtime, "is_subscriptions_synced", bot.realtime.is_connected)
    rt_resub_state = getattr(bot.realtime, "resub_state", "idle")
    rt_ready_cnt = getattr(bot.realtime, "ready_sub_count", bot.realtime.active_sub_count)
    rt_desired_cnt = getattr(bot.realtime, "desired_sub_count", 0)
    rt_failed_cnt = getattr(bot.realtime, "failed_sub_count", 0)
    rt_icon = "🟢" if (bot.realtime.is_connected and rt_synced) else "🟡"
    if not bot.realtime.is_connected:
        rt_state = "重連中"
    elif rt_resub_state == "partial_failure":
        rt_state = f"連線中（部分訂閱失敗：就緒 {rt_ready_cnt}/{rt_desired_cnt}，失敗 {rt_failed_cnt}）"
    elif not rt_synced and rt_desired_cnt > 0:
        rt_state = f"連線中（訂閱就緒 {rt_ready_cnt}/{rt_desired_cnt}）"
    else:
        rt_state = "連線中"
    rs_running = bot.is_round_scheduler_running()
    rs_icon = "🟢" if rs_running else "🔴"
    if bot._round_next_wake_ts:
        rs_line = (
            f"{rs_icon} **換季與博物館**：下次 <t:{int(bot._round_next_wake_ts)}:d> <t:{int(bot._round_next_wake_ts)}:T>（<t:{int(bot._round_next_wake_ts)}:R>）\n"
            f"　└ {bot._round_next_event_label}"
        )
    else:
        rs_line = f"{rs_icon} **換季與博物館**：{bot._round_next_event_label}"

    prefetch_icon = (
        "🟢"
        if (bot.is_museum_prefetch_running() or bot._museum_prefetch_state.startswith("已完成"))
        else "⚪"
    )

    periodic_loops = (
        (bot.scheduled_push_loop, f"定時 `{cfg['schedule_check_sec']}秒`"),
        (bot.refresh_company_catalog_loop, f"公司 `{cfg['catalog_refresh_min']}分`"),
        (bot.refresh_rank_users_loop, f"排行 `{cfg['rank_sync_hours']}時`"),
        (bot.vip_watch_loop, f"VIP `{cfg['vip_watch_min']}分`"),
    )
    if all(lp.is_running() for lp, _ in periodic_loops):
        periodic_line = "🟢 **週期排程**：" + "｜".join(lbl for _, lbl in periodic_loops)
    else:
        periodic_line = "｜".join(
            f"{'🟢' if lp.is_running() else '🔴'} {lbl}" for lp, lbl in periodic_loops
        )

    tasks_text = "\n".join(
        [
            f"{rt_icon} **DDP 長連線**：{rt_state}（訂閱 `{bot.realtime.active_sub_count}` 項｜0 次/分）",
            rs_line,
            f"{prefetch_icon} **博物館預熱**：{bot._museum_prefetch_state}",
            periodic_line,
        ]
    )

    all_running = bot.realtime.is_connected and rt_synced and rs_running and all(
        lp.is_running() for lp, _ in periodic_loops
    )

    embed = discord.Embed(
        title="🤖 ACGN Stock Bot 運行狀態",
        color=discord.Color.green() if all_running else discord.Color.orange(),
    )
    embed.add_field(name="📡 Discord 延遲", value=f"`{latency_ms} ms`", inline=True)
    embed.add_field(name="💾 記憶體佔用", value=mem_txt, inline=True)
    user_install_count = await bot.get_approximate_user_install_count()
    user_install_txt = f"約 `{user_install_count}` 人" if user_install_count is not None else "`未知`"
    embed.add_field(
        name="🌐 安裝規模",
        value=f"伺服器 `{len(bot.guilds)}` 個｜個人 {user_install_txt}",
        inline=True,
    )

    embed.add_field(
        name="⏱️ 連續運行時間",
        value=f"`{uptime_txt}`（啟動於 <t:{start_unix}:d> <t:{start_unix}:T>）",
        inline=False,
    )
    embed.add_field(
        name="⏳ 當前賽季實時倒數",
        value=await asyncio.to_thread(_build_round_countdown_text, now),
        inline=False,
    )
    embed.add_field(name="⚙️ 背景排程狀態", value=tasks_text, inline=False)

    # 資料庫與訂閱統計
    db_text = (
        f"• **基本資料**：綁定 `{db_counts['user_bindings']}`｜名冊 `{db_counts['saved_users']}`｜黑名單 `{db_counts['blacklisted_users']}`｜磁碟 {db_size_display}\n"
        f"• **推播訂閱（共 `{total_subs}` 筆）**：\n"
        f"　└ 定時 `{db_counts['scheduled_subs']}`｜股價 `{db_counts['price_alerts']}`｜指定價 `{db_counts['target_price_alerts']}`｜買賣單 `{db_counts['order_alerts']}`｜成交 `{db_counts['trade_alerts']}`｜事件 `{db_counts['market_event_alerts']}`｜新創 `{db_counts['foundation_alerts']}`｜新創投資 `{db_counts.get('foundation_invest_alerts', 0)}`｜VIP `{db_counts.get('vip_alerts', 0)}`"
    )
    embed.add_field(name="🗄️ 資料庫與訂閱統計", value=db_text, inline=False)

    # 快取統計
    mem_has_detail = any(
        (
            len(m_stats["company_rounds"]),
            len(m_stats["user_rounds"]),
            len(m_stats["wealth_rounds"]),
            m_stats["player_stocks_count"],
            m_stats["profile_count"],
        )
    )
    mem_detail_line = (
        f"\n　└ 公司/玩家/財富 `{len(m_stats['company_rounds'])}/{len(m_stats['user_rounds'])}/{len(m_stats['wealth_rounds'])}` 期｜持股 `{m_stats['player_stocks_count']}`｜簡介 `{m_stats['profile_count']}`{m_rounds_suffix}"
        if mem_has_detail
        else ""
    )
    cache_text = (
        f"• **即時快取**：公司 `{len(bot.company_catalog)}` 家｜金管會 `{len(bot.fsc_member_ids)}` 位｜新創排程 `{len(bot._foundation_end_tasks)}` 筆｜總計 `{m_stats['total_cache_entries']}` 筆\n"
        f"• **博物館記憶體**：`{m_stats['total_museum_entries']}` 筆（賽季清單 `{len(bot.museum_rounds)}` 期）{mem_detail_line}\n"
        f"• **博物館本地**：`{m_stats['disk_files']}` 檔 / `{m_stats['disk_size_bytes'] / (1024 * 1024):.2f} MB`\n"
        f"　└ 公司/玩家/財富 `{m_stats['disk_company_rounds']}/{m_stats['disk_user_rounds']}/{m_stats['disk_wealth_rounds']}` 期｜持股 `{m_stats['disk_player_stocks_count']}`｜簡介 `{m_stats['disk_profile_count']}`"
    )
    embed.add_field(name="📦 快取統計", value=cache_text, inline=False)

    # 維運與監控
    museum_pending_round = (await bot._run_db(bot.store.get_meta, "museum_pending_round_key") or "").strip()
    museum_pending_announce = (await bot._run_db(bot.store.get_meta, "museum_pending_announce_json") or "").strip()
    museum_last_check = (await bot._run_db(bot.store.get_meta, "museum_last_sites_check_ts") or "").strip()
    sys_cfg = await bot._run_db(bot.get_system_notify_config)
    if museum_pending_round:
        museum_due_line = (
            f"• **博物館自動更新**：偵測到 `{museum_pending_round}`，等待站點資料就緒重試中"
        )
    elif museum_pending_announce:
        museum_due_line = "• **博物館自動更新**：新賽季資料已更新，等待補發系統公告中"
    elif museum_last_check:
        try:
            last_ts = int(float(museum_last_check))
            museum_due_line = (
                f"• **博物館自動更新**：每 `{MUSEUM_SITES_CHECK_HOURS}` 小時監看 `sites.ts`"
                f"（上次檢查 <t:{last_ts}:R>）"
            )
        except ValueError:
            museum_due_line = f"• **博物館自動更新**：每 `{MUSEUM_SITES_CHECK_HOURS}` 小時監看 `sites.ts`"
    else:
        museum_due_line = f"• **博物館自動更新**：每 `{MUSEUM_SITES_CHECK_HOURS}` 小時監看 `sites.ts`（待首次檢查）"
    grace_sec = int(cfg.get("ddp_disconnect_grace_sec", 30))
    grace_txt = f"斷線寬限 `{grace_sec}` 秒" if grace_sec > 0 else "斷線立即通知"
    sys_notify_line = (
        f"• **系統監控通知**：🟢 已開啟（<#{sys_cfg['channel_id']}>｜{grace_txt}）"
        if sys_cfg
        else f"• **系統監控通知**：⚪ 未開啟（{grace_txt}，點下方按鈕於此頻道開啟）"
    )
    catchup_cap_line = (
        f"• **斷線有限補發**：`{CATCHUP_MAX_AGE_SEC // 3600}` 小時內／每公司每類上限 `{CATCHUP_MAX_ITEMS_PER_COMPANY}` 筆（防洗版）"
    )
    if hasattr(bot, "storyteller") and bot.storyteller is not None:
        st_stats = bot.storyteller.get_stats()
        if st_stats.get("enabled"):
            prov = str(st_stats.get("provider") or "gemini")
            mode_txt = "僅擁有者" if st_stats.get("owner_only") else "公開"
            if not st_stats.get("persistence_ok", True):
                ai_line = (
                    f"• **AI 說書人**：🔴 配額資料庫異常／AI 暫停服務（fail-closed｜`{prov}:{st_stats['model']}`）"
                )
            else:
                bo = int(st_stats.get("backoff_remaining_sec") or 0)
                bo_txt = f"｜退避 `{bo}`s" if bo > 0 else ""
                owner_warn = (
                    "｜⚠️ 尚未同步擁有者白名單"
                    if st_stats.get("owner_only") and int(st_stats.get("allowed_owners_count") or 0) == 0
                    else ""
                )
                ai_line = (
                    f"• **AI 說書人**：🟢 已啟用（`{prov}:{st_stats['model']}`｜{mode_txt}｜快取 `{st_stats['cache_size']}`｜"
                    f"RPM `{st_stats['rpm_used']}/{st_stats['rpm_limit']}`｜24h `{st_stats['daily_used']}/{st_stats['daily_limit']}`{bo_txt}{owner_warn}）"
                )
        else:
            ai_line = "• **AI 說書人**：⚪ 未啟用（未設定 `AI_API_KEY`／`GEMINI_API_KEY`）"
    else:
        ai_line = "• **AI 說書人**：⚪ 未啟用"
    embed.add_field(
        name="🔔 維運與監控",
        value=f"{sys_notify_line}\n{museum_due_line}\n{catchup_cap_line}\n{ai_line}",
        inline=False,
    )

    _set_timed_footer(embed)
    return embed


def build_status_log_embed(*, warnings_only: bool = False) -> discord.Embed:
    """組裝 /status 日誌檢視面板 Embed（最新訊息置底，自動安全截斷以符合 Discord 字數上限）。"""
    lines = MEMORY_LOG_HANDLER.get_lines(warnings_only=warnings_only)
    mode_title = "⚠️ 最近警告／錯誤日誌" if warnings_only else "📜 最近系統運行日誌"
    if not lines:
        body = "（目前沒有符合條件的日誌紀錄）"
        shown_cnt = 0
    else:
        max_chars = 3800
        picked: list[str] = []
        total_len = 0
        for raw in reversed(lines):
            safe_line = raw.replace("```", "`​``")
            add_len = len(safe_line) + 1
            if picked and (total_len + add_len) > max_chars:
                break
            picked.append(safe_line)
            total_len += add_len
        picked.reverse()
        shown_cnt = len(picked)
        body = "```log\n" + "\n".join(picked) + "\n```"

    embed = discord.Embed(
        title=mode_title,
        description=body,
        color=discord.Color.orange() if warnings_only else discord.Color.blurple(),
    )
    _set_timed_footer(
        embed,
        f"顯示最新 {shown_cnt} / 符合 {len(lines)} 筆（緩衝區 {len(MEMORY_LOG_HANDLER.records)}/{MEMORY_LOG_HANDLER.records.maxlen} 筆）",
    )
    return embed


class StatusLogView(discord.ui.View):
    """限 Bot 擁有者使用的即時日誌檢視與下載面板。"""

    def __init__(self, *, warnings_only: bool = False) -> None:
        super().__init__(timeout=300)
        self.warnings_only = warnings_only
        self._sync_filter_btn()

    def _sync_filter_btn(self) -> None:
        if self.warnings_only:
            self.toggle_filter_btn.label = "📋 顯示全部日誌"
            self.toggle_filter_btn.style = discord.ButtonStyle.primary
        else:
            self.toggle_filter_btn.label = "⚠️ 僅看警告／錯誤"
            self.toggle_filter_btn.style = discord.ButtonStyle.secondary

    @discord.ui.button(label="🔄 重新整理日誌", style=discord.ButtonStyle.secondary, row=0)
    async def refresh_log_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message("⛔ 僅限 Bot 擁有者可查看系統日誌。", ephemeral=True)
            return
        await interaction.response.edit_message(
            embed=build_status_log_embed(warnings_only=self.warnings_only),
            view=self,
        )

    @discord.ui.button(label="⚠️ 僅看警告／錯誤", style=discord.ButtonStyle.secondary, row=0)
    async def toggle_filter_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message("⛔ 僅限 Bot 擁有者可查看系統日誌。", ephemeral=True)
            return
        self.warnings_only = not self.warnings_only
        self._sync_filter_btn()
        await interaction.response.edit_message(
            embed=build_status_log_embed(warnings_only=self.warnings_only),
            view=self,
        )

    @discord.ui.button(label="📥 下載完整日誌 (.txt)", style=discord.ButtonStyle.primary, row=1)
    async def download_log_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send("⛔ 僅限 Bot 擁有者可下載系統日誌。", ephemeral=True)
            return
        lines = MEMORY_LOG_HANDLER.get_lines(warnings_only=self.warnings_only)
        if not lines:
            await interaction.followup.send("目前沒有可下載的日誌紀錄。", ephemeral=True)
            return
        payload = ("\n".join(lines) + "\n").encode("utf-8")
        ts_str = datetime.now(TZ_HKT).strftime("%Y%m%d-%H%M%S")
        suffix = "warn" if self.warnings_only else "all"
        file_obj = discord.File(io.BytesIO(payload), filename=f"acgn-bot-logs-{suffix}-{ts_str}.txt")
        await interaction.followup.send(
            content=f"已匯出 `{len(lines)}` 筆{'警告／錯誤' if self.warnings_only else '完整'}日誌：",
            file=file_obj,
            ephemeral=True,
        )
