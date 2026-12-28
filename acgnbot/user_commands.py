"""一般玩家斜線指令、訊息／成員右鍵選單與快速訂閱互動模組（Phase 11）。

包含 35 個玩家斜線指令實作（含原暫放於博物館模組的 ``cmd_season_report``）、
5 個玩家右鍵選單實作，以及 ``_extract_message_acgn_target`` 與
``QuickSubscribeCompanyView``。遵循嚴格單向相依原則（執行期禁止 ``import bot``），
由 ``bot.py`` 啟動階段透過 ``install(...)`` 注入動態 ``get_bot`` 與
``resolve_foundation_user_names`` 委派函式。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import secrets
import time
from typing import TYPE_CHECKING

import discord
from discord import app_commands

from acgnbot.bind_view import (
    BIND_VERIFY_TTL_SEC,
    BindVerifyView,
    _acquire_bind_inflight,
    _bump_acgn_bind_state_generation,
    _generate_bind_verify_code,
    _get_acgn_bind_state_generation,
    _get_bind_state_generation,
    _invalidate_pending_bind,
    _release_bind_inflight,
    _resolve_acgn_account_name,
)
from acgnbot.charts import build_company_chart_message
from acgnbot.company_views import (
    CompanyChartView,
    CompanyDashboardView,
    DividendsChartView,
    HoldingsActionView,
    build_company_embed,
    build_holdings_embed,
    build_portfolio_dividends_embed,
    resolve_company_officers,
)
from acgnbot.config import (
    DIRECTION_LABEL,
    MARKET_EVENT_META,
    MARKET_EVENT_ORDER,
    MARKET_NOTIFY_MODE_LABEL,
    ORDER_WATCH_LABEL,
    PRICE_FIELD_LABEL,
    VIP_ALERT_SCOPE_LABEL,
)
from acgnbot.formatting import (
    _extract_links_from_message,
    _format_safe_error,
    _normalize_user_id_input,
    _set_timed_footer,
    build_allowed_mentions,
    _var_unix_sec,
    escape_markdown_link_label,
    fmt_num,
)
from acgnbot.foundations import (
    FoundationBrowserView,
    _build_foundations_list_embed,
    _resolve_foundation_user_names as _default_resolve_foundation_user_names,
    build_foundation_detail_embed,
    open_foundation_invest_setup,
)
from acgnbot.fuzzy import (
    _score_museum_company_match,
    _score_saved_user_match,
    search_museum_companies_fuzzy,
    search_saved_users_fuzzy,
)
from acgnbot.help_view import HelpCategoryView, build_help_embed
from acgnbot.link_preview import build_acgn_link_previews
from acgnbot.logsetup import log
from acgnbot.season_report import SeasonReportView, build_season_report_embed
from acgnbot.subscriptions_view import (
    CrossChannelUnsubscribeView,
    UnsubscribeView,
    _is_discord_moderator,
    build_cross_channel_unsubscribe_options,
    build_mod_non_admin_member_options,
    build_subscriptions_embed,
    build_unsubscribe_options,
    build_user_cross_channel_embed,
)
from acgnbot.vip import (
    VipPlanView,
    build_single_company_vip_embed,
    build_vip_plan_embed,
    fetch_vip_plan_context,
)
from ddp_client import BASE_URL, extract_acgn_company_id, extract_acgn_links
from storage import SavedUser, SubQuotaExceededError

if TYPE_CHECKING:
    from bot import ACGNStockBot


def _uninstalled_get_bot() -> ACGNStockBot:
    raise RuntimeError("acgnbot.user_commands.install() 尚未於 bot.py 完成呼叫")


_ResolveFoundationUserNamesFn = Callable[[set[str]], Awaitable[dict[str, str]]]
_get_bot: Callable[[], ACGNStockBot] = _uninstalled_get_bot
_resolve_foundation_user_names: _ResolveFoundationUserNamesFn = _default_resolve_foundation_user_names


def install(
    *,
    get_bot: Callable[[], ACGNStockBot],
    resolve_foundation_user_names: _ResolveFoundationUserNamesFn,
) -> None:
    """由 bot.py 啟動階段注入執行期 bot 與新創名稱解析動態委派函式。"""
    global _get_bot, _resolve_foundation_user_names
    _get_bot = get_bot
    _resolve_foundation_user_names = resolve_foundation_user_names


def _extract_message_acgn_target(
    message: discord.Message,
    *,
    company_catalog: list[dict] | None = None,
) -> tuple[str, str] | None:
    """從 Discord 訊息（文字、連結、Embeds）偵測第一個 ACGN 公司或新創標的，回傳 ('company'|'foundation', id_or_name)。"""
    # 1) 先用現有訊息連結抽取器（含 content 與 embeds 內網址）
    for kind, ident in _extract_links_from_message(message):
        if kind in ("company", "foundation") and str(ident).strip():
            return (str(kind), str(ident).strip())

    # 2) 掃描 embeds 的 url / title / description / fields
    text_chunks: list[str] = []
    if getattr(message, "content", None):
        text_chunks.append(str(message.content))
    for emb in (getattr(message, "embeds", None) or ()):
        if getattr(emb, "url", None):
            for kind, ident in extract_acgn_links(str(emb.url)):
                if kind in ("company", "foundation") and str(ident).strip():
                    return (str(kind), str(ident).strip())
        for attr in ("title", "description"):
            val = getattr(emb, attr, None)
            if val:
                text_chunks.append(str(val))
                for kind, ident in extract_acgn_links(str(val)):
                    if kind in ("company", "foundation") and str(ident).strip():
                        return (str(kind), str(ident).strip())
        for fld in (getattr(emb, "fields", None) or ()):
            fval = fld.get("value") if isinstance(fld, dict) else getattr(fld, "value", None)
            if fval:
                text_chunks.append(str(fval))
                for kind, ident in extract_acgn_links(str(fval)):
                    if kind in ("company", "foundation") and str(ident).strip():
                        return (str(kind), str(ident).strip())

    # 3) Fallback：以公司選單快取名稱比對（最長名稱優先，至少 2 字）
    catalog = company_catalog if company_catalog is not None else getattr(_get_bot(), "company_catalog", [])
    combined = "\n".join(text_chunks)
    if combined and catalog:
        candidates = sorted(
            (
                (str(c.get("companyName") or "").strip(), str(c.get("_id") or "").strip())
                for c in catalog
                if str(c.get("companyName") or "").strip() and str(c.get("_id") or "").strip()
            ),
            key=lambda x: len(x[0]),
            reverse=True,
        )
        for cname, cid in candidates:
            if len(cname) >= 2 and cname in combined:
                return ("company", cid)
    return None


class QuickSubscribeCompanyView(discord.ui.View):
    """訊息右鍵「快速訂閱此訊息標的」的公司一鍵訂閱面板（僅呼叫者可操作）。"""

    def __init__(
        self,
        *,
        owner_id: int,
        channel_id: int,
        company_id: str,
        company_name: str,
        last_price: int | None = None,
        list_price: int | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.owner_id = int(owner_id)
        self.channel_id = int(channel_id)
        self.company_id = str(company_id)
        self.company_name = str(company_name)
        self.last_price = last_price
        self.list_price = list_price

    async def _guard(self, interaction: discord.Interaction) -> bool:
        bot = _get_bot()
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("⛔ 此快速訂閱面板僅限開啟者本人操作。", ephemeral=True)
            return False
        if bot.is_blacklisted(interaction.user.id) and not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message("⛔ 您目前位於黑名單中，無法設定推播訂閱。", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="📈 訂閱股價變動", style=discord.ButtonStyle.primary, row=0)
    async def btn_sub_price(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        bot = _get_bot()
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_price_alert,
                channel_id=self.channel_id,
                user_id=interaction.user.id,
                company_id=self.company_id,
                company_name=self.company_name,
                last_price=self.last_price,
                list_price=self.list_price,
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.followup.send(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        await bot.sync_realtime_watchers()
        await interaction.followup.send(
            f"✅ 已於本頻道為您開啟 **{self.company_name}** 的**股價變動即時通知**。",
            ephemeral=True,
            allowed_mentions=build_allowed_mentions([]),
        )

    @discord.ui.button(label="📋 訂閱新掛單", style=discord.ButtonStyle.secondary, row=0)
    async def btn_sub_orders(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        bot = _get_bot()
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_order_alert,
                channel_id=self.channel_id,
                user_id=interaction.user.id,
                company_id=self.company_id,
                company_name=self.company_name,
                watch_type="both",
                seen_order_ids=[],
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.followup.send(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        await bot.sync_realtime_watchers()
        await interaction.followup.send(
            f"✅ 已於本頻道為您開啟 **{self.company_name}** 的**新掛單追蹤（買／賣單）**。",
            ephemeral=True,
            allowed_mentions=build_allowed_mentions([]),
        )

    @discord.ui.button(label="🤝 訂閱即時成交", style=discord.ButtonStyle.secondary, row=0)
    async def btn_sub_trades(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        bot = _get_bot()
        if not await self._guard(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_trade_alert,
                channel_id=self.channel_id,
                user_id=interaction.user.id,
                company_id=self.company_id,
                company_name=self.company_name,
                min_total=0,
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.followup.send(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        await bot._run_db(bot._record_log_watermark, self.company_id, "trade", created_ms=int(time.time() * 1000))
        await bot.sync_realtime_watchers()
        await interaction.followup.send(
            f"✅ 已於本頻道為您開啟 **{self.company_name}** 的**即時成交追蹤**。",
            ephemeral=True,
            allowed_mentions=build_allowed_mentions([]),
        )


async def cmd_season_report(
    interaction: discord.Interaction,
    board: app_commands.Choice[str] | None = None,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    try:
        season_doc, report = await bot.api.get_latest_season_report(use_cache=True)
        if not season_doc or not any(report.values()):
            await interaction.followup.send("目前查無可顯示的商業季度報告資料。")
            return

        # 批次解析前 10 名涉及的公司名稱與玩家名稱
        cids = {
            r["companyId"]
            for key in ("price", "profit", "value", "capital")
            for r in report.get(key, [])[:10]
            if r.get("companyId")
        }
        uids = {
            r["userId"]
            for r in report.get("wealth", [])[:10]
            if r.get("userId")
        }

        c_infos, u_infos = await asyncio.gather(
            asyncio.gather(*(bot.api.get_company_info_http(cid) for cid in cids)),
            asyncio.gather(*(bot.api.get_user_info_http(uid) for uid in uids)),
        )
        company_names = {
            cid: (info or {}).get("companyName") or cid[:8]
            for cid, info in zip(cids, c_infos)
        }
        user_names = {}
        for uid, info in zip(uids, u_infos):
            uname = (info or {}).get("name")
            user_names[uid] = uname or uid[:8]
            if uname:
                await bot._run_db(bot.store.upsert_user, user_id=uid, name=uname)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢商業季度報告", exc), ephemeral=True)
        return

    initial_tab = board.value if board else "profit"
    embed = build_season_report_embed(
        season_doc,
        report,
        company_names,
        user_names,
        tab=initial_tab,
    )
    view = SeasonReportView(
        season_doc,
        report,
        company_names,
        user_names,
        active_tab=initial_tab,
    )
    await interaction.followup.send(embed=embed, view=view)


async def cmd_chart(
    interaction: discord.Interaction,
    company: str,
    chart_type: app_commands.Choice[str] | None = None,
    timeframe: app_commands.Choice[str] | None = None,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    ctype = chart_type.value if chart_type else "line"
    tf = timeframe.value if timeframe else "24h"
    try:
        raw_q = company.strip()
        url_cid = extract_acgn_company_id(raw_q)
        data = None
        if url_cid or (len(raw_q) == 17 and raw_q.isalnum()):
            data = await bot.api.resolve_company(raw_q)
        else:
            fuzzy_hits = search_museum_companies_fuzzy(bot.company_catalog, raw_q, limit=5) if bot.company_catalog else []
            if fuzzy_hits:
                data = await bot.api.get_company_detail(str(fuzzy_hits[0]["_id"]), use_cache=True)
            if not data:
                data = await bot.api.resolve_company(raw_q)
        if not data:
            await interaction.followup.send(f"找不到符合「{company}」的公司。")
            return

        embed, file = await build_company_chart_message(
            bot.api,
            data,
            chart_type=ctype,
            timeframe=tf,
            store=bot.store,
        )
        view = CompanyChartView(
            company_id=str(data["_id"]),
            requester_id=interaction.user.id,
            chart_type=ctype,
            timeframe=tf,
        )
        await interaction.followup.send(embed=embed, file=file, view=view)
    except ValueError as val_exc:
        await interaction.followup.send(str(val_exc), ephemeral=True)
    except Exception as exc:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("/chart 查詢失敗 (%s, company=%s): %s", err_id, company, exc)
        await interaction.followup.send(f"產生圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=True)


async def cmd_stock(
    interaction: discord.Interaction,
    company: str,
    vip_level: app_commands.Range[int, 0, 5] | None = None,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    fuzzy_note: str | None = None
    fuzzy_candidates: list[dict] = []
    try:
        raw_q = company.strip()
        url_cid = extract_acgn_company_id(raw_q)
        data = None
        if url_cid or (len(raw_q) == 17 and raw_q.isalnum()):
            data = await bot.api.resolve_company(raw_q)
        else:
            fuzzy_hits = search_museum_companies_fuzzy(bot.company_catalog, raw_q, limit=25) if bot.company_catalog else []
            if fuzzy_hits:
                top_score = _score_museum_company_match(fuzzy_hits[0], raw_q)
                data = await bot.api.get_company_detail(str(fuzzy_hits[0]["_id"]), use_cache=True)
                if data and top_score < 950.0 and len(fuzzy_hits) > 1:
                    fuzzy_candidates = fuzzy_hits
                    fuzzy_note = f"模糊搜尋「{raw_q}」共找到 `{len(fuzzy_hits)}` 家相近公司，已顯示最接近結果（可於下方選單切換）："
            if not data:
                data = await bot.api.resolve_company(raw_q)
        if not data:
            await interaction.followup.send(f"找不到符合「{company}」的公司。")
            return

        cid = data["_id"]
        vip_extra, (chair_disp, mgr_disp) = await asyncio.gather(
            bot.api.get_company_vip_extra_shares(cid),
            resolve_company_officers(bot.api, bot.store, data),
        )
        effective_vip = vip_level if vip_level is not None else 0
    except Exception as exc:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("/stock 查詢失敗 (%s, company=%s): %s", err_id, company, exc)
        await interaction.followup.send(f"查詢失敗，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=True)
        return

    embed = build_company_embed(
        data,
        vip_level=effective_vip,
        vip_extra_shares=vip_extra,
        bound_position=None,
        chairman_display=chair_disp,
        manager_display=mgr_disp,
    )
    view = CompanyDashboardView(
        company_id=cid,
        requester_id=interaction.user.id,
        manual_vip_level=vip_level,
        active_tab="overview",
        fuzzy_candidates=fuzzy_candidates,
    )
    await interaction.followup.send(content=fuzzy_note, embed=embed, view=view)


async def cmd_bind(interaction: discord.Interaction, user: str) -> None:
    bot = _get_bot()
    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(user)
    discord_uid = int(interaction.user.id)
    tracked_acgn_ids: list[str] = []
    _acquire_bind_inflight(bot, discord_user_id=discord_uid, acgn_user_id=uid)
    if uid:
        tracked_acgn_ids.append(uid)
    try:
        # 1) 於每使用者鎖內記錄起始代次（含目標 ACGN ID 代次）並先檢查自己是否已有綁定（免多打外部 API）
        async with bot.get_bind_user_lock(discord_uid):
            start_gen = _get_bind_state_generation(bot, discord_uid)
            start_acgn_gen = _get_acgn_bind_state_generation(bot, uid)
            start_db_acgn_gen = await bot._run_db(bot.store.get_acgn_bind_generation, uid)
            existing_self = await bot._run_db(bot.store.get_bound_account, discord_uid)
        if existing_self is not None:
            if existing_self.acgn_user_id == uid:
                await interaction.followup.send(
                    f"ℹ️ 你目前已經綁定 ACGN 帳號 **{existing_self.acgn_user_name}**（`{existing_self.acgn_user_id}`），無需重複綁定。",
                    ephemeral=True,
                )
                return
            await interaction.followup.send(
                f"⛔ 你目前已綁定 ACGN 帳號 **{existing_self.acgn_user_name}**（`{existing_self.acgn_user_id}`），禁止重複綁定。\n"
                "若要更換綁定帳號，請先執行 `/unbind` 解除現有綁定後再重新 `/bind`。",
                ephemeral=True,
            )
            return

        # 2) 解析並確認 ACGN 帳號存在
        acgn_name = await _resolve_acgn_account_name(uid)
        if not acgn_name:
            all_saved = await bot._run_db(bot.store.search_users, "", limit=5000, discord_user_id=interaction.user.id)
            q_low = uid.lower()
            exact_saved = [
                u for u in all_saved
                if (u.name or "").strip().lower() == q_low
                or ((u.alias or "").strip().lower() == q_low and u.alias.strip())
            ]
            if len(exact_saved) == 1:
                uid = exact_saved[0].user_id
                if uid and uid not in tracked_acgn_ids:
                    _acquire_bind_inflight(bot, acgn_user_id=uid)
                    tracked_acgn_ids.append(uid)
                start_acgn_gen = _get_acgn_bind_state_generation(bot, uid)
                start_db_acgn_gen = await bot._run_db(bot.store.get_acgn_bind_generation, uid)
                acgn_name = await _resolve_acgn_account_name(uid) or exact_saved[0].name

        if not acgn_name:
            await interaction.followup.send(
                f"找不到 ACGN 帳號 `{uid}`，請確認 ACGN User ID（個人頁網址 `/accountInfo/` 後方的字串）是否正確，或從下拉選單選取。",
                ephemeral=True,
            )
            return

        # 3) 檢查目標 ACGN 帳號是否已被其他 Discord 帳號綁定
        existing_acgn = await bot._run_db(bot.store.get_bound_account_by_acgn_id, uid)
        if existing_acgn is not None and existing_acgn.discord_user_id != interaction.user.id:
            await interaction.followup.send(
                f"⛔ ACGN 帳號 **{acgn_name}**（`{uid}`）已被其他 Discord 帳號綁定，禁止重複綁定。",
                ephemeral=True,
            )
            return

        # 4) 檢查是否遭金管會禁止編輯個人簡介
        try:
            acct = await bot.api.get_account_info(uid, use_cache=True)
            ban_list = (acct.get("profile") or {}).get("ban") or [] if acct else []
            if "editUserAbout" in ban_list:
                await interaction.followup.send(
                    f"⛔ ACGN 帳號 **{acgn_name}**（`{uid}`）目前被金融管理會禁止編輯個人簡介，無法透過簡介驗證碼自動綁定。\n"
                    "請聯繫 Bot 開發者協助人工驗證與綁定。",
                    ephemeral=True,
                )
                return
        except Exception as exc:
            log.debug("檢查 profile.ban 失敗（略過不阻擋驗證流程）: %s", exc)

        # 5) 產生 10 分鐘有效的個人簡介驗證碼（僅存記憶體，透過每使用者鎖、代次與二次狀態檢查協調）
        abort_msg: str | None = None
        async with bot.get_bind_user_lock(discord_uid):
            current_gen = _get_bind_state_generation(bot, discord_uid)
            current_acgn_gen = _get_acgn_bind_state_generation(bot, uid)
            current_db_acgn_gen = await bot._run_db(bot.store.get_acgn_bind_generation, uid)
            existing_self_after = await bot._run_db(bot.store.get_bound_account, discord_uid)
            if existing_self_after is not None:
                if existing_self_after.acgn_user_id == uid:
                    abort_msg = (
                        f"ℹ️ 你目前已經綁定 ACGN 帳號 **{existing_self_after.acgn_user_name}**"
                        f"（`{existing_self_after.acgn_user_id}`），無需重複綁定。"
                    )
                else:
                    abort_msg = (
                        f"⛔ 你目前已綁定 ACGN 帳號 **{existing_self_after.acgn_user_name}**"
                        f"（`{existing_self_after.acgn_user_id}`），禁止重複綁定。\n"
                        "若要更換綁定帳號，請先執行 `/unbind` 解除現有綁定後再重新 `/bind`。"
                    )
            elif (
                current_gen != start_gen
                or current_acgn_gen != start_acgn_gen
                or current_db_acgn_gen != start_db_acgn_gen
            ):
                abort_msg = (
                    "⚠️ 帳號綁定狀態在本次 `/bind` 查詢期間已有變更，"
                    "已自動取消這次驗證碼建立；如需綁定請重新執行 `/bind`。"
                )
            else:
                existing_acgn_after = await bot._run_db(bot.store.get_bound_account_by_acgn_id, uid)
                if existing_acgn_after is not None and existing_acgn_after.discord_user_id != discord_uid:
                    abort_msg = (
                        f"⛔ ACGN 帳號 **{acgn_name}**（`{uid}`）已被其他 Discord 帳號綁定，禁止重複綁定。"
                    )
                else:
                    now = time.time()
                    if len(bot._pending_binds) > 500:
                        bot._pending_binds = {
                            k: v for k, v in bot._pending_binds.items()
                            if float(v.get("expires_at", 0.0)) > now
                        }
                    code = _generate_bind_verify_code()
                    expires_at = now + BIND_VERIFY_TTL_SEC
                    bot._pending_binds[discord_uid] = {
                        "acgn_user_id": uid,
                        "acgn_name": acgn_name,
                        "code": code,
                        "expires_at": expires_at,
                        "acgn_generation": current_acgn_gen,
                        "db_acgn_generation": current_db_acgn_gen,
                    }
    finally:
        _release_bind_inflight(bot, discord_user_id=discord_uid, acgn_user_ids=tracked_acgn_ids)

    if abort_msg is not None:
        await interaction.followup.send(abort_msg, ephemeral=True)
        return

    embed = discord.Embed(
        title="🔐 請先驗證 ACGN 帳號所有權",
        description=(
            f"欲綁定帳號：**{acgn_name}**（`{uid}`）\n\n"
            f"**步驟 1**：前往 [ACGN 個人資訊頁]({BASE_URL}/accountInfo/{uid})，點擊編輯個人資訊。\n"
            f"**步驟 2**：將以下驗證碼貼到「**個人簡介**」任一處並按下儲存：\n"
            f"```\n{code}\n```"
            f"**步驟 3**：儲存後回到這裡，點擊下方「**✅ 我已貼上，立即驗證**」。\n\n"
            "• 📱 **手機版快速複製**：直接長按本訊息選「複製文字」，或點下方「**📋 單獨顯示驗證碼**」取得純文字驗證碼。\n"
            f"• 有效期限：<t:{int(expires_at)}:R>（10 分鐘內有效）\n"
            "• 驗證完成後即可把個人簡介裡的驗證碼刪除。"
        ),
        color=discord.Color.blurple(),
    )
    _set_timed_footer(embed)
    view = BindVerifyView(
        discord_user_id=interaction.user.id,
        acgn_user_id=uid,
        acgn_name=acgn_name,
        code=code,
        expires_at=expires_at,
    )
    await interaction.followup.send(content=code, embed=embed, view=view, ephemeral=True)


async def cmd_unbind(interaction: discord.Interaction) -> None:
    bot = _get_bot()
    await interaction.response.defer(ephemeral=True)
    discord_uid = int(interaction.user.id)
    async with bot.get_bind_user_lock(discord_uid):
        removed = await bot._run_db(bot.store.unbind_account_returning, discord_uid)
        _invalidate_pending_bind(bot, discord_uid)
        if removed is not None and removed.acgn_user_id:
            _bump_acgn_bind_state_generation(bot, removed.acgn_user_id)
    if removed is not None:
        await bot._run_db(bot.refresh_bound_display_names_sync)
        await interaction.followup.send("已解除你的 ACGN 帳號綁定。", ephemeral=True)
    else:
        await interaction.followup.send("你目前尚未綁定任何 ACGN 帳號。", ephemeral=True)


async def cmd_set_display_name(
    interaction: discord.Interaction,
    name: str = "",
    use_discord_name: bool = False,
) -> None:
    bot = _get_bot()
    bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
    if not bound:
        await interaction.response.send_message(
            "⛔ 你尚未綁定 ACGN 帳號，請先使用 `/bind` 完成綁定後再設定公開顯示名稱。",
            ephemeral=True,
        )
        return

    raw_target = name.strip()
    if not raw_target and use_discord_name:
        raw_target = str(getattr(interaction.user, "display_name", "") or getattr(interaction.user, "name", "")).strip()

    try:
        updated = await bot._run_db(bot.store.set_bound_display_name, interaction.user.id, raw_target)
    except ValueError as exc:
        await interaction.response.send_message(
            f"⛔ {exc}請移除 `http(s)://`、`www.` 或邀請連結後再試。",
            ephemeral=True,
        )
        return
    await bot._run_db(bot.refresh_bound_display_names_sync)
    if not updated:
        await interaction.response.send_message("⛔ 找不到你的綁定紀錄，請重新執行 `/bind`。", ephemeral=True)
        return
    if updated.display_name:
        await interaction.response.send_message(
            f"✅ 已將你綁定的 ACGN 帳號（`{updated.acgn_user_id}`）公開顯示名稱設為 **{escape_markdown_link_label(updated.display_name)}**。\n"
            "往後在即時成交／新單通知、公司股東與玩家查詢中皆會以此名稱顯示。",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            f"✅ 已清除你的自訂公開顯示名稱（`{updated.acgn_user_id}`），將恢復顯示官方帳號名稱。",
            ephemeral=True,
        )


async def cmd_me(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 1, 20] = 10,
    public: bool = False,
) -> None:
    bot = _get_bot()
    bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
    if not bound:
        await interaction.response.send_message(
            "你尚未綁定 ACGN 帳號，請先使用 `/bind` 綁定。",
            ephemeral=True,
        )
        return

    ephemeral = not public
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        embed, err = await build_holdings_embed(
            bot.api,
            bot.store,
            bound.acgn_user_id,
            limit=limit,
            viewer_discord_id=interaction.user.id if (ephemeral or interaction.guild_id is None) else None,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /me 查詢個人資料失敗", err_id)
        await interaction.followup.send(f"查詢個人資料時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not embed:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return
    await interaction.followup.send(embed=embed, view=HoldingsActionView(bound.acgn_user_id, ephemeral=ephemeral), ephemeral=ephemeral)


async def cmd_dividends(
    interaction: discord.Interaction,
    user: str | None = None,
    max_companies: app_commands.Range[int, 1, 30] = 15,
    include_vip_dilution: bool = True,
    public: bool = False,
) -> None:
    bot = _get_bot()
    target_uid = _normalize_user_id_input(user) if user else None
    is_self = not target_uid
    if is_self:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請從選單選取玩家，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        target_uid = bound.acgn_user_id

    ephemeral = (not public) if is_self else False
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        embed, err = await build_portfolio_dividends_embed(
            bot.api,
            bot.store,
            target_uid,
            max_companies=max_companies,
            include_vip_dilution=include_vip_dilution,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /dividends 統計失敗", err_id)
        await interaction.followup.send(f"統計本季預估總分紅時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not embed:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return
    await interaction.followup.send(
        embed=embed,
        view=DividendsChartView(
            target_uid,
            max_companies=max_companies,
            include_vip_dilution=include_vip_dilution,
            ephemeral=ephemeral,
        ),
        ephemeral=ephemeral,
    )


async def cmd_vip_plan(
    interaction: discord.Interaction,
    user: str | None = None,
    company: str | None = None,
    mode: app_commands.Choice[str] | None = None,
    max_companies: app_commands.Range[int, 1, 30] = 15,
    public: bool = False,
) -> None:
    bot = _get_bot()
    target_uid = _normalize_user_id_input(user) if user else None
    used_self_binding = False
    if not target_uid:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if bound:
            target_uid = bound.acgn_user_id
            used_self_binding = True

    ephemeral = (not public) if used_self_binding else False

    if company:
        await interaction.response.defer(ephemeral=ephemeral)
        try:
            embed, err = await build_single_company_vip_embed(
                bot.api,
                bot.store,
                company,
                user_id=target_uid,
            )
        except Exception:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("[%s] /vip_plan 單一公司試算失敗", err_id)
            await interaction.followup.send(f"試算單一公司 VIP 門檻時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
            return
        if not embed:
            await interaction.followup.send(err, ephemeral=ephemeral)
            return
        await interaction.followup.send(embed=embed, ephemeral=ephemeral)
        return

    if not target_uid:
        await interaction.response.send_message(
            "請從選單選取玩家、指定 `company` 試算單一公司，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
            ephemeral=True,
        )
        return

    chosen_mode = mode.value if mode else "maintain"
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        ctx, err = await fetch_vip_plan_context(
            bot.api,
            bot.store,
            target_uid,
            max_companies=max_companies,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /vip_plan 消費規劃失敗", err_id)
        await interaction.followup.send(f"試算 VIP 產品消費規劃時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not ctx:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return

    if not ctx["entries"] and chosen_mode != "purchases":
        chosen_mode = "purchases"
    embed, _ = build_vip_plan_embed(ctx, mode=chosen_mode, page=0)
    view = VipPlanView(ctx, mode=chosen_mode)
    await interaction.followup.send(embed=embed, view=view, ephemeral=ephemeral)


async def cmd_player(
    interaction: discord.Interaction,
    user: str | None = None,
    limit: app_commands.Range[int, 1, 20] = 10,
    public: bool = False,
) -> None:
    bot = _get_bot()
    raw_q = user.strip() if user else ""
    fuzzy_note: str | None = None
    fuzzy_candidates: list[SavedUser] = []
    target_uid: str | None = None
    is_self = False

    if raw_q:
        links = extract_acgn_links(raw_q)
        norm_uid = _normalize_user_id_input(raw_q)
        if links or (len(norm_uid) == 17 and norm_uid.isalnum()) or norm_uid.startswith("!"):
            target_uid = norm_uid
        else:
            all_users = await bot._run_db(bot.store.search_users, "", limit=5000, discord_user_id=interaction.user.id)
            matched_users = search_saved_users_fuzzy(all_users, raw_q, limit=25, allow_fuzzy=True)
            if matched_users:
                picked = matched_users[0]
                target_uid = picked.user_id
                if _score_saved_user_match(picked, raw_q) < 100.0 and len(matched_users) > 1:
                    fuzzy_candidates = matched_users
                    fuzzy_note = f"模糊搜尋「{raw_q}」共找到 `{len(matched_users)}` 位相近玩家，已顯示最接近結果（可於下方選單切換）："
            else:
                target_uid = norm_uid
    else:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請從選單選取玩家、輸入玩家名稱，或先用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        target_uid = bound.acgn_user_id
        is_self = True

    ephemeral = (not public) if is_self else False
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        embed, err = await build_holdings_embed(
            bot.api,
            bot.store,
            target_uid,
            limit=limit,
            viewer_discord_id=interaction.user.id if (ephemeral or interaction.guild_id is None) else None,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /player 查詢玩家資料失敗", err_id)
        await interaction.followup.send(f"查詢玩家資料時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not embed:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return
    await interaction.followup.send(
        content=fuzzy_note,
        embed=embed,
        view=HoldingsActionView(target_uid, limit=limit, fuzzy_candidates=fuzzy_candidates, ephemeral=ephemeral),
        ephemeral=ephemeral,
    )


async def cmd_user_add(
    interaction: discord.Interaction,
    user: str,
    alias: str = "",
) -> None:
    bot = _get_bot()
    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(user)
    acgn_name = await _resolve_acgn_account_name(uid)
    if not acgn_name:
        await interaction.followup.send(
            f"找不到玩家 `{uid}`，請從選單選取或確認 User ID 是否正確。",
            ephemeral=True,
        )
        return

    await bot._run_db(bot.store.upsert_user, user_id=uid, name=acgn_name)
    await bot._run_db(bot.store.set_user_roster_pref, discord_user_id=interaction.user.id, user_id=uid, alias=alias, pinned=True)
    alias_txt = f"（別稱：`{alias.strip()}`）" if alias.strip() else ""
    await interaction.followup.send(
        f"已於你的**個人名冊**釘選玩家 ★ **{acgn_name}**{alias_txt}，往後在任何伺服器與私訊都會優先顯示於你的下拉選單最上方（不影響其他使用者）。",
        ephemeral=True,
    )


async def cmd_user_remove(interaction: discord.Interaction, user: str) -> None:
    bot = _get_bot()
    uid = _normalize_user_id_input(user)
    removed = await bot._run_db(bot.store.remove_user_roster_pref, discord_user_id=interaction.user.id, user_id=uid)
    if removed:
        await interaction.response.send_message(
            f"已從你的**個人名冊**取消玩家 `{uid}` 的釘選與自訂別稱（不影響其他使用者）。",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "你的個人名冊中目前沒有該玩家的釘選或自訂別稱紀錄。",
            ephemeral=True,
        )


async def cmd_sub_schedule(
    interaction: discord.Interaction,
    company: str,
    interval_minutes: app_commands.Range[int, 1, 1440] = 60,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_scheduled_sub,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=comp["_id"],
            company_name=comp.get("companyName", comp["_id"]),
            interval_minutes=interval_minutes,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 訂閱 **{comp.get('companyName')}** 定時推播：每 `{interval_minutes}` 分鐘在本頻道 @通知。",
        allowed_mentions=build_allowed_mentions([interaction.user.id]),
    )


async def cmd_unsub_schedule(interaction: discord.Interaction, company: str | None = None) -> None:
    bot = _get_bot()
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="sched"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何定時推播訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="sched")
        await interaction.response.send_message("請從下方選單勾選要取消的定時推播：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_scheduled_sub, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(
            f"已取消你的 **{comp.get('companyName') if comp else cid}** 定時推播。",
            allowed_mentions=build_allowed_mentions([]),
        )
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的定時推播。")


async def cmd_sub_price(interaction: discord.Interaction, company: str) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_price_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=comp["_id"],
            company_name=comp.get("companyName", comp["_id"]),
            last_price=comp.get("lastPrice"),
            list_price=comp.get("listPrice"),
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 股價更新通知"
        f"（目前最後價 `${fmt_num(comp.get('lastPrice'))}` / 參考價 `${fmt_num(comp.get('listPrice'))}`），變動時將 @通知。",
        allowed_mentions=build_allowed_mentions([interaction.user.id]),
    )


async def cmd_unsub_price(interaction: discord.Interaction, company: str | None = None) -> None:
    bot = _get_bot()
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="price"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何股價更新通知訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="price")
        await interaction.response.send_message("請從下方選單勾選要取消的股價更新通知：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_price_alert, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(
            f"已取消你的 **{comp.get('companyName') if comp else cid}** 股價更新通知。",
            allowed_mentions=build_allowed_mentions([]),
        )
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的股價更新通知。")


async def cmd_sub_target(
    interaction: discord.Interaction,
    company: str,
    direction: app_commands.Choice[str],
    target_price: app_commands.Range[int, 1, 100000000],
    price_type: app_commands.Choice[str] | None = None,
    one_shot: bool = True,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    field_val = price_type.value if price_type else "lastPrice"
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        alert_id = await bot._run_db(
            bot.store.add_target_price_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=comp["_id"],
            company_name=comp.get("companyName", comp["_id"]),
            price_field=field_val,
            direction=direction.value,
            target_price=target_price,
            one_shot=one_shot,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    mode_text = "單次觸發" if one_shot else "持續監控"
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 建立指定價位通知（編號 `#{alert_id}`）：**{comp.get('companyName')}** "
        f"{PRICE_FIELD_LABEL[field_val]} **{DIRECTION_LABEL[direction.value]} `${fmt_num(target_price)}`**（{mode_text}），達標時將 @通知。",
        allowed_mentions=build_allowed_mentions([interaction.user.id]),
    )


async def cmd_unsub_target(interaction: discord.Interaction, alert_id: int | None = None) -> None:
    bot = _get_bot()
    if alert_id is None:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="target"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何指定價位通知。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="target")
        await interaction.response.send_message("請從下方選單勾選要取消的指定價位通知：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    removed = await bot._run_db(bot.store.remove_target_price_alert, interaction.channel_id, interaction.user.id, alert_id)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(f"已取消你的指定價位通知 `#{alert_id}`。")
    else:
        await interaction.followup.send(f"本頻道找不到屬於你的編號 `#{alert_id}` 通知。")


async def cmd_sub_orders(
    interaction: discord.Interaction,
    company: str,
    order_type: app_commands.Choice[str] | None = None,
    include_cancel: bool = False,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    cid = comp["_id"]
    wtype = order_type.value if order_type else "both"

    # 先取得目前盤面掛單作為基準快照，避免既有舊單立即洗版
    try:
        buy_orders, sell_orders = await asyncio.gather(
            bot.api.get_company_orders(cid, "buy", offset=0, use_cache=False),
            bot.api.get_company_orders(cid, "sell", offset=0, use_cache=False),
        )
        seen_ids = [str(o["_id"]) for o in (buy_orders + sell_orders) if o.get("_id")]
    except Exception:
        seen_ids = []

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_order_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=cid,
            company_name=comp.get("companyName", cid),
            watch_type=wtype,
            seen_order_ids=seen_ids,
            watch_cancel=bool(include_cancel),
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot._run_db(bot._record_log_watermark, cid, "order", created_ms=int(time.time() * 1000))
    await bot.sync_realtime_watchers()
    cancel_suffix = "｜含撤單" if include_cancel else ""
    event_desc = "有新掛單或玩家撤單時" if include_cancel else "有新掛單時"
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 新買賣單追蹤"
        f"（追蹤類型：**{ORDER_WATCH_LABEL[wtype]}{cancel_suffix}**），{event_desc}將在本頻道 @通知。",
        allowed_mentions=build_allowed_mentions([interaction.user.id]),
    )


async def cmd_unsub_orders(interaction: discord.Interaction, company: str | None = None) -> None:
    bot = _get_bot()
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="order"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何新買賣單追蹤訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="order")
        await interaction.response.send_message("請從下方選單勾選要取消的新買賣單追蹤：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_order_alert, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(
            f"已取消你的 **{comp.get('companyName') if comp else cid}** 新買賣單追蹤通知。",
            allowed_mentions=build_allowed_mentions([]),
        )
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的新買賣單追蹤。")


async def cmd_foundations(
    interaction: discord.Interaction,
    foundation: str | None = None,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    try:
        try:
            items = await bot.api.get_all_foundations(keyword="", use_cache=False)
        except AttributeError:
            items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢新創計畫", exc), ephemeral=True)
        return

    if foundation and foundation.strip():
        raw_q = foundation.strip()
        links = extract_acgn_links(raw_q)
        q = links[0][1] if links else raw_q

        scored: list[tuple[float, int, dict]] = []
        for f in items:
            sc = _score_museum_company_match(f, q)
            if sc > 0:
                total_inv = sum(int(i.get("amount") or 0) for i in (f.get("invest") or []))
                scored.append((sc, total_inv, f))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

        if not scored:
            # 若該新創剛結算成功上市，自動提示已上市
            comp = await bot.api.get_company_detail(q, use_cache=True)
            if comp:
                cname = comp.get("companyName") or q
                await interaction.followup.send(
                    f"新創計畫 **{cname}** 已成功上市！請改用 `/stock` 查詢該公司資料。",
                    allowed_mentions=build_allowed_mentions([]),
                )
                return
            await interaction.followup.send(f"目前進行中的新創計畫中找不到符合「{raw_q}」的項目。")
            return

        best_score, _, target = scored[0]
        fuzzy_note: str | None = None
        ordered_items = items
        if not links and best_score < 950.0 and len(scored) > 1:
            matched_ids = {str(f.get("_id") or "") for _, _, f in scored}
            ordered_items = [f for _, _, f in scored] + [
                f for f in items if str(f.get("_id") or "") not in matched_ids
            ]
            fuzzy_note = f"模糊搜尋「{raw_q}」共找到 `{len(scored)}` 項相近新創，已顯示最接近結果（可於下方選單切換）："

        uids = {str(f["founder"]) for f in ordered_items[:15] if f.get("founder")}
        founder_map = await _resolve_foundation_user_names(uids)
        embed = await build_foundation_detail_embed(target)
        view = FoundationBrowserView(ordered_items, founder_map, selected_fid=str(target.get("_id") or ""))
        await interaction.followup.send(content=fuzzy_note, embed=embed, view=view)
        return

    if not items:
        await interaction.followup.send("目前沒有進行中的新創計畫。")
        return

    uids = {str(f["founder"]) for f in items[:15] if f.get("founder")}
    founder_map = await _resolve_foundation_user_names(uids)
    embed = await _build_foundations_list_embed(items, founder_map)
    view = FoundationBrowserView(items, founder_map, selected_fid=None)
    await interaction.followup.send(embed=embed, view=view)


async def cmd_sub_foundation(interaction: discord.Interaction) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    try:
        try:
            items = await bot.api.get_all_foundations(keyword="", use_cache=False)
        except AttributeError:
            items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
        seen_ids = [str(f["_id"]) for f in items if f.get("_id")]
        for f in items:
            await bot.schedule_foundation_end_check_async(f)
    except Exception:
        items = []
        seen_ids = []

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_foundation_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            seen_foundation_ids=seen_ids,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟本頻道的**新創計畫通知**（目前盤面已有 `{len(items)}` 筆進行中新創計畫），"
        "之後有新公司發起新創、或新創到期結算（成功上市／失敗）時皆會自動 @通知。"
    )


async def cmd_unsub_foundation(interaction: discord.Interaction) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    removed = await bot._run_db(bot.store.remove_foundation_alert, interaction.channel_id, interaction.user.id)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send("已取消你在本頻道的新創計畫通知。")
    else:
        await interaction.followup.send("你在本頻道尚未訂閱新創計畫通知。")


async def cmd_sub_foundation_invest(
    interaction: discord.Interaction,
    foundation: str,
) -> None:
    bot = _get_bot()
    await interaction.response.defer(ephemeral=True)
    try:
        try:
            items = await bot.api.get_all_foundations(keyword="", use_cache=False)
        except AttributeError:
            items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢新創計畫", exc), ephemeral=True)
        return

    raw_q = foundation.strip()
    links = extract_acgn_links(raw_q)
    q = links[0][1] if links else raw_q

    scored: list[tuple[float, int, dict]] = []
    for f in items:
        sc = _score_museum_company_match(f, q)
        if sc > 0:
            total_inv = sum(int(i.get("amount") or 0) for i in (f.get("invest") or []))
            scored.append((sc, total_inv, f))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

    if not scored:
        try:
            comp = await bot.api.get_company_detail(q, use_cache=True)
        except Exception:
            comp = None
        if comp:
            cname = comp.get("companyName") or q
            await interaction.followup.send(
                f"新創計畫 **{cname}** 已成功上市！請改用 `/sub_price`、`/sub_orders`、`/sub_trades` 或 `/sub_vip` 訂閱該公司。",
                ephemeral=True,
                allowed_mentions=build_allowed_mentions([]),
            )
            return
        await interaction.followup.send(
            f"目前進行中的新創計畫中找不到符合「{raw_q}」的項目。",
            ephemeral=True,
        )
        return

    target = scored[0][2]
    fid = str(target.get("_id") or "")
    cname = str(target.get("companyName") or fid)
    await open_foundation_invest_setup(
        interaction,
        fid=fid,
        cname=cname,
        foundation=target,
        use_followup=True,
    )


async def cmd_unsub_foundation_invest(
    interaction: discord.Interaction,
    foundation: str | None = None,
) -> None:
    bot = _get_bot()
    if foundation and foundation.strip():
        raw_q = foundation.strip()
        links = extract_acgn_links(raw_q)
        q = links[0][1] if links else raw_q
        deferred = False
        if bot._get_foundation_invest_lock(q).locked():
            await interaction.response.defer(ephemeral=True)
            deferred = True
        removed, already_settled = await bot.remove_foundation_invest_alert_locked(
            interaction.channel_id,
            interaction.user.id,
            q,
        )
        if not removed and not already_settled:
            subs = await bot._run_db(
                bot.store.list_channel_foundation_invest_alerts,
                interaction.channel_id,
                user_id=interaction.user.id,
            )
            matched = next(
                (s for s in subs if q.lower() in s.company_name.lower() or s.foundation_id == q),
                None,
            )
            if matched:
                if not deferred and bot._get_foundation_invest_lock(matched.foundation_id).locked():
                    await interaction.response.defer(ephemeral=True)
                    deferred = True
                removed, already_settled = await bot.remove_foundation_invest_alert_locked(
                    interaction.channel_id,
                    interaction.user.id,
                    matched.foundation_id,
                )
        if removed:
            msg = "已取消你在本頻道的該項新創投資即時追蹤。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg)
        elif already_settled:
            msg = "⚠️ 該新創剛剛已完成結算；若先前有勾選上市自動轉追蹤，請使用 `/subscriptions` 或 `/unsubscribe` 管理轉換後的訂閱。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            msg = "你在本頻道尚未追蹤該新創的投資異動。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        return

    options = await asyncio.to_thread(
        build_unsubscribe_options,
        bot.store,
        interaction.channel_id,
        interaction.user.id,
        category="foundation_invest",
    )
    if not options:
        await interaction.response.send_message(
            "你在本頻道目前沒有任何新創投資即時追蹤訂閱。",
            ephemeral=True,
        )
        return
    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="foundation_invest",
    )
    await interaction.response.send_message(
        "請勾選要取消的新創投資追蹤（支援多選）：",
        view=view,
        ephemeral=True,
    )


async def cmd_sub_trades(
    interaction: discord.Interaction,
    company: str,
    min_total: app_commands.Range[int, 0, 1000000000] = 0,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    cid = comp["_id"]
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_trade_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=cid,
            company_name=comp.get("companyName", cid),
            min_total=min_total,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot._run_db(bot._record_log_watermark, cid, "trade", created_ms=int(time.time() * 1000))
    await bot.sync_realtime_watchers()
    cond_txt = f"成交總額 ≥ `${fmt_num(min_total)}`" if min_total > 0 else "全部成交"
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 即時成交追蹤（條件：**{cond_txt}**），"
        "有新成交時將透過長連線即時 @通知。",
        allowed_mentions=build_allowed_mentions([interaction.user.id]),
    )


async def cmd_unsub_trades(interaction: discord.Interaction, company: str | None = None) -> None:
    bot = _get_bot()
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="trade"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何即時成交追蹤訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="trade")
        await interaction.response.send_message("請從下方選單勾選要取消的即時成交追蹤：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_trade_alert, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(
            f"已取消你的 **{comp.get('companyName') if comp else cid}** 即時成交追蹤。",
            allowed_mentions=build_allowed_mentions([]),
        )
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的即時成交追蹤。")


async def cmd_market_events(interaction: discord.Interaction) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    snap = bot.realtime.get_variables_snapshot()
    if not snap or "recordListPriceBegin" not in snap:
        try:
            snap = await bot.api.get_system_variables(use_cache=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢系統市場排程", exc), ephemeral=True)
            return

    now = time.time()
    embed = discord.Embed(
        title="⚡ ACGN 股市系統排程與門檻",
        url=BASE_URL,
        color=discord.Color.teal(),
    )

    for ev_key in MARKET_EVENT_ORDER:
        meta = MARKET_EVENT_META[ev_key]
        b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
        e_sec = _var_unix_sec(snap.get(meta["end_key"]))
        if b_sec and e_sec:
            if now < b_sec:
                state = f"⏳ 尚未進入區間（<t:{b_sec}:R>開始）"
            elif now <= e_sec:
                state = f"🟢 **已進入隨機觸發區間**（<t:{e_sec}:R>截止）"
            else:
                state = "🔄 等待官方結算更新"
            val = f"<t:{b_sec}:d> <t:{b_sec}:T> ～ <t:{e_sec}:d> <t:{e_sec}:T>\n{state}"
        else:
            val = "尚未取得資料"
        embed.add_field(name=str(meta["label"]), value=val, inline=False)

    high_th = snap.get("highPriceThreshold")
    low_th = snap.get("lowPriceThreshold")
    embed.add_field(name="高價公司價格下限", value=f"`${fmt_num(high_th)}`", inline=True)
    embed.add_field(name="低價公司價格上限", value=f"`${fmt_num(low_th)}`", inline=True)
    _set_timed_footer(embed, "可使用 /sub_market_events 在伺服器頻道開啟即時通知")
    await interaction.followup.send(embed=embed)


async def cmd_sub_market_events(
    interaction: discord.Interaction,
    event: app_commands.Choice[str],
    notify_mode: app_commands.Choice[str] | None = None,
    lead_minutes: app_commands.Range[int, 0, 60] = 0,
) -> None:
    bot = _get_bot()
    mode_val = notify_mode.value if notify_mode else "both"
    eff_lead = int(lead_minutes) if mode_val in ("both", "window_start") else 0
    target_events = list(MARKET_EVENT_ORDER) if event.value == "all" else [event.value]
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_market_event_alerts_batch,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            event_types=target_events,
            notify_mode=mode_val,
            lead_minutes=eff_lead,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.response.send_message(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.reschedule_market_window_reminders_async(target_events)
    ev_names = "、".join(str(MARKET_EVENT_META[k]["short"]) for k in target_events)
    mode_lbl = MARKET_NOTIFY_MODE_LABEL.get(mode_val, mode_val)
    lead_note = f"，進區間前 **提早 `{eff_lead}` 分鐘** 預警" if eff_lead > 0 else ""
    await interaction.response.send_message(
        f"已為 {interaction.user.mention} 開啟本頻道的系統市場事件通知：**{ev_names}**（模式：`{mode_lbl}`{lead_note}）。"
    )


async def cmd_unsub_market_events(
    interaction: discord.Interaction,
    event: app_commands.Choice[str] | None = None,
) -> None:
    bot = _get_bot()
    if event is None:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="market"
        )
        if not options:
            await interaction.response.send_message("你在這個頻道目前沒有任何系統市場事件訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="market")
        await interaction.response.send_message("請從下方選單勾選要取消的系統市場事件通知：", view=view, ephemeral=True)
        return

    targets = list(MARKET_EVENT_ORDER) if event.value == "all" else [event.value]
    removed = sum(
        1
        for ev_key in targets
        if await bot._run_db(bot.store.remove_market_event_alert, interaction.channel_id, interaction.user.id, ev_key)
    )
    if removed:
        await bot.reschedule_market_window_reminders_async(targets)
        await interaction.response.send_message(
            f"已為 {interaction.user.mention} 取消 **{removed}** 筆系統市場事件通知。"
        )
    else:
        await interaction.response.send_message("你在這個頻道沒有對應的系統市場事件訂閱。", ephemeral=True)


async def cmd_sub_vip(
    interaction: discord.Interaction,
    scope: app_commands.Choice[str],
    company: str | None = None,
) -> None:
    bot = _get_bot()
    sc = scope.value
    cfg = await bot._run_db(bot.get_current_intervals)
    poll_min = cfg["vip_watch_min"]

    if sc in ("all_vip", "all_holdings"):
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            scope_lbl = VIP_ALERT_SCOPE_LABEL.get(sc, sc)
            await interaction.response.send_message(
                f"⛔ 訂閱「**{scope_lbl}**」需要先綁定你的 ACGN 帳號，請先使用 `/bind` 完成驗證後再訂閱。\n"
                "（若只想監察特定公司的整體 Lv.5 名單異動，可改選 `指定單一公司` 並填入 `company`。）",
                ephemeral=True,
            )
            return
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_vip_alert,
                channel_id=interaction.channel_id,
                user_id=interaction.user.id,
                scope=sc,
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.response.send_message(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        scope_lbl = VIP_ALERT_SCOPE_LABEL.get(sc, sc)
        await interaction.response.send_message(
            f"已為 {interaction.user.mention} 開啟本頻道的 **VIP 監察通知（{scope_lbl}）**（綁定帳號：**{bound.acgn_user_name}**）。\n"
            f"• 輪詢週期：每 `{poll_min}` 分鐘背景檢查一次（首次將靜默建立基線，不補發歷史通知）\n"
            "• 通知規則：個人實際升級與 **Lv.5 降級**（忽略一般換季降級）、公司整體 Lv.5 名單進出，以及僅當你排在該公司 Lv.5 **第 7 名**時啟用全數 Lv.4 威脅提醒。"
        )
        return

    if not company or not company.strip():
        await interaction.response.send_message(
            "❌ 選擇「**指定單一公司**」時必須指定 `company` 參數，請從下拉選單挑選公司。",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    cid = str(comp["_id"])
    cname = str(comp.get("companyName") or cid)
    bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_vip_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            scope="company",
            company_id=cid,
            company_name=cname,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    if bound:
        mode_note = (
            f"已綁定 **{bound.acgn_user_name}**：同步追蹤個人實際升級／Lv.5 降級、整體 Lv.5 名單進出，"
            "以及當你排在第 7 名時的專屬全數 Lv.4 威脅提醒。"
        )
    else:
        mode_note = (
            "目前尚未 `/bind`：將監察該公司整體 Lv.5 名單進出異動；"
            "日後完成 `/bind` 即自動啟用個人 VIP 升級／Lv.5 降級與第 7 名專屬 Lv.4 威脅提醒。"
        )
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{cname}** 的 **VIP 監察通知**（每 `{poll_min}` 分鐘檢查，首次靜默建立基線）。\n"
        f"• {mode_note}",
        allowed_mentions=build_allowed_mentions([interaction.user.id]),
    )


async def cmd_unsub_vip(interaction: discord.Interaction, target: str | None = None) -> None:
    bot = _get_bot()
    if not target or not target.strip():
        options = await asyncio.to_thread(
            build_unsubscribe_options,
            bot.store,
            interaction.channel_id,
            interaction.user.id,
            category="vip",
        )
        if not options:
            await interaction.response.send_message("你在本頻道目前沒有任何 VIP 監察訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="vip")
        await interaction.response.send_message("請從下方選單勾選要取消的 VIP 監察通知：", view=view, ephemeral=True)
        return

    raw = target.strip()
    if raw in ("all_vip", "all_vip:"):
        removed = await bot._run_db(bot.store.remove_vip_alert, interaction.channel_id, interaction.user.id, "all_vip", "")
        if removed:
            await interaction.response.send_message("已取消你在本頻道的 **VIP 監察通知（全部 VIP 公司）**。")
        else:
            await interaction.response.send_message("你在本頻道尚未訂閱「全部 VIP 公司」VIP 監察。", ephemeral=True)
        return

    if raw in ("all_holdings", "all_holdings:"):
        removed = await bot._run_db(bot.store.remove_vip_alert, interaction.channel_id, interaction.user.id, "all_holdings", "")
        if removed:
            await interaction.response.send_message("已取消你在本頻道的 **VIP 監察通知（全部持股公司）**。")
        else:
            await interaction.response.send_message("你在本頻道尚未訂閱「全部持股公司」VIP 監察。", ephemeral=True)
        return

    await interaction.response.defer()
    if raw.startswith("company:"):
        cid = raw.split(":", 1)[1].strip()
        comp = await bot.api.get_company_detail(cid, use_cache=True) if cid else None
    else:
        comp = await bot.api.resolve_company(raw)
        cid = str(comp["_id"]) if comp else raw
    removed = await bot._run_db(bot.store.remove_vip_alert, interaction.channel_id, interaction.user.id, "company", cid)
    if removed:
        cname = str(comp.get("companyName")) if (comp and comp.get("companyName")) else cid
        await interaction.followup.send(
            f"已取消你的 **{cname}** VIP 監察通知。",
            allowed_mentions=build_allowed_mentions([]),
        )
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的 VIP 監察通知。")


async def cmd_unsubscribe(
    interaction: discord.Interaction,
    member: discord.Member | None = None,
) -> None:
    bot = _get_bot()
    target_uid = interaction.user.id
    target_label: str | None = None
    is_mod_action = False
    is_mod = _is_discord_moderator(interaction.user)

    if member is not None and member.id != interaction.user.id:
        if not is_mod:
            await interaction.response.send_message(
                "⛔ 僅限伺服器管理人員（具備管理員／管理伺服器／管理頻道／管理訊息權限）可取消其他成員的訂閱。",
                ephemeral=True,
            )
            return
        if _is_discord_moderator(member):
            await interaction.response.send_message(
                f"⛔ 無法取消其他管理人員（{member.mention}）的訂閱，僅可取消非管理人員的訂閱。",
                ephemeral=True,
            )
            return
        target_uid = member.id
        target_label = member.display_name
        is_mod_action = True

    # 管理人員未指定 member 時，額外於僅當事人可見的私密選單附上「非管理成員」管理下拉選單
    if is_mod and not is_mod_action:
        await interaction.response.defer(ephemeral=True)
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, target_uid, category="all"
        )
        mod_member_options = await build_mod_non_admin_member_options(
            bot.store, interaction.guild, interaction.channel_id, interaction.user.id
        )
        if not options and not mod_member_options:
            await interaction.followup.send("你在本頻道目前沒有任何訂閱項目。", ephemeral=True)
            return
        view = UnsubscribeView(
            interaction.channel_id,
            interaction.user.id,
            options,
            category="all",
            target_user_id=target_uid,
            target_label=target_label,
            mod_member_options=mod_member_options,
        )
        prompt = (
            "請從下方選單勾選要取消的訂閱項目（支援一次多選），或使用下方管理選單管理非管理成員："
            if (options and mod_member_options)
            else (
                "🛡️ 管理人員模式：你在本頻道目前無個人訂閱，可從下方選單管理其他非管理成員的訂閱："
                if mod_member_options
                else "請從下方選單勾選要取消的訂閱項目（支援一次多選）："
            )
        )
        await interaction.followup.send(prompt, view=view, ephemeral=True)
        return

    options = await asyncio.to_thread(build_unsubscribe_options, 
        bot.store, interaction.channel_id, target_uid, category="all"
    )
    if not options:
        if is_mod_action:
            await interaction.response.send_message(
                f"<@{target_uid}> 在本頻道目前沒有任何訂閱項目。", ephemeral=True
            )
        else:
            await interaction.response.send_message("你在本頻道目前沒有任何訂閱項目。", ephemeral=True)
        return

    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="all",
        target_user_id=target_uid,
        target_label=target_label,
    )
    prompt = (
        f"🛡️ 管理人員模式：請勾選要替 <@{target_uid}>（{target_label}）取消的訂閱項目（支援一次多選）："
        if is_mod_action
        else "請從下方選單勾選要取消的訂閱項目（支援一次多選）："
    )
    await interaction.response.send_message(
        prompt,
        view=view,
        ephemeral=True,
    )


async def cmd_help(
    interaction: discord.Interaction,
    topic: app_commands.Choice[str] | None = None,
) -> None:
    bot = _get_bot()
    cat = topic.value if topic is not None else "overview"
    embed = build_help_embed(cat)
    view = HelpCategoryView(interaction.user.id, current_category=cat)
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def cmd_subscriptions(
    interaction: discord.Interaction,
    scope: app_commands.Choice[str] | None = None,
) -> None:
    bot = _get_bot()
    chosen_scope = scope.value if scope is not None else ("mine" if interaction.guild_id is None else "channel")
    if chosen_scope == "mine" or interaction.guild_id is None:
        embed = await asyncio.to_thread(
            build_user_cross_channel_embed,
            bot.store,
            interaction.user.id,
        )
        opts = await asyncio.to_thread(
            build_cross_channel_unsubscribe_options,
            bot.store,
            interaction.user.id,
        )
        if opts:
            view = CrossChannelUnsubscribeView(interaction.user.id, opts)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    embed = await asyncio.to_thread(build_subscriptions_embed, bot.store, interaction.channel_id)
    options = await asyncio.to_thread(
        build_unsubscribe_options,
        bot.store,
        interaction.channel_id,
        interaction.user.id,
        category="all",
    )
    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="all",
        refresh_channel_embed=True,
        show_cross_channel_button=True,
    )
    await interaction.response.send_message(embed=embed, view=view)


async def ctx_parse_acgn_links(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    bot = _get_bot()
    links = _extract_links_from_message(message)
    if not links:
        await interaction.response.send_message(
            "這則訊息中找不到可解析的 `acgn-stock.com` 或 `museum.acgn-stock.com` 連結（支援主站公司／玩家／新創，以及博物館歷史公司／玩家／賽季頁面）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    embeds, view, notes = await build_acgn_link_previews(
        links,
        requester_id=interaction.user.id,
        max_items=3,
    )
    note_text = "\n".join(f"ℹ️ {n}" for n in notes) if notes else None
    if not embeds:
        await interaction.followup.send(note_text or "無法解析訊息中的 ACGN 連結。", ephemeral=True)
        return

    kwargs: dict = {"embeds": embeds}
    if note_text:
        kwargs["content"] = note_text
    if view is not None:
        kwargs["view"] = view
    await interaction.followup.send(**kwargs)


async def ctx_lookup_player_profile(
    interaction: discord.Interaction,
    user: discord.User,
) -> None:
    bot = _get_bot()
    bound = await bot._run_db(bot.store.get_bound_account, user.id)
    if not bound:
        await interaction.response.send_message(
            f"ℹ️ {user.mention} 尚未綁定 ACGN 帳號，無法查詢玩家檔案。",
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    try:
        embed, err = await build_holdings_embed(
            bot.api,
            bot.store,
            bound.acgn_user_id,
            limit=10,
            viewer_discord_id=interaction.user.id,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] 右鍵查詢玩家檔案失敗 (discord_uid=%s)", err_id, user.id)
        await interaction.followup.send(
            f"查詢玩家資料時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。",
            ephemeral=True,
        )
        return
    if not embed:
        await interaction.followup.send(err or "無法取得該玩家資料。", ephemeral=True)
        return
    await interaction.followup.send(
        embed=embed,
        view=HoldingsActionView(bound.acgn_user_id, limit=10, ephemeral=True),
        ephemeral=True,
    )


async def ctx_manage_member_channel_subs(
    interaction: discord.Interaction,
    member: discord.Member,
) -> None:
    bot = _get_bot()
    if interaction.guild_id is None or interaction.channel_id is None:
        await interaction.response.send_message("⛔ 此功能僅限伺服器頻道內使用。", ephemeral=True)
        return
    is_owner = await bot.is_bot_owner(interaction.user.id)
    is_mod = _is_discord_moderator(interaction.user)
    if not is_owner and not is_mod:
        await interaction.response.send_message(
            "⛔ 僅限伺服器管理員／頻道管理員或 Bot 擁有者可管理其他成員的頻道訂閱。",
            ephemeral=True,
        )
        return
    if not is_owner and member.id != interaction.user.id and _is_discord_moderator(member):
        await interaction.response.send_message(
            "⛔ 無法跨權管理同為管理人員的成員訂閱。",
            ephemeral=True,
        )
        return

    options = await asyncio.to_thread(
        build_unsubscribe_options,
        bot.store,
        interaction.channel_id,
        member.id,
        category="all",
    )
    if not options:
        await interaction.response.send_message(
            f"ℹ️ {member.mention} 目前在本頻道沒有任何有效訂閱。",
            ephemeral=True,
        )
        return
    embed = discord.Embed(
        title=f"🛡️ 管理成員本頻道訂閱 — {member.display_name}",
        color=discord.Color.orange(),
        description=f"{member.mention} 目前在本頻道共有 **`{len(options)}`** 筆訂閱，請於下方選取要代為取消的項目。",
    )
    _set_timed_footer(embed, "ACGN Stock Bot 頻道訂閱管理")
    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="all",
        target_user_id=member.id,
        target_label=member.display_name,
    )
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


async def ctx_view_message_chart(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    bot = _get_bot()
    target = _extract_message_acgn_target(message)
    if not target or target[0] != "company":
        await interaction.response.send_message(
            "ℹ️ 這則訊息中找不到可辨識的 ACGN 上市公司連結或名稱。",
            ephemeral=True,
        )
        return
    _, cid = target
    await interaction.response.defer(ephemeral=True)
    try:
        data = await bot.api.resolve_company(cid)
        if not data:
            await interaction.followup.send("找不到對應的公司資料，可能已下市或屬於上一賽季。", ephemeral=True)
            return
        embed, file = await build_company_chart_message(
            bot.api,
            data,
            chart_type="line",
            timeframe="24h",
            store=bot.store,
        )
        view = CompanyChartView(
            company_id=str(data["_id"]),
            requester_id=interaction.user.id,
            chart_type="line",
            timeframe="24h",
        )
        await interaction.followup.send(embed=embed, file=file, view=view, ephemeral=True)
    except Exception as exc:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] 右鍵查看股價圖表失敗 (cid=%s): %s", err_id, cid, exc)
        await interaction.followup.send(f"產生圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=True)


async def ctx_quick_subscribe_message_target(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    bot = _get_bot()
    if interaction.guild_id is None or interaction.channel_id is None:
        await interaction.response.send_message("⛔ 快速訂閱僅支援於伺服器頻道內使用。", ephemeral=True)
        return
    target = _extract_message_acgn_target(message)
    if not target:
        await interaction.response.send_message(
            "ℹ️ 這則訊息中找不到可辨識的 ACGN 公司或新創連結／名稱。",
            ephemeral=True,
        )
        return
    kind, ident = target
    await interaction.response.defer(ephemeral=True)
    if kind == "foundation":
        fdoc = None
        try:
            try:
                items = await bot.api.get_all_foundations(keyword="", use_cache=True)
            except AttributeError:
                items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=True)
            for item in items:
                if str(item.get("_id") or "") == ident:
                    fdoc = item
                    break
        except Exception:
            fdoc = None
        cname = str((fdoc or {}).get("companyName") or ident)
        await open_foundation_invest_setup(
            interaction,
            fid=ident,
            cname=cname,
            foundation=fdoc,
            use_followup=True,
        )
        return

    comp = await bot.api.resolve_company(ident, use_cache=False)
    if not comp:
        await interaction.followup.send("找不到對應的公司資料，可能已下市或屬於上一賽季。", ephemeral=True)
        return
    cid = str(comp["_id"])
    cname = str(comp.get("companyName") or cid)
    embed = discord.Embed(
        title=f"⚡ 快速訂閱 — {cname}",
        color=discord.Color.blurple(),
        description=(
            f"請點選下方按鈕，即可在本頻道一鍵訂閱 **{cname}** 的即時推播通知：\n"
            f"• 最新成交價：`{fmt_num(comp.get('lastPrice'))}`｜參考價：`{fmt_num(comp.get('listPrice'))}`"
        ),
    )
    _set_timed_footer(embed, "ACGN Stock Bot 快速訂閱")
    view = QuickSubscribeCompanyView(
        owner_id=interaction.user.id,
        channel_id=interaction.channel_id,
        company_id=cid,
        company_name=cname,
        last_price=comp.get("lastPrice"),
        list_price=comp.get("listPrice"),
    )
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)
