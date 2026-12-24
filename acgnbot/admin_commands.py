"""管理與維運指令實作模組（Phase 7）。

包含 6 個管理／同步斜線指令實作、2 個管理右鍵選單實作、3 個互動 View／Modal
與 3 個管理用輔助函式。遵循嚴格單向相依原則（執行期禁止 ``import bot``），
由 ``bot.py`` 啟動階段透過 ``install(...)`` 注入動態 ``get_bot`` 與冷卻常數
讀取器，以完整保留測試對 ``bot_mod.bot`` 與 ``SYNC_RANK_GLOBAL_COOLDOWN_SEC``
的 monkeypatch 相容性。
"""

from __future__ import annotations

import asyncio
import io
import time
from collections.abc import Callable
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING

import discord
from discord import app_commands

from acgnbot.bind_view import (
    _bump_acgn_bind_state_generation,
    _invalidate_pending_bind,
    _resolve_acgn_account_name,
)
from acgnbot.formatting import (
    _format_safe_error,
    _normalize_user_id_input,
    _parse_discord_user_id,
    _parse_yes_no_flag,
    _set_timed_footer,
    truncate_label,
)
from acgnbot.logsetup import log

if TYPE_CHECKING:
    from bot import ACGNStockBot

def _uninstalled_get_bot() -> ACGNStockBot:
    raise RuntimeError("acgnbot.admin_commands.install() 尚未於 bot.py 完成呼叫")


def _uninstalled_get_sync_rank_global_cooldown_sec() -> float:
    raise RuntimeError("acgnbot.admin_commands.install() 尚未於 bot.py 完成呼叫")


_get_bot: Callable[[], ACGNStockBot] = _uninstalled_get_bot
_get_sync_rank_global_cooldown_sec: Callable[[], float] = _uninstalled_get_sync_rank_global_cooldown_sec


def install(
    *,
    get_bot: Callable[[], ACGNStockBot],
    get_sync_rank_global_cooldown_sec: Callable[[], float],
) -> None:
    """由 bot.py 啟動階段注入執行期 bot 與冷卻常數動態讀取器（避免反向 import bot）。"""
    global _get_bot, _get_sync_rank_global_cooldown_sec
    _get_bot = get_bot
    _get_sync_rank_global_cooldown_sec = get_sync_rank_global_cooldown_sec


async def cmd_sync_rank_users(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 10, 100] = 100,
) -> None:
    bot = _get_bot()
    cooldown_sec = _get_sync_rank_global_cooldown_sec()
    is_owner = await bot.is_bot_owner(interaction.user.id)
    now = time.time()

    if bot._rank_sync_lock.locked():
        await interaction.response.send_message(
            "⏳ 系統正在同步財富排行榜中，請稍候再試。", ephemeral=True
        )
        return

    elapsed = now - bot._last_manual_rank_sync_ts
    if not is_owner and elapsed < cooldown_sec:
        rem = int(cooldown_sec - elapsed) + 1
        mins, secs = divmod(rem, 60)
        wait_txt = f"{mins} 分 {secs} 秒" if mins else f"{secs} 秒"
        await interaction.response.send_message(
            f"⏳ `/sync_rank_users` 全域冷卻中，請於 **{wait_txt}** 後再試"
            "（系統背景亦會定期自動同步最新排行榜）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    used_fallback = False
    async with bot._rank_sync_lock:
        try:
            season_id, rank_users = await bot.api.get_latest_wealth_rank_users(
                limit=limit,
                use_cache=False,
            )
            if rank_users:
                count = await bot._run_db(bot.store.bulk_upsert_rank_users, rank_users)
            else:
                used_fallback = True
                fallback_users = await bot.api.get_early_season_fallback_users(
                    limit=limit,
                    use_cache=False,
                )
                count = await bot._run_db(bot.store.bulk_upsert_discovered_users, fallback_users)
            bot._last_manual_rank_sync_ts = time.time()
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("匯入玩家名冊", exc), ephemeral=True)
            return

    if count == 0:
        await interaction.followup.send("目前查無可匯入的財富排行榜或開季活躍玩家資料。", ephemeral=True)
        return

    if used_fallback:
        await interaction.followup.send(
            f"本輪尚無財富排行榜，已自動改從新創／公司／金管會匯入 **{count}** 位活躍玩家至選單名冊，"
            "現在可直接在 `/bind`、`/player`、`/dividends` 與 `/user_add` 下拉選單中點選。",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        f"已成功從財富排行榜（季度 `{season_id}`）匯入 **{count}** 位玩家至選單名冊，"
        "現在可直接在 `/bind`、`/player`、`/dividends` 與 `/user_add` 下拉選單中點選。",
        ephemeral=True,
    )


async def cmd_db_optimize(
    interaction: discord.Interaction,
    dry_run: bool = False,
    prune_dead_channels: bool = False,
) -> None:
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)

    dead_chs: set[int] = set()
    if prune_dead_channels:
        for ch_id in await bot._run_db(bot.store.list_all_subscribed_channel_ids):
            if bot.get_channel(ch_id) is not None:
                continue
            try:
                await bot.fetch_channel(ch_id)
            except (discord.NotFound, discord.Forbidden):
                dead_chs.add(ch_id)
            except Exception:
                # 暫時性網路錯誤不視為失效頻道
                pass

    try:
        if not dry_run:
            try:
                await bot.run_db_backup(prefix="manual", sync_gcs=False)
            except Exception as pre_opt_exc:
                log.warning("/db_optimize 執行前自動備份失敗: %s", pre_opt_exc)
        stats = await asyncio.to_thread(
            bot.store.optimize_database,
            dead_channel_ids=dead_chs,
            dry_run=dry_run,
        )
        if not dry_run and int(stats["deleted_dead_channel_subs"]) > 0:
            await bot.sync_realtime_watchers()
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("資料庫優化", exc), ephemeral=True)
        return

    before_kb = float(stats["size_before_kb"])
    after_kb = float(stats["size_after_kb"])
    saved_kb = max(0.0, before_kb - after_kb)
    saved_pct = (saved_kb / before_kb * 100.0) if before_kb > 0 else 0.0
    mode_tag = "🔍 [預覽模式 — 未寫入]" if dry_run else "✅ [資料庫優化完成]"

    embed = discord.Embed(
        title=f"🧹 {mode_tag}",
        color=discord.Color.blurple() if dry_run else discord.Color.green(),
    )
    embed.add_field(
        name="健康度與耗時",
        value=(
            f"• 完整性檢查（`quick_check`）：`{stats['integrity']}`\n"
            f"• 執行耗時：`{stats['elapsed_ms']} ms`"
        ),
        inline=False,
    )
    embed.add_field(
        name="檔案空間與壓縮",
        value=(
            f"• 檔案大小：`{before_kb:.1f} KB` → **`{after_kb:.1f} KB`**"
            + (f"（節省 `{saved_kb:.1f} KB` / `{saved_pct:.1f}%`）\n" if not dry_run else "（預覽未執行 VACUUM）\n")
            + f"• 空白頁（freelist）：`{stats['freelist_before']}` → `{stats['freelist_after']}`"
            + (f"｜已確保 `{stats['indexes_ensured']}` 組查詢索引" if not dry_run else "")
        ),
        inline=False,
    )
    action_word = "預計清理" if dry_run else "已清理"
    embed.add_field(
        name=f"{action_word}項目",
        value=(
            f"• 已觸發一次性目標價：`{stats['deleted_triggered_targets']}` 筆\n"
            f"• 過期舊版系統設定鍵：`{stats['deleted_deprecated_meta']}` 筆\n"
            f"• 過期未結算新創快取：`{stats['deleted_stale_foundations']}` 筆\n"
            f"• 修剪過長歷史 ID 快照：`{stats['trimmed_seen_rows']}` 筆\n"
            f"• 無效／孤兒個人名冊設定：`{stats['deleted_orphan_roster_prefs']}` 筆\n"
            f"• 過期通知送達紀錄：`{stats['deleted_old_deliveries']}` 筆\n"
            f"• 過期跨來源掛單關聯：`{stats['deleted_old_order_links']}` 筆\n"
            f"• 超過 180 天每日股價歷史：`{stats['deleted_old_daily_prices']}` 筆\n"
            + (
                f"• 失效頻道幽靈訂閱：`{stats['deleted_dead_channel_subs']}` 筆（`{stats['dead_channels_count']}` 個頻道）"
                if prune_dead_channels
                else "• 失效頻道幽靈訂閱：未啟用掃描（可設 `prune_dead_channels:True`）"
            )
        ),
        inline=False,
    )
    _set_timed_footer(embed)
    await interaction.followup.send(embed=embed, ephemeral=True)


def _read_file_bytes(file_path: str) -> bytes:
    with open(file_path, "rb") as fp:
        return fp.read()


async def cmd_db_backup(
    interaction: discord.Interaction,
    attach_file: bool = False,
) -> None:
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)
    try:
        info = await bot.run_db_backup(prefix="manual")
        recent = await bot._run_db(bot.store.list_backups)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("建立資料庫熱備份", exc), ephemeral=True)
        return

    size_bytes = int(info["size_bytes"])
    size_kb = size_bytes / 1024.0
    gcs_txt = (
        "✅ 已同步至 GCS"
        if info.get("gcs_synced")
        else (f"⚠️ 同步失敗：`{info.get('gcs_error')}`" if info.get("gcs_enabled") else "未啟用（未設定 `GCS_BACKUP_BUCKET`）")
    )
    recent_lines = [
        f"• `{b['filename']}` ({float(b['size_bytes']) / 1024.0:.1f} KB)"
        for b in recent[:5]
    ]
    embed = discord.Embed(
        title="💾 SQLite 線上熱備份完成",
        color=discord.Color.green(),
    )
    embed.add_field(
        name="本次備份",
        value=(
            f"• 檔名：`{info['filename']}`\n"
            f"• 大小：`{size_kb:.1f} KB`｜已清理舊檔：`{info['pruned']}` 份\n"
            f"• SHA-256：`{str(info['sha256'])[:24]}…`\n"
            f"• 異地同步（GCS）：{gcs_txt}"
        ),
        inline=False,
    )
    embed.add_field(
        name=f"本地最新備份（共 {len(recent)} 份）",
        value="\n".join(recent_lines) if recent_lines else "（無）",
        inline=False,
    )
    _set_timed_footer(embed, "ACGN Stock Bot 資料庫備份")

    file_obj: discord.File | None = None
    if attach_file and size_bytes <= 8 * 1024 * 1024:
        try:
            raw_bytes = await asyncio.to_thread(_read_file_bytes, str(info["path"]))
            file_obj = discord.File(io.BytesIO(raw_bytes), filename=str(info["filename"]))
        except Exception as exc:
            embed.add_field(name="附件提示", value=f"⚠️ 讀取備份附件失敗：{exc}", inline=False)
    elif attach_file:
        embed.add_field(name="附件提示", value="ℹ️ 備份檔超過 8 MB，請直接從 VM `db_backups/` 或 GCS 下載。", inline=False)

    if file_obj is not None:
        await interaction.followup.send(embed=embed, file=file_obj, ephemeral=True)
    else:
        await interaction.followup.send(embed=embed, ephemeral=True)


async def blacklist_user_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """僅限 Bot 擁有者／管理員補全目前已列於黑名單的 User ID。"""
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        return []
    q = current.strip().lower()
    entries = await bot._run_db(bot.store.list_blacklisted_users)
    choices: list[app_commands.Choice[str]] = []
    for entry in entries:
        uid_str = str(entry.user_id)
        reason_txt = entry.reason or "未填原因"
        if q and q not in uid_str and q not in reason_txt.lower():
            continue
        user_obj = bot.get_user(entry.user_id)
        name_part = f" ({user_obj.display_name})" if user_obj else ""
        label = f"{uid_str}{name_part}｜{reason_txt}"[:100]
        choices.append(app_commands.Choice(name=label, value=uid_str))
        if len(choices) >= 25:
            break
    return choices


async def cmd_blacklist(
    interaction: discord.Interaction,
    action: app_commands.Choice[str],
    user_id: str | None = None,
    reason: str | None = None,
    clear_subs: bool = True,
) -> None:
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    act = action.value
    if act == "list":
        entries = await bot._run_db(bot.store.list_blacklisted_users)
        if not entries:
            await interaction.response.send_message(
                "📋 目前全域黑名單為空。",
                ephemeral=True,
            )
            return
        lines: list[str] = []
        for idx, entry in enumerate(entries[:25], start=1):
            reason_part = f"｜原因：`{entry.reason}`" if entry.reason else ""
            by_part = f"｜操作：<@{entry.added_by}>" if entry.added_by else ""
            ts_part = f"<t:{int(entry.created_at)}:d>"
            lines.append(f"`{idx}.` <@{entry.user_id}> (`{entry.user_id}`){reason_part}{by_part}（{ts_part}）")
        if len(entries) > 25:
            lines.append(f"…其餘 `{len(entries) - 25}` 位未列出（共 `{len(entries)}` 位）。")
        embed = discord.Embed(
            title=f"🚫 Bot 全域黑名單（共 {len(entries)} 位）",
            description="\n".join(lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    target_id = _parse_discord_user_id(user_id)
    if target_id is None:
        await interaction.response.send_message(
            "❌ 請提供有效的 Discord User ID（純數字 15～22 位，或直接 `@提及` 該使用者）。",
            ephemeral=True,
        )
        return

    if act == "add":
        if bot.user is not None and target_id == bot.user.id:
            await interaction.response.send_message(
                "⛔ 無法將 Bot 本身加入黑名單。",
                ephemeral=True,
            )
            return
        if await bot.is_bot_owner(target_id):
            await interaction.response.send_message(
                "⛔ 無法將 Bot 擁有者／管理員加入黑名單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        clean_reason = (reason or "").strip()[:200]
        is_new, removed_subs = await bot.add_user_to_blacklist_and_sync(
            target_id,
            reason=clean_reason,
            added_by=interaction.user.id,
            clear_subs=clear_subs,
        )

        user_label = f"<@{target_id}> (`{target_id}`)"
        u_obj = bot.get_user(target_id)
        if u_obj is not None:
            user_label = f"<@{target_id}>（{u_obj.display_name} / `{target_id}`）"

        status_title = "🚫 已加入 Bot 全域黑名單" if is_new else "🚫 已更新黑名單備註"
        desc_lines = [
            f"• 對象：{user_label}",
            "• 生效範圍：跨所有伺服器、私訊與個人安裝（禁止指令、按鈕選單、下拉補全與 `@Bot` 預覽）",
            f"• 原因：`{clean_reason}`" if clean_reason else "• 原因：未填寫",
            (
                f"• 既有訂閱清理：已清除 `{removed_subs}` 筆跨伺服器訂閱"
                if clear_subs
                else "• 既有訂閱清理：未啟用（`clear_subs=False`）"
            ),
        ]
        embed = discord.Embed(
            title=status_title,
            description="\n".join(desc_lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.followup.send(embed=embed, ephemeral=True)
        return

    if act == "remove":
        removed = await bot._run_db(bot.store.remove_blacklisted_user, target_id)
        bot.blacklisted_user_ids.discard(target_id)
        if not removed:
            await interaction.response.send_message(
                f"ℹ️ <@{target_id}> (`{target_id}`) 目前不在黑名單中。",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title="✅ 已移出 Bot 全域黑名單",
            description=f"已解除 <@{target_id}> (`{target_id}`) 的封鎖，該使用者現已可正常使用 Bot 功能。",
            color=discord.Color.green(),
        )
        _set_timed_footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def bound_account_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """僅限 Bot 擁有者／管理員補全目前已綁定的 Discord ↔ ACGN 帳號紀錄。"""
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        return []
    q = current.strip().lower()
    bindings = await bot._run_db(bot.store.list_bound_accounts)
    choices: list[app_commands.Choice[str]] = []
    for b in bindings:
        did_str = str(b.discord_user_id)
        u_obj = bot.get_user(b.discord_user_id)
        d_name = u_obj.display_name if u_obj else ""
        haystack = f"{b.acgn_user_name} {b.acgn_user_id} {d_name} {did_str}".lower()
        if q and q not in haystack:
            continue
        d_part = f"{d_name} ({did_str})" if d_name else did_str
        label = truncate_label(f"{b.acgn_user_name} ({b.acgn_user_id[:6]}) ↔ {d_part}", 100)
        choices.append(app_commands.Choice(name=label, value=did_str))
        if len(choices) >= 25:
            break
    return choices


async def cmd_force_bind(
    interaction: discord.Interaction,
    discord_user_id: str,
    acgn_user: str,
    overwrite: bool = False,
) -> None:
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_discord_id = _parse_discord_user_id(discord_user_id)
    if target_discord_id is None:
        await interaction.response.send_message(
            "❌ 請提供有效的 Discord User ID（純數字 15～22 位，或直接 `@提及`）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(acgn_user)
    acgn_name = await _resolve_acgn_account_name(uid)
    if not acgn_name:
        await interaction.followup.send(
            f"❌ 找不到 ACGN 帳號 `{uid}`，請確認 ACGN User ID 或個人頁網址是否正確。",
            ephemeral=True,
        )
        return

    async with bot.get_bind_user_lock(target_discord_id):
        try:
            status, conflicts = await bot._run_db(
                bot.store.force_bind_account,
                discord_user_id=target_discord_id,
                acgn_user_id=uid,
                acgn_user_name=acgn_name,
                overwrite=overwrite,
                sync_roster=True,
            )
        except Exception as exc:
            log.warning(
                "強制綁定寫入資料庫失敗 (discord_uid=%s, acgn_uid=%s): %s",
                target_discord_id,
                uid,
                exc,
            )
            await interaction.followup.send(
                "⚠️ 寫入強制綁定紀錄時發生暫時性資料庫錯誤（已自動回滾），請稍後再試一次。",
                ephemeral=True,
            )
            return

        if status not in ("ok", "already_bound_same"):
            conflict_lines = [
                f"• Discord：<@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ ACGN：**{b.acgn_user_name}** (`{b.acgn_user_id}`)"
                for b in conflicts
            ]
            await interaction.followup.send(
                "⛔ 偵測到既有綁定衝突（未啟用 `overwrite=True`）：\n"
                + "\n".join(conflict_lines)
                + "\n若確認要覆蓋，請將 `overwrite` 設為 `True` 後重新執行。",
                ephemeral=True,
            )
            return

        _invalidate_pending_bind(bot, target_discord_id)
        _bump_acgn_bind_state_generation(bot, uid)
        for old_acc in conflicts:
            if old_acc.acgn_user_id and old_acc.acgn_user_id != uid:
                _bump_acgn_bind_state_generation(bot, old_acc.acgn_user_id)

    displaced_uids = sorted(
        {int(b.discord_user_id) for b in conflicts if int(b.discord_user_id) != target_discord_id}
    )
    for displaced_uid in displaced_uids:
        async with bot.get_bind_user_lock(displaced_uid):
            _invalidate_pending_bind(bot, displaced_uid)

    await bot._run_db(bot.refresh_bound_display_names_sync)

    desc_lines = [
        f"• Discord：<@{target_discord_id}> (`{target_discord_id}`)",
        f"• ACGN：**{acgn_name}** (`{uid}`)",
    ]
    if status == "already_bound_same":
        desc_lines.append("• 狀態：既有綁定未變更，並已同步玩家名冊。")
        title = "🔗 已確認帳號綁定（既有相同綁定）"
    else:
        if conflicts:
            replaced_txt = "\n".join(
                f"  - <@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ **{b.acgn_user_name}** (`{b.acgn_user_id}`)"
                for b in conflicts
            )
            desc_lines.append(f"• 已覆蓋舊綁定（`{len(conflicts)}` 筆）：\n{replaced_txt}")
        title = "🔗 已完成強制帳號綁定"
    embed = discord.Embed(
        title=title,
        description="\n".join(desc_lines),
        color=discord.Color.green(),
    )
    _set_timed_footer(embed)
    await interaction.followup.send(embed=embed, ephemeral=True)


async def cmd_force_unbind(
    interaction: discord.Interaction,
    target: str,
) -> None:
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    raw = target.strip()
    if not raw:
        await interaction.response.send_message(
            "❌ 請提供要強制解綁的 Discord User ID、@提及，或 ACGN User ID／個人頁網址。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    removed_records = []
    discord_id = _parse_discord_user_id(raw)
    if discord_id is not None:
        async with bot.get_bind_user_lock(discord_id):
            removed_one = await bot._run_db(bot.store.unbind_account_returning, discord_id)
            _invalidate_pending_bind(bot, discord_id)
            if removed_one is not None and removed_one.acgn_user_id:
                _bump_acgn_bind_state_generation(bot, removed_one.acgn_user_id)
        if removed_one is not None:
            removed_records.append(removed_one)

    if not removed_records:
        acgn_id = _normalize_user_id_input(raw)
        if acgn_id:
            db_uids = await bot._run_db(bot.store.list_bound_discord_ids_by_acgn_id, acgn_id)
            pending_binds = bot._pending_binds
            pending_uids = [
                int(k)
                for k, v in list(pending_binds.items())
                if isinstance(v, dict) and str(v.get("acgn_user_id") or "").strip() == acgn_id
            ]
            target_uids = sorted(set(db_uids) | set(pending_uids))
            async with AsyncExitStack() as stack:
                for uid in target_uids:
                    await stack.enter_async_context(bot.get_bind_user_lock(uid))
                removed_records = await bot._run_db(bot.store.unbind_by_acgn_user_id, acgn_id)
                _bump_acgn_bind_state_generation(bot, acgn_id)
                removed_uid_set = {int(rec.discord_user_id) for rec in removed_records}
                for uid in target_uids:
                    if uid in removed_uid_set:
                        _invalidate_pending_bind(bot, uid)
                    else:
                        pending_entry = pending_binds.get(uid)
                        if (
                            isinstance(pending_entry, dict)
                            and str(pending_entry.get("acgn_user_id") or "").strip() == acgn_id
                        ):
                            _invalidate_pending_bind(bot, uid)
            extra_uids = sorted({int(rec.discord_user_id) for rec in removed_records} - set(target_uids))
            for uid in extra_uids:
                async with bot.get_bind_user_lock(uid):
                    _invalidate_pending_bind(bot, uid)

    if not removed_records:
        await interaction.followup.send(
            f"ℹ️ 找不到與 `{raw}` 相符的帳號綁定紀錄。",
            ephemeral=True,
        )
        return

    await bot._run_db(bot.refresh_bound_display_names_sync)

    lines = [
        f"• Discord：<@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ ACGN：**{b.acgn_user_name}** (`{b.acgn_user_id}`)"
        for b in removed_records
    ]
    embed = discord.Embed(
        title=f"🔓 已強制解除帳號綁定（共 {len(removed_records)} 筆）",
        description="\n".join(lines),
        color=discord.Color.green(),
    )
    _set_timed_footer(embed)
    await interaction.followup.send(embed=embed, ephemeral=True)


class BlacklistReasonModal(discord.ui.Modal):
    """透過右鍵／長按「應用程式 → 管理 Bot 黑名單」彈出的封鎖原因輸入視窗。"""

    def __init__(
        self,
        target: discord.abc.User,
        *,
        is_update: bool = False,
        current_reason: str = "",
    ) -> None:
        super().__init__(
            title="✏️ 更新黑名單封鎖原因" if is_update else "🚫 加入 Bot 全域黑名單"
        )
        self.target = target
        self.is_update = is_update
        self.reason_input: discord.ui.TextInput = discord.ui.TextInput(
            label=f"封鎖對象：{target.display_name[:35]}（原因選填）",
            placeholder="輸入封鎖原因備註（最多 200 字，留空亦可）",
            default=current_reason[:200],
            required=False,
            max_length=200,
            style=discord.TextStyle.short,
        )
        self.add_item(self.reason_input)
        self.clear_subs_input: discord.ui.TextInput | None = None
        if not is_update:
            self.clear_subs_input = discord.ui.TextInput(
                label="是否一併清除該使用者跨伺服器既有訂閱？（是／否）",
                placeholder="輸入 是 或 否（預設為 是）",
                default="是",
                required=False,
                max_length=10,
                style=discord.TextStyle.short,
            )
            self.add_item(self.clear_subs_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        bot = _get_bot()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return

        target_id = int(self.target.id)
        if (bot.user is not None and target_id == bot.user.id) or await bot.is_bot_owner(target_id):
            await interaction.response.send_message(
                "⛔ 無法將 Bot 或 Bot 擁有者／管理員加入黑名單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        clean_reason = str(self.reason_input.value or "").strip()[:200]
        clear_subs = (
            _parse_yes_no_flag(str(self.clear_subs_input.value or ""), default=True)
            if self.clear_subs_input is not None
            else False
        )
        is_new, removed_subs = await bot.add_user_to_blacklist_and_sync(
            target_id,
            reason=clean_reason,
            added_by=interaction.user.id,
            clear_subs=clear_subs,
        )

        user_label = f"<@{target_id}>（{self.target.display_name} / `{target_id}`）"
        status_title = "🚫 已加入 Bot 全域黑名單" if is_new else "🚫 已更新黑名單備註"
        desc_lines = [
            f"• 對象：{user_label}",
            "• 生效範圍：跨所有伺服器、私訊與個人安裝（禁止指令、按鈕選單、下拉補全與 `@Bot` 預覽）",
            f"• 原因：`{clean_reason}`" if clean_reason else "• 原因：未填寫",
        ]
        if not self.is_update:
            desc_lines.append(
                f"• 既有訂閱清理：已清除 `{removed_subs}` 筆跨伺服器訂閱"
                if clear_subs
                else "• 既有訂閱清理：未啟用（保留既有訂閱）"
            )
        embed = discord.Embed(
            title=status_title,
            description="\n".join(desc_lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.followup.send(embed=embed, ephemeral=True)


class BlacklistManageView(discord.ui.View):
    """對象已在黑名單中時，提供一鍵移出或修改原因的私密管理面板。"""

    def __init__(self, target: discord.abc.User, current_reason: str = "") -> None:
        super().__init__(timeout=180)
        self.target = target
        self.current_reason = current_reason

    @discord.ui.button(label="✏️ 修改原因", style=discord.ButtonStyle.secondary, row=0)
    async def edit_reason_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        bot = _get_bot()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            BlacklistReasonModal(
                self.target,
                is_update=True,
                current_reason=self.current_reason,
            )
        )

    @discord.ui.button(label="✅ 移出黑名單", style=discord.ButtonStyle.success, row=0)
    async def remove_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        bot = _get_bot()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        target_id = int(self.target.id)
        removed = await bot._run_db(bot.store.remove_blacklisted_user, target_id)
        bot.blacklisted_user_ids.discard(target_id)
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if removed:
            embed = discord.Embed(
                title="✅ 已移出 Bot 全域黑名單",
                description=f"已解除 <@{target_id}>（{self.target.display_name} / `{target_id}`）的封鎖，該使用者現已可正常使用 Bot 功能。",
                color=discord.Color.green(),
            )
        else:
            embed = discord.Embed(
                title="ℹ️ 目前不在黑名單中",
                description=f"<@{target_id}> (`{target_id}`) 先前已被移出黑名單。",
                color=discord.Color.blurple(),
            )
        _set_timed_footer(embed)
        await interaction.response.edit_message(embed=embed, view=self)


async def ctx_manage_blacklist(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_id = int(member.id)
    if bot.user is not None and target_id == bot.user.id:
        await interaction.response.send_message(
            "⛔ 無法將 Bot 本身加入黑名單。",
            ephemeral=True,
        )
        return
    if await bot.is_bot_owner(target_id):
        await interaction.response.send_message(
            "⛔ 無法將 Bot 擁有者／管理員加入黑名單。",
            ephemeral=True,
        )
        return

    existing = await bot._run_db(bot.store.get_blacklisted_user, target_id)
    if existing is None:
        await interaction.response.send_modal(BlacklistReasonModal(member))
        return

    reason_txt = f"`{existing.reason}`" if existing.reason else "未填寫"
    by_txt = f"<@{existing.added_by}>" if existing.added_by else "未知"
    embed = discord.Embed(
        title="🚫 此使用者已在 Bot 全域黑名單中",
        description=(
            f"• 對象：<@{target_id}>（{member.display_name} / `{target_id}`）\n"
            f"• 原因：{reason_txt}\n"
            f"• 操作者：{by_txt}（<t:{int(existing.created_at)}:f>）\n\n"
            "可點擊下方按鈕移出黑名單或修改封鎖原因。"
        ),
        color=discord.Color.red(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(
        embed=embed,
        view=BlacklistManageView(member, current_reason=existing.reason),
        ephemeral=True,
    )


class ForceUnbindConfirmView(discord.ui.View):
    """透過右鍵／長按「應用程式 → 強制解除 ACGN 綁定」彈出的二次確認面板。"""

    def __init__(
        self,
        target: discord.abc.User,
        acgn_user_id: str,
        acgn_user_name: str,
        expected_updated_at: float,
    ) -> None:
        super().__init__(timeout=120)
        self.target = target
        self.acgn_user_id = acgn_user_id
        self.acgn_user_name = acgn_user_name
        self.expected_updated_at = float(expected_updated_at)

    def _disable_all(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True

    @discord.ui.button(label="❌ 取消", style=discord.ButtonStyle.secondary, row=0)
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        bot = _get_bot()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        self._disable_all()
        await interaction.response.edit_message(
            content="已取消強制解綁操作。",
            embed=None,
            view=self,
        )

    @discord.ui.button(label="🔓 確認強制解綁", style=discord.ButtonStyle.danger, row=0)
    async def confirm_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        bot = _get_bot()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        await interaction.response.defer()
        target_id = int(self.target.id)
        async with bot.get_bind_user_lock(target_id):
            status, current_binding = await bot._run_db(
                bot.store.unbind_account_if_matches,
                target_id,
                self.acgn_user_id,
                self.expected_updated_at,
            )
            if status == "deleted":
                _invalidate_pending_bind(bot, target_id)
                _bump_acgn_bind_state_generation(bot, self.acgn_user_id)
        if status == "deleted":
            await bot._run_db(bot.refresh_bound_display_names_sync)
        self._disable_all()
        if status == "deleted":
            embed = discord.Embed(
                title="🔓 已強制解除帳號綁定",
                description=(
                    f"• Discord：<@{target_id}>（{self.target.display_name} / `{target_id}`）\n"
                    f"• ACGN：**{self.acgn_user_name}** (`{self.acgn_user_id}`)"
                ),
                color=discord.Color.green(),
            )
        elif status == "changed" and current_binding is not None:
            embed = discord.Embed(
                title="⚠️ 綁定資料已變更，未執行解除",
                description=(
                    f"<@{target_id}>（{self.target.display_name} / `{target_id}`）的綁定在此面板等待期間已更新，已自動取消本次操作以避免誤刪新綁定。\n\n"
                    f"• 面板原顯示：**{self.acgn_user_name}** (`{self.acgn_user_id}`)\n"
                    f"• 目前最新綁定：**{current_binding.acgn_user_name}** (`{current_binding.acgn_user_id}`)\n\n"
                    "若仍需解除最新綁定，請重新執行「強制解除 ACGN 綁定」。"
                ),
                color=discord.Color.orange(),
            )
        else:
            embed = discord.Embed(
                title="ℹ️ 目前已無綁定紀錄",
                description=f"<@{target_id}> (`{target_id}`) 先前已解除綁定。",
                color=discord.Color.blurple(),
            )
        _set_timed_footer(embed)
        await interaction.edit_original_response(embed=embed, view=self)


async def ctx_force_unbind(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    bot = _get_bot()
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_id = int(member.id)
    existing = await bot._run_db(bot.store.get_bound_account, target_id)
    if existing is None:
        await interaction.response.send_message(
            f"ℹ️ <@{target_id}>（{member.display_name} / `{target_id}`）目前尚未綁定任何 ACGN 帳號。",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title="⚠️ 確認強制解除 ACGN 帳號綁定？",
        description=(
            f"• Discord：<@{target_id}>（{member.display_name} / `{target_id}`）\n"
            f"• 已綁定 ACGN：**{existing.acgn_user_name}** (`{existing.acgn_user_id}`)\n"
            f"• 綁定時間：<t:{int(existing.updated_at)}:f>\n\n"
            "解除後該 ACGN 帳號將可重新被綁定。"
        ),
        color=discord.Color.orange(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(
        embed=embed,
        view=ForceUnbindConfirmView(member, existing.acgn_user_id, existing.acgn_user_name, existing.updated_at),
        ephemeral=True,
    )


__all__ = [
    "install",
    "cmd_sync_rank_users",
    "cmd_db_optimize",
    "_read_file_bytes",
    "cmd_db_backup",
    "blacklist_user_autocomplete",
    "cmd_blacklist",
    "bound_account_autocomplete",
    "cmd_force_bind",
    "cmd_force_unbind",
    "BlacklistReasonModal",
    "BlacklistManageView",
    "ctx_manage_blacklist",
    "ForceUnbindConfirmView",
    "ctx_force_unbind",
]
