from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, cast

import discord

from acgnbot.charts import (
    CHART_TIMEFRAME_PRESETS,
    build_company_chart_message,
    build_dividend_contribution_message,
    build_orderbook_depth_message,
    build_ownership_donut_message,
    build_portfolio_allocation_message,
    build_vip_lv5_competition_message,
)
from acgnbot.config import SPECIAL_ACCOUNT_LABELS, USER_ROLE_BADGES
from acgnbot.formatting import (
    _ejson_unix_sec,
    _format_discord_markdown,
    _format_safe_error,
    _moegirl_search_link,
    _set_timed_footer,
    fmt_num,
    escape_markdown_link_label,
    format_user_display,
    is_special_account_id,
    truncate_label,
)
from acgnbot.foundations import (
    _format_foundation_user_link,
    _resolve_foundation_user_names,
)
from acgnbot.logsetup import log
from acgnbot.museum import (
    MuseumPlayerView,
    build_museum_player_embed,
    search_museum_players_across_rounds,
)
from ddp_client import ACGNStockClient, BASE_URL, calculate_pe_ratios
from storage import SavedUser, SubscriptionStore

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


async def resolve_company_officers(
    api: ACGNStockClient,
    store: SubscriptionStore,
    company: dict,
) -> tuple[str, str]:
    """並行解析公司董事長與經理人顯示名稱（優先本地名冊 0ms，查無才補查 HTTP）。"""
    async def _fmt_officer(uid_raw: str | None) -> str:
        uid = str(uid_raw or "").strip()
        if not uid or uid == "!none":
            return "無"
        if uid in SPECIAL_ACCOUNT_LABELS:
            return SPECIAL_ACCOUNT_LABELS[uid]
        if uid.startswith("!"):
            return f"⚙️ [系統:{uid[1:]}]"
        raw_name: str | None = None
        try:
            raw_name = await asyncio.to_thread(store.get_saved_user_name, uid)
        except Exception:
            raw_name = None
        if not raw_name:
            try:
                uinfo = await asyncio.wait_for(api.get_user_info_http(uid), timeout=2.0)
                raw_name = (uinfo or {}).get("name")
                if raw_name:
                    await asyncio.to_thread(store.upsert_user, user_id=uid, name=raw_name)
            except Exception:
                raw_name = None
        disp = format_user_display(
            uid,
            raw_name,
            fsc_member_ids=bot.fsc_member_ids,
            user_roles_map=bot.user_roles_map,
            custom_display_names=getattr(bot, "bound_display_names", None),
        )
        return f"[{escape_markdown_link_label(disp)}]({BASE_URL}/accountInfo/{uid})"

    chairman_disp, manager_disp = await asyncio.gather(
        _fmt_officer(company.get("chairman")),
        _fmt_officer(company.get("manager")),
    )
    return chairman_disp, manager_disp


async def build_company_profile_embed(
    api: ACGNStockClient,
    store: SubscriptionStore,
    company: dict,
) -> discord.Embed:
    """建立 /stock 角色簡介分頁 Embed（大圖、完整角色介紹、標籤、創立時間與經營團隊）。"""
    name = company.get("companyName", "未知公司")
    cid = company.get("_id", "")
    grade = company.get("grade", "-")
    url = f"{BASE_URL}/company/detail/{cid}"

    desc = _format_discord_markdown(
        company.get("description") or "",
        max_len=3800,
        empty_text="（此公司尚未填寫角色簡介）",
    )

    # 並行解析董事長、經理與創立人
    async def _fmt_founder(uid_raw: str | None) -> str:
        uid = str(uid_raw or "").strip()
        if not uid or uid == "!none":
            return "無"
        if uid in SPECIAL_ACCOUNT_LABELS:
            return SPECIAL_ACCOUNT_LABELS[uid]
        if uid.startswith("!"):
            return f"⚙️ [系統:{uid[1:]}]"
        raw_name: str | None = None
        try:
            raw_name = await asyncio.to_thread(store.get_saved_user_name, uid)
        except Exception:
            raw_name = None
        if not raw_name:
            try:
                uinfo = await asyncio.wait_for(api.get_user_info_http(uid), timeout=2.0)
                raw_name = (uinfo or {}).get("name")
                if raw_name:
                    await asyncio.to_thread(store.upsert_user, user_id=uid, name=raw_name)
            except Exception:
                raw_name = None
        disp = format_user_display(
            uid,
            raw_name,
            fsc_member_ids=bot.fsc_member_ids,
            user_roles_map=bot.user_roles_map,
            custom_display_names=getattr(bot, "bound_display_names", None),
        )
        return f"[{escape_markdown_link_label(disp)}]({BASE_URL}/accountInfo/{uid})"

    (chair_disp, mgr_disp), founder_disp = await asyncio.gather(
        resolve_company_officers(api, store, company),
        _fmt_founder(company.get("founder")),
    )

    embed = discord.Embed(
        title=f"📖 {name}（評等 {grade}）— 角色簡介",
        url=url,
        description=desc,
        color=discord.Color.teal(),
    )

    pic_big = str(company.get("pictureBig") or "").strip()
    pic_small = str(company.get("pictureSmall") or "").strip()
    if pic_big:
        embed.set_image(url=pic_big)
    elif pic_small:
        embed.set_image(url=pic_small)

    chair_title = str(company.get("chairmanTitle") or "董事長").strip() or "董事長"
    embed.add_field(name=f"👑 {truncate_label(chair_title, 24)}", value=chair_disp or "無", inline=True)
    embed.add_field(name="📋 經理", value=mgr_disp or "無", inline=True)
    embed.add_field(name="🌱 創立人", value=founder_disp or "無", inline=True)

    created_sec = _ejson_unix_sec(company.get("createdAt"))
    if created_sec:
        embed.add_field(
            name="創立時間",
            value=f"<t:{created_sec}:d> <t:{created_sec}:T>（<t:{created_sec}:R>）",
            inline=False,
        )

    tags = company.get("tags") or []
    if tags:
        embed.add_field(
            name="🏷️ 標籤",
            value=truncate_label("、".join(str(t) for t in tags), 900),
            inline=False,
        )

    moegirl_txt = _moegirl_search_link(name)
    if moegirl_txt:
        embed.add_field(name="📚 外部百科", value=moegirl_txt, inline=False)

    _set_timed_footer(embed, f"Company ID: {cid}")
    return embed


def _resolve_company_thumbnail(company: dict) -> str | None:
    """解析公司縮圖網址（優先 pictureSmall，若 companyDetail 省略則查快取對照表，最後退回 pictureBig）。"""
    pic = str(company.get("pictureSmall") or "").strip()
    if pic:
        return pic
    cid = str(company.get("_id") or "").strip()
    if cid:
        cached_pic = bot.api._picture_small_map.get(cid)
        if cached_pic:
            return cached_pic
    return str(company.get("pictureBig") or "").strip() or None


async def build_company_election_embed(
    api: ACGNStockClient,
    store: SubscriptionStore,
    company: dict,
) -> discord.Embed:
    """建立 /stock 經理人競選狀況分頁 Embed（現任經理、投票率、各候選人支持股數與人數排行）。"""
    name = company.get("companyName", "未知公司")
    cid = company.get("_id", "")
    grade = company.get("grade", "-")
    url = f"{BASE_URL}/company/detail/{cid}"
    total_release = int(company.get("totalRelease") or 0)
    current_mgr = str(company.get("manager") or "").strip()
    mgr_bonus = company.get("managerBonusRatePercent")

    candidates = [str(u) for u in (company.get("candidateList") or []) if u]
    vote_list = company.get("voteList") or []
    support_list = company.get("supportStocksList") or []

    # 並行解析現任經理與所有候選人名稱
    uids: set[str] = set(candidates)
    if current_mgr and current_mgr != "!none":
        uids.add(current_mgr)
    name_map = await _resolve_foundation_user_names(uids)

    mgr_disp = _format_foundation_user_link(current_mgr, name_map) if current_mgr else "無"

    rows: list[dict] = []
    for i, uid in enumerate(candidates):
        voters = vote_list[i] if i < len(vote_list) and isinstance(vote_list[i], list) else []
        stocks = int(support_list[i]) if i < len(support_list) and support_list[i] is not None else 0
        rows.append(
            {
                "uid": uid,
                "voters": voters,
                "voter_count": len(voters),
                "stocks": stocks,
                "is_incumbent": (uid == current_mgr and current_mgr not in ("", "!none")),
            }
        )

    rows.sort(key=lambda r: (r["stocks"], r["voter_count"]), reverse=True)
    total_voted_stocks = sum(r["stocks"] for r in rows)
    turnout_pct = (total_voted_stocks / total_release * 100.0) if total_release > 0 else 0.0

    embed = discord.Embed(
        title=f"🗳️ {name}（評等 {grade}）— 經理人競選狀況",
        url=url,
        color=discord.Color.orange(),
    )
    thumb_url = _resolve_company_thumbnail(company)
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)

    embed.add_field(name="📋 現任經理", value=mgr_disp, inline=True)
    embed.add_field(name="👥 候選人數", value=f"`{len(rows)}` 位", inline=True)
    bonus_txt = f"`{mgr_bonus}%`" if mgr_bonus is not None else "`N/A`"
    embed.add_field(name="經理分紅比例", value=bonus_txt, inline=True)

    embed.add_field(
        name="📊 總支持股數／投票率",
        value=(
            f"`{fmt_num(total_voted_stocks)}` / `{fmt_num(total_release)}` 股"
            f"（投票率 `{turnout_pct:.2f}%`）"
        ),
        inline=False,
    )

    if not rows:
        embed.add_field(
            name="候選人名單",
            value="目前尚無候選人登記參選本季經理人。",
            inline=False,
        )
    else:
        medals = ["🥇", "🥈", "🥉"]
        lines: list[str] = []
        for idx, r in enumerate(rows[:15], start=1):
            prefix = medals[idx - 1] if idx <= 3 else f"`{idx}.`"
            u_link = _format_foundation_user_link(r["uid"], name_map)
            inc_tag = " `現任`" if r["is_incumbent"] else ""
            rel_pct = (r["stocks"] / total_release * 100.0) if total_release > 0 else 0.0
            vote_pct = (r["stocks"] / total_voted_stocks * 100.0) if total_voted_stocks > 0 else 0.0
            lines.append(
                f"{prefix} {u_link}{inc_tag}\n"
                f"　• 支持股數：**`{fmt_num(r['stocks'])}` 股**（總股數 `{rel_pct:.2f}%`｜得票率 `{vote_pct:.1f}%`）｜`{r['voter_count']}` 人支持"
            )
        if len(rows) > 15:
            lines.append(f"…其餘尚有 `{len(rows) - 15}` 位候選人")
        body = "\n".join(lines)
        if len(body) > 1020:
            body = body[:1015] + "\n…"
        embed.add_field(name="🏆 候選人得票排行", value=body, inline=False)

    _set_timed_footer(embed, f"Company ID: {cid}")
    return embed


def build_company_embed(
    company: dict,
    title_prefix: str = "",
    vip_level: int = 0,
    vip_extra_shares: float = 0.0,
    bound_position: dict | None = None,
    chairman_display: str | None = None,
    manager_display: str | None = None,
) -> discord.Embed:
    name = company.get("companyName", "未知公司")
    cid = company.get("_id", "")
    url = f"{BASE_URL}/company/detail/{cid}"

    list_price = company.get("listPrice")
    last_price = company.get("lastPrice")
    profit = company.get("profit", 0)
    total_release = company.get("totalRelease", 0)
    total_value = company.get("totalValue", 0)
    capital = company.get("capital", 0)
    grade = company.get("grade", "-")

    pe = calculate_pe_ratios(
        company,
        vip_level=vip_level,
        vip_extra_weighted_shares=vip_extra_shares,
    )

    embed = discord.Embed(
        title=f"{title_prefix}{name}（評等 {grade}）",
        url=url,
        color=discord.Color.blue(),
    )

    thumb_url = _resolve_company_thumbnail(company)
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)

    embed.add_field(name="參考價格", value=f"`${fmt_num(list_price)}`", inline=True)
    embed.add_field(name="最後價格", value=f"`${fmt_num(last_price)}`", inline=True)
    embed.add_field(name="參考總市值", value=f"`${fmt_num(total_value)}`", inline=True)

    embed.add_field(name="當季營收", value=f"`${fmt_num(profit)}`", inline=True)
    embed.add_field(name="總釋股數", value=f"`{fmt_num(total_release)}` 股", inline=True)
    embed.add_field(name="資本額", value=f"`${fmt_num(capital)}`", inline=True)

    if chairman_display is not None or manager_display is not None:
        chair_title = str(company.get("chairmanTitle") or "董事長").strip() or "董事長"
        embed.add_field(name=f"👑 {chair_title}", value=chairman_display or "無", inline=True)
        embed.add_field(name="📋 經理", value=manager_display or "無", inline=True)

    pe_text = (
        f"• 股東分紅占比：`{pe.director_bonus_rate_percent:.0f}%`｜"
        f"VIP 加權後估算總股數：`{fmt_num(pe.effective_total_release, 1)}` 股"
        f"（額外加權 `+{fmt_num(pe.vip_extra_weighted_shares, 1)}`）\n"
        f"• 帳面 EPS：`{fmt_num(pe.gross_eps, 2)}`｜未加權每股分紅：`{fmt_num(pe.net_dps, 2)}`\n"
        f"• **VIP Lv.{pe.vip_level}（×{pe.vip_factor:.2f}）預估每股分紅**：`{fmt_num(pe.vip_net_dps, 2)}`\n"
        f"• 帳面本益比：參考價 `{fmt_num(pe.pe_list_gross, 2)}` / 最後價 `{fmt_num(pe.pe_last_gross, 2)}`\n"
        f"• **VIP Lv.{pe.vip_level} 分紅本益比**：參考價 `{fmt_num(pe.pe_list_vip, 2)}` / 最後價 `{fmt_num(pe.pe_last_vip, 2)}`"
    )
    embed.add_field(name="本益比與 VIP 加權分紅估算", value=pe_text, inline=False)

    if bound_position is not None:
        user_name = bound_position["name"]
        my_stocks = int(bound_position["stocks"])
        actual_vip = int(bound_position["vip_level"])
        overridden = bool(bound_position.get("vip_overridden", False))

        est_dividend = (my_stocks * pe.vip_net_dps) if (my_stocks > 0 and pe.vip_net_dps is not None) else 0.0
        est_stock_value = (my_stocks * (list_price or 0)) if my_stocks > 0 else 0
        hold_ratio = (my_stocks / total_release * 100.0) if (total_release and my_stocks > 0) else 0.0

        vip_note = (
            f"實際 `Lv.{actual_vip}`（本次手動模擬 `Lv.{pe.vip_level}`）"
            if overridden
            else f"`Lv.{actual_vip}`（×{pe.vip_factor:.2f}）"
        )

        my_text = (
            f"• 持有股數：`{fmt_num(my_stocks)}` 股（持股比例 `{hold_ratio:.2f}%`｜參考市值 `${fmt_num(est_stock_value)}`）\n"
            f"• 本公司 VIP 等級：{vip_note}\n"
            f"• **本季預估分紅**：**`${fmt_num(est_dividend)}`**"
        )
        embed.add_field(
            name=f"我的持股與本季預估分紅（{user_name}）",
            value=my_text,
            inline=False,
        )

    _set_timed_footer(embed, f"Company ID: {cid}")
    return embed


def build_company_personal_holding_embed(
    company: dict,
    *,
    user_name: str,
    stocks: int,
    actual_vip_level: int,
    vip_extra_shares: float = 0.0,
    manual_vip_level: int | None = None,
) -> discord.Embed:
    """建立僅供點擊者本人可見（ephemeral）的單一公司個人持股、VIP 與預估分紅卡片。"""
    name = company.get("companyName", "未知公司")
    cid = company.get("_id", "")
    url = f"{BASE_URL}/company/detail/{cid}"
    list_price = company.get("listPrice")
    last_price = company.get("lastPrice")
    total_release = company.get("totalRelease", 0)
    grade = company.get("grade", "-")

    effective_vip = manual_vip_level if manual_vip_level is not None else actual_vip_level
    overridden = manual_vip_level is not None and manual_vip_level != actual_vip_level

    pe = calculate_pe_ratios(
        company,
        vip_level=effective_vip,
        vip_extra_weighted_shares=vip_extra_shares,
    )

    my_stocks = int(stocks)
    est_dividend = (my_stocks * pe.vip_net_dps) if (my_stocks > 0 and pe.vip_net_dps is not None) else 0.0
    est_stock_value = (my_stocks * (list_price or 0)) if my_stocks > 0 else 0
    hold_ratio = (my_stocks / total_release * 100.0) if (total_release and my_stocks > 0) else 0.0

    vip_note = (
        f"實際 `Lv.{actual_vip_level}`（本次手動模擬 `Lv.{pe.vip_level}`）"
        if overridden
        else f"`Lv.{actual_vip_level}`（×{pe.vip_factor:.2f}）"
    )

    embed = discord.Embed(
        title=f"🔒 我的持股 — {name}（評等 {grade}）",
        url=url,
        description=f"已綁定帳號：**{user_name}**（僅您本人可見）",
        color=discord.Color.teal(),
    )
    thumb_url = _resolve_company_thumbnail(company)
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)

    embed.add_field(name="持有股數", value=f"`{fmt_num(my_stocks)}` 股", inline=True)
    embed.add_field(name="持股比例", value=f"`{hold_ratio:.2f}%`", inline=True)
    embed.add_field(name="參考市值", value=f"`${fmt_num(est_stock_value)}`", inline=True)

    embed.add_field(name="本公司 VIP 等級", value=vip_note, inline=True)
    embed.add_field(
        name="VIP 預估每股分紅",
        value=f"`${fmt_num(pe.vip_net_dps, 2)}`",
        inline=True,
    )
    embed.add_field(
        name="本季預估個人分紅",
        value=f"**`${fmt_num(est_dividend)}`**",
        inline=True,
    )
    embed.add_field(
        name="市場參考基準",
        value=f"參考價 `${fmt_num(list_price)}`｜最後價 `${fmt_num(last_price)}`｜VIP 分紅本益比 `{fmt_num(pe.pe_list_vip, 2)}` / `{fmt_num(pe.pe_last_vip, 2)}`",
        inline=False,
    )
    _set_timed_footer(embed, f"Company ID: {cid}｜私密個人試算")
    return embed


async def build_orders_embed(
    api: ACGNStockClient,
    store: SubscriptionStore,
    comp: dict,
) -> discord.Embed:
    """建立公司即時買賣單 Embed。"""
    cid = comp["_id"]
    buy_orders, sell_orders = await asyncio.gather(
        api.get_company_orders(cid, "buy", offset=0),
        api.get_company_orders(cid, "sell", offset=0),
    )

    user_ids = {
        o.get("userId")
        for o in (buy_orders[:10] + sell_orders[:10])
        if o.get("userId") and not is_special_account_id(o.get("userId"))
    }
    user_map: dict[str, str] = {}
    if user_ids:
        infos = await asyncio.gather(*(api.get_user_info_http(uid) for uid in user_ids))
        for uid, info in zip(user_ids, infos):
            uname = (info or {}).get("name")
            user_map[uid] = uname or ""
            if uname:
                await asyncio.to_thread(store.upsert_user, user_id=uid, name=uname)

    def format_orders(orders: list[dict]) -> str:
        if not orders:
            return "目前無掛單"
        lines = []
        for o in orders[:10]:
            remain = max(0, int(o.get("amount", 0)) - int(o.get("done", 0)))
            uid = o.get("userId", "")
            uname = format_user_display(
                uid,
                user_map.get(uid),
                fsc_member_ids=bot.fsc_member_ids,
                user_roles_map=bot.user_roles_map,
                custom_display_names=getattr(bot, "bound_display_names", None),
            )
            lines.append(f"`${fmt_num(o.get('unitPrice'))}` × `{fmt_num(remain)}` 股（{escape_markdown_link_label(uname)}）")
        return "\n".join(lines)

    embed = discord.Embed(
        title=f"{comp.get('companyName')} — 即時買賣單",
        url=f"{BASE_URL}/company/detail/{cid}",
        color=discord.Color.teal(),
    )
    thumb_url = _resolve_company_thumbnail(comp)
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)
    embed.description = (
        f"參考價格：`{fmt_num(comp.get('listPrice'))}`｜"
        f"最後價格：`{fmt_num(comp.get('lastPrice'))}`"
    )
    embed.add_field(name="買單 (高→低)", value=format_orders(buy_orders), inline=True)
    embed.add_field(name="賣單 (低→高)", value=format_orders(sell_orders), inline=True)
    _set_timed_footer(embed, f"Company ID: {cid}")
    return embed


async def build_directors_embed_and_options(
    api: ACGNStockClient,
    store: SubscriptionStore,
    comp: dict,
    page: int = 0,
) -> tuple[discord.Embed, list[discord.SelectOption], bool]:
    """建立公司股東持股排行 Embed（支援分頁，每頁 10 名）與該頁股東互動下拉選單選項。"""
    cid = comp["_id"]
    page = max(0, int(page))
    page_size = 10
    offset = page * page_size
    directors = await api.get_company_directors(cid, offset=offset)
    page_items = directors[:page_size]
    has_next = len(directors) >= page_size

    total_release = comp.get("totalRelease") or 0
    chair_uid = str(comp.get("chairman") or "")
    mgr_uid = str(comp.get("manager") or "")

    user_ids = [
        d.get("userId")
        for d in page_items
        if d.get("userId") and not is_special_account_id(d.get("userId"))
    ]
    infos = await asyncio.gather(*(api.get_user_info_http(uid) for uid in user_ids)) if user_ids else []
    user_map: dict[str, str] = {}
    for uid, info in zip(user_ids, infos):
        uname = (info or {}).get("name")
        user_map[uid] = uname or ""
        if uname:
            await asyncio.to_thread(store.upsert_user, user_id=uid, name=uname)

    start_rank = offset + 1
    end_rank = offset + len(page_items)
    lines = []
    select_options: list[discord.SelectOption] = []
    for idx, d in enumerate(page_items, start=start_rank):
        uid = str(d.get("userId") or "")
        stocks = int(d.get("stocks", 0))
        ratio = (stocks / total_release * 100) if total_release > 0 else 0.0
        uname = format_user_display(
            uid,
            user_map.get(uid),
            fsc_member_ids=bot.fsc_member_ids,
            user_roles_map=bot.user_roles_map,
            custom_display_names=getattr(bot, "bound_display_names", None),
        )
        officer_tags = []
        if uid and uid == chair_uid:
            officer_tags.append("👑董事長")
        if uid and uid == mgr_uid:
            officer_tags.append("📋經理")
        tag_txt = f"（{'／'.join(officer_tags)}）" if officer_tags else ""
        lines.append(f"{idx}. **{escape_markdown_link_label(uname)}**{tag_txt} — `{fmt_num(stocks)}` 股（`{ratio:.2f}%`）")
        if uid and not is_special_account_id(uid):
            select_options.append(
                discord.SelectOption(
                    label=truncate_label(f"{idx}. {uname}"),
                    description=truncate_label(f"持股 {fmt_num(stocks)} 股（{ratio:.2f}%）"),
                    value=uid,
                )
            )

    empty_msg = "本頁已無更多股東資料。" if page > 0 else "查無股東資料"
    embed = discord.Embed(
        title=f"{comp.get('companyName')} — 股東持股排行（第 {page + 1} 頁）",
        url=f"{BASE_URL}/company/detail/{cid}",
        description="\n".join(lines) if lines else empty_msg,
        color=discord.Color.purple(),
    )
    thumb_url = _resolve_company_thumbnail(comp)
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)
    range_txt = f"第 {start_rank}～{end_rank} 名" if page_items else "無資料"
    _set_timed_footer(embed, f"Company ID: {cid}｜{range_txt}｜可點下方翻頁或下拉選取股東")
    return embed, select_options, has_next


class CompanyDashboardView(discord.ui.View):
    """
    整合 /stock 的五頁公開互動分頁面板與獨立私密個人持股按鈕：
    - 總覽與本益比（公開市場資料與董事長／經理）
    - 即時買賣單
    - 股東持股排行（支援前後翻頁與本頁股東下拉選單，點擊即可查看該股東資產與持股）
    - 角色簡介（大圖、完整角色介紹、標籤、創立時間與經營團隊）
    - 經理人競選（現任經理、投票率與各候選人支持股數／人數排行）
    - 🔒 我的持股（點擊後以 ephemeral 私密彈出點擊者本人的個人持股、VIP 與預估分紅）
    """

    def __init__(
        self,
        company_id: str,
        requester_id: int,
        manual_vip_level: int | None = None,
        active_tab: str = "overview",
        director_options: list[discord.SelectOption] | None = None,
        directors_page: int = 0,
        directors_has_next: bool = False,
        fuzzy_candidates: list[dict] | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.company_id = company_id
        self.requester_id = requester_id
        self.manual_vip_level = manual_vip_level
        self.active_tab = active_tab
        self.directors_page = max(0, int(directors_page))
        self.directors_has_next = bool(directors_has_next)
        self.fuzzy_candidates: list[dict] = list(fuzzy_candidates or [])

        f_opts: list[discord.SelectOption] = []
        if len(self.fuzzy_candidates) > 1:
            seen_cids: set[str] = set()
            for c in self.fuzzy_candidates[:25]:
                cid = str(c.get("_id") or "").strip()
                if not cid or cid in seen_cids:
                    continue
                seen_cids.add(cid)
                cname = str(c.get("companyName") or cid)
                price = c.get("lastPrice")
                f_opts.append(
                    discord.SelectOption(
                        label=truncate_label(cname, 100),
                        value=cid[:100],
                        description=truncate_label(f"最後價 ${fmt_num(price)} | ID: {cid}", 100),
                        default=(cid == self.company_id),
                    )
                )

        has_dir_select = bool(active_tab == "directors" and director_options)
        has_dir_nav = bool(active_tab == "directors")
        has_fuzzy = len(f_opts) > 1
        extra_rows = int(has_dir_select) + int(has_dir_nav) + int(has_fuzzy)

        # 手機版優先以 3+2 分行避免單列 5 顆擠壓折行；僅在同時出現多組條件列時才自動收合以嚴守 Discord 5 列上限
        split_tabs = extra_rows <= 1
        split_actions = extra_rows <= 2

        tab_specs = [
            ("總覽與本益比", "overview", self._on_overview),
            ("即時買賣單", "orders", self._on_orders),
            ("股東持股排行", "directors", self._on_directors),
            ("角色簡介", "profile", self._on_profile),
            ("經理人競選", "election", self._on_election),
        ]
        for idx, (label, tab_key, cb) in enumerate(tab_specs):
            tab_row = (0 if idx < 3 else 1) if split_tabs else 0
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary if active_tab == tab_key else discord.ButtonStyle.secondary,
                row=tab_row,
            )
            btn.callback = cb
            self.add_item(btn)

        next_row = 2 if split_tabs else 1

        # 同類下拉選單集中排於分頁之後
        if has_dir_select:
            select = discord.ui.Select(
                placeholder="點此選取本頁股東直接查看其資產與持股…",
                min_values=1,
                max_values=1,
                options=director_options[:25],
                row=next_row,
            )
            select.callback = self._on_select_director
            self.add_item(select)
            next_row += 1

        if has_fuzzy:
            fuzzy_select = discord.ui.Select(
                placeholder="切換其他模糊搜尋符合的公司…",
                min_values=1,
                max_values=1,
                options=f_opts,
                row=next_row,
            )
            fuzzy_select.callback = self._on_select_fuzzy_company
            self.add_item(fuzzy_select)
            next_row += 1

        # 同類功能分排：行情圖表（走勢與K線／買賣盤深度）一排、持股與股權（我的持股／股權分佈／VIP 競爭線）一排
        action_specs = [
            ("📈 走勢與K線", discord.ButtonStyle.primary, self._on_chart),
            ("📊 買賣盤深度", discord.ButtonStyle.secondary, self._on_depth_chart),
            ("🔒 我的持股", discord.ButtonStyle.success, self._on_my_holding),
            ("🍩 股權分佈", discord.ButtonStyle.secondary, self._on_ownership_chart),
            ("👑 VIP 競爭線", discord.ButtonStyle.secondary, self._on_vip_lv5_chart),
        ]
        for idx, (label, style, cb) in enumerate(action_specs):
            act_row = (next_row if idx < 2 else next_row + 1) if split_actions else next_row
            btn = discord.ui.Button(label=label, style=style, row=act_row)
            btn.callback = cb
            self.add_item(btn)
        next_row += 2 if split_actions else 1

        # 分頁按鈕統一置於最底
        if has_dir_nav:
            prev_btn = discord.ui.Button(
                label="◀️ 上一頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.directors_page <= 0),
                row=next_row,
            )
            prev_btn.callback = self._on_directors_prev
            self.add_item(prev_btn)

            page_btn = discord.ui.Button(
                label=f"第 {self.directors_page + 1} 頁",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=next_row,
            )
            self.add_item(page_btn)

            next_btn = discord.ui.Button(
                label="下一頁 ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(not self.directors_has_next),
                row=next_row,
            )
            next_btn.callback = self._on_directors_next
            self.add_item(next_btn)

    async def _on_chart(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            embed, file = await build_company_chart_message(
                bot.api,
                comp,
                chart_type="line",
                timeframe="24h",
                store=getattr(bot, "store", None),
            )
            chart_view = CompanyChartView(
                company_id=self.company_id,
                requester_id=interaction.user.id,
                chart_type="line",
                timeframe="24h",
            )
            await interaction.followup.send(embed=embed, file=file, view=chart_view)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("產生公司走勢圖失敗 (%s, cid=%s): %s", err_id, self.company_id, exc)
            await interaction.followup.send(
                f"產生走勢圖失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                ephemeral=True,
            )

    async def _on_depth_chart(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            embed, file = await build_orderbook_depth_message(bot.api, comp)
            await interaction.followup.send(embed=embed, file=file)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("產生買賣盤深度圖失敗 (%s, cid=%s): %s", err_id, self.company_id, exc)
            await interaction.followup.send(
                f"產生買賣盤深度圖失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                ephemeral=True,
            )

    async def _on_ownership_chart(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            embed, file = await build_ownership_donut_message(bot.api, comp)
            await interaction.followup.send(embed=embed, file=file)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("產生股權分佈圖失敗 (%s, cid=%s): %s", err_id, self.company_id, exc)
            await interaction.followup.send(
                f"產生股權分佈圖失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                ephemeral=True,
            )

    async def _on_vip_lv5_chart(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            embed, file = await build_vip_lv5_competition_message(bot.api, comp)
            await interaction.followup.send(embed=embed, file=file)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("產生 VIP 競爭線圖表失敗 (%s, cid=%s): %s", err_id, self.company_id, exc)
            await interaction.followup.send(
                f"產生 VIP 競爭線圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                ephemeral=True,
            )

    async def _on_my_holding(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
            if not bound:
                await interaction.followup.send(
                    "您尚未綁定 ACGN 遊戲帳號，請先使用 `/bind` 綁定後再查看本公司個人持股與預估分紅。",
                    ephemeral=True,
                )
                return
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            vip_extra, pos = await asyncio.gather(
                bot.api.get_company_vip_extra_shares(self.company_id),
                bot.api.get_user_company_position(bound.acgn_user_id, self.company_id),
            )
            embed = build_company_personal_holding_embed(
                comp,
                user_name=bound.acgn_user_name,
                stocks=pos["stocks"],
                actual_vip_level=pos["vip_level"],
                vip_extra_shares=vip_extra,
                manual_vip_level=self.manual_vip_level,
            )
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception as exc:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("查詢個人持股卡片失敗 (%s, cid=%s): %s", err_id, self.company_id, exc)
            await interaction.followup.send(
                f"查詢個人持股失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                ephemeral=True,
            )

    async def _on_select_fuzzy_company(self, interaction: discord.Interaction) -> None:
        picked_cid = interaction.data["values"][0]  # type: ignore[index]
        self.company_id = picked_cid
        await self._on_overview(interaction)

    async def _on_overview(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return

            vip_extra, (chair_disp, mgr_disp) = await asyncio.gather(
                bot.api.get_company_vip_extra_shares(self.company_id),
                resolve_company_officers(bot.api, bot.store, comp),
            )
            effective_vip = self.manual_vip_level if self.manual_vip_level is not None else 0

            embed = build_company_embed(
                comp,
                vip_level=effective_vip,
                vip_extra_shares=vip_extra,
                bound_position=None,
                chairman_display=chair_disp,
                manager_display=mgr_disp,
            )
            view = CompanyDashboardView(
                self.company_id,
                self.requester_id,
                manual_vip_level=self.manual_vip_level,
                active_tab="overview",
                fuzzy_candidates=self.fuzzy_candidates,
            )
            await interaction.edit_original_response(embed=embed, view=view)
        except Exception as exc:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("切換至公司總覽失敗 (%s, cid=%s): %s", err_id, self.company_id, exc)
            await interaction.followup.send(
                f"切換至總覽失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                ephemeral=True,
            )

    async def _on_orders(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            embed = await build_orders_embed(bot.api, bot.store, comp)
            view = CompanyDashboardView(
                self.company_id,
                self.requester_id,
                manual_vip_level=self.manual_vip_level,
                active_tab="orders",
                fuzzy_candidates=self.fuzzy_candidates,
            )
            await interaction.edit_original_response(embed=embed, view=view)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢買賣單", exc), ephemeral=True)

    async def _on_profile(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            embed = await build_company_profile_embed(bot.api, bot.store, comp)
            view = CompanyDashboardView(
                self.company_id,
                self.requester_id,
                manual_vip_level=self.manual_vip_level,
                active_tab="profile",
                fuzzy_candidates=self.fuzzy_candidates,
            )
            await interaction.edit_original_response(embed=embed, view=view)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢角色簡介", exc), ephemeral=True)

    async def _on_election(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            embed = await build_company_election_embed(bot.api, bot.store, comp)
            view = CompanyDashboardView(
                self.company_id,
                self.requester_id,
                manual_vip_level=self.manual_vip_level,
                active_tab="election",
                fuzzy_candidates=self.fuzzy_candidates,
            )
            await interaction.edit_original_response(embed=embed, view=view)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢經理人競選狀況", exc), ephemeral=True)

    async def _render_directors_page(self, interaction: discord.Interaction, target_page: int) -> None:
        await interaction.response.defer()
        try:
            comp = await bot.api.get_company_detail(self.company_id)
            if not comp:
                await interaction.followup.send("查無該公司資料。", ephemeral=True)
                return
            target_page = max(0, int(target_page))
            embed, options, has_next = await build_directors_embed_and_options(
                bot.api, bot.store, comp, page=target_page
            )
            view = CompanyDashboardView(
                self.company_id,
                self.requester_id,
                manual_vip_level=self.manual_vip_level,
                active_tab="directors",
                director_options=options,
                directors_page=target_page,
                directors_has_next=has_next,
                fuzzy_candidates=self.fuzzy_candidates,
            )
            await interaction.edit_original_response(embed=embed, view=view)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢股東名單", exc), ephemeral=True)

    async def _on_directors(self, interaction: discord.Interaction) -> None:
        await self._render_directors_page(interaction, target_page=0)

    async def _on_directors_prev(self, interaction: discord.Interaction) -> None:
        await self._render_directors_page(interaction, target_page=max(0, self.directors_page - 1))

    async def _on_directors_next(self, interaction: discord.Interaction) -> None:
        await self._render_directors_page(interaction, target_page=self.directors_page + 1)

    async def _on_select_director(self, interaction: discord.Interaction) -> None:
        selected_uid = interaction.data["values"][0]  # type: ignore[index]
        await interaction.response.defer()
        try:
            embed, err = await build_holdings_embed(bot.api, bot.store, selected_uid, limit=10)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢玩家資料", exc), ephemeral=True)
            return

        if not embed:
            await interaction.followup.send(err, ephemeral=True)
            return
        await interaction.followup.send(embed=embed, view=HoldingsActionView(selected_uid))



async def build_portfolio_dividends_embed(
    api: ACGNStockClient,
    store: SubscriptionStore,
    user_id: str,
    max_companies: int = 15,
    include_vip_dilution: bool = True,
) -> tuple[discord.Embed | None, str]:
    user_http, summary = await asyncio.gather(
        api.get_user_info_http(user_id),
        api.estimate_portfolio_dividends(
            user_id,
            max_companies=max_companies,
            include_vip_dilution=include_vip_dilution,
        ),
    )

    player_name = (user_http or {}).get("name") or user_id
    if (user_http or {}).get("name"):
        await asyncio.to_thread(store.upsert_user, user_id=user_id, name=player_name)

    if summary["totalHeldCount"] == 0:
        return None, f"玩家 **{player_name}** 目前查無持股資料。"

    total_div = summary["totalDividend"]
    total_val = summary["totalStockValue"]
    yield_pct = (total_div / total_val * 100.0) if total_val > 0 else 0.0

    embed = discord.Embed(
        title=f"{player_name} — 本季持股預估總分紅",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        color=discord.Color.gold(),
    )
    embed.add_field(name="本季預估總分紅", value=f"**`${fmt_num(total_div)}`**", inline=True)
    embed.add_field(name="持股參考總市值", value=f"`${fmt_num(total_val)}`", inline=True)
    embed.add_field(name="預估季殖利率", value=f"`{yield_pct:.2f}%`", inline=True)

    lines = []
    for idx, it in enumerate(summary["items"][:15], start=1):
        cname = it["companyName"]
        cid = it["companyId"]
        vip_tag = f"VIP Lv.{it['vipLevel']}" if it["vipLevel"] > 0 else "Lv.0"
        lines.append(
            f"{idx}. [{cname}]({BASE_URL}/company/detail/{cid})｜"
            f"`{fmt_num(it['stocks'])}` 股｜`{vip_tag}`｜"
            f"預估 **`${fmt_num(it['estDividend'])}`**"
        )

    detail_text = "\n".join(lines) if lines else "查無可計算的公司明細"
    if len(detail_text) > 1020:
        detail_text = detail_text[:1015] + "\n…"

    embed.add_field(
        name=f"各公司預估分紅明細（依分紅高→低，共統計 {summary['calculatedCount']} / {summary['totalHeldCount']} 家）",
        value=detail_text,
        inline=False,
    )

    notes = []
    if summary["includeVipDilution"]:
        notes.append("已含個人 VIP 加權與各公司 VIP 稀釋估算")
    else:
        notes.append("快速模式：含個人 VIP 加權，未計公司全體 VIP 稀釋")
    if summary["totalHeldCount"] > max_companies:
        notes.append(f"僅統計前 {max_companies} 大持股公司")
    if summary["failedCount"] > 0:
        notes.append(f"{summary['failedCount']} 家因連線或限速略過")

    _set_timed_footer(embed, "｜".join(notes))
    return embed, ""


class HoldingsActionView(discord.ui.View):
    def __init__(
        self,
        user_id: str,
        limit: int = 10,
        fuzzy_candidates: list[SavedUser] | None = None,
        *,
        ephemeral: bool = False,
    ) -> None:
        super().__init__(timeout=180)
        self.user_id = user_id
        self.limit = limit
        self.fuzzy_candidates: list[SavedUser] = list(fuzzy_candidates or [])
        self.ephemeral = bool(ephemeral)

        if len(self.fuzzy_candidates) > 1:
            seen_uids: set[str] = set()
            opts: list[discord.SelectOption] = []
            for u in self.fuzzy_candidates[:25]:
                uid = (u.user_id or "").strip()
                if not uid or uid in seen_uids:
                    continue
                seen_uids.add(uid)
                pin = "★ " if u.pinned else ""
                rank_part = f"#{u.rank_pos} " if u.rank_pos is not None else ""
                alias_part = f" [{u.alias}]" if u.alias else ""
                opts.append(
                    discord.SelectOption(
                        label=truncate_label(f"{pin}{rank_part}{u.name}{alias_part}", 100),
                        value=uid[:100],
                        description=truncate_label(f"User ID: {uid}", 100),
                        default=(uid == self.user_id),
                    )
                )
            if len(opts) > 1:
                sel = discord.ui.Select(
                    placeholder="切換其他模糊搜尋符合的玩家…",
                    min_values=1,
                    max_values=1,
                    options=opts,
                    row=2,
                )
                sel.callback = self._on_select_fuzzy_player
                self.add_item(sel)

    @discord.ui.button(label="統計本季預估總分紅", style=discord.ButtonStyle.primary, row=0)
    async def btn_dividends(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=self.ephemeral)
        try:
            embed, err = await build_portfolio_dividends_embed(
                bot.api,
                bot.store,
                self.user_id,
                max_companies=15,
                include_vip_dilution=True,
            )
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("統計總分紅", exc), ephemeral=True)
            return

        if not embed:
            await interaction.followup.send(err, ephemeral=True)
            return
        await interaction.followup.send(
            embed=embed,
            view=DividendsChartView(
                self.user_id,
                max_companies=15,
                include_vip_dilution=True,
                ephemeral=self.ephemeral,
            ),
            ephemeral=self.ephemeral,
        )

    @discord.ui.button(label="🍩 資產配置圖", style=discord.ButtonStyle.secondary, row=1)
    async def btn_allocation_chart(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=self.ephemeral)
        try:
            embed, file = await build_portfolio_allocation_message(bot.api, self.user_id)
            await interaction.followup.send(embed=embed, file=file, ephemeral=self.ephemeral)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("產生資產配置圖", exc), ephemeral=True)

    @discord.ui.button(label="📊 分紅排行圖", style=discord.ButtonStyle.secondary, row=1)
    async def btn_dividend_chart(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=self.ephemeral)
        try:
            embed, file = await build_dividend_contribution_message(bot.api, self.user_id)
            await interaction.followup.send(embed=embed, file=file, ephemeral=self.ephemeral)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("產生預估分紅排行圖", exc), ephemeral=True)

    @discord.ui.button(label="🏛️ 查詢歷史博物館", style=discord.ButtonStyle.secondary, row=0)
    async def btn_museum_player(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(thinking=True, ephemeral=self.ephemeral)
        try:
            if hasattr(bot, "get_verified_museum_rounds"):
                rounds = await bot.get_verified_museum_rounds()
            else:
                rounds = list(getattr(bot, "museum_rounds", None) or [])
            if not rounds:
                await interaction.followup.send("無法取得歷史博物館賽季清單。", ephemeral=True)
                return

            # 1) 先用 O(1) 精確 User ID 跨全部歷史賽季比對（毫秒級、絕不誤配無關玩家）
            matches = await search_museum_players_across_rounds(
                rounds, self.user_id, limit=None, exact_id_only=True
            )
            # 2) 若該 User ID 在歷屆博物館查無紀錄，改以本地名冊名稱做快速精確／子字串補查（不做高耗時 difflib 模糊亂配）
            fallback_name: str | None = None
            if not matches:
                try:
                    raw_fb = await bot._run_db(bot.store.get_saved_user_name, self.user_id)
                    if raw_fb:
                        fallback_name = raw_fb.strip()
                except Exception:
                    fallback_name = None
                if fallback_name:
                    matches = await search_museum_players_across_rounds(
                        rounds, fallback_name, limit=None, allow_fuzzy=False
                    )

            if not matches:
                await interaction.followup.send(
                    f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到該玩家（ID: `{self.user_id}`）的歷史紀錄。",
                    ephemeral=True,
                )
                return

            first_round, first_uid, _ = matches[0]
            companies, user_map, wealth_data, player_detail = await asyncio.gather(
                bot.api.get_museum_round_companies(first_round["round"], use_cache=True),
                bot.api.get_museum_round_users(first_round["round"], use_cache=True),
                bot.api.get_museum_round_wealth_rank(first_round["round"], use_cache=True),
                bot.api.get_museum_player_detail(first_round["round"], first_uid, use_cache=True),
            )
            player_stocks = player_detail.get("stocks") or []
            player_wealth = player_detail.get("wealth") or {}
            embed, total_pages = build_museum_player_embed(
                first_round,
                first_uid,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                active_tab="overview",
                page=0,
            )
            matched_rounds_cnt = len({rinfo["round"] for rinfo, _, _ in matches})
            view = MuseumPlayerView(
                first_round,
                matches,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                selected_uid=first_uid,
                selected_round=first_round["round"],
                active_tab="overview",
                page=0,
                total_pages=total_pages,
                ephemeral=self.ephemeral,
            )
            content = (
                f"跨賽季共找到 `{len(matches)}` 筆歷史紀錄（涵蓋 `{matched_rounds_cnt}` 個歷史賽季），已顯示最新／最接近結果："
                if len(matches) > 1
                else None
            )
            await interaction.followup.send(content=content, embed=embed, view=view, ephemeral=self.ephemeral)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢歷史博物館玩家", exc), ephemeral=True)

    async def _on_select_fuzzy_player(self, interaction: discord.Interaction) -> None:
        picked_uid = interaction.data["values"][0]  # type: ignore[index]
        await interaction.response.defer()
        try:
            embed, err = await build_holdings_embed(bot.api, bot.store, picked_uid, limit=self.limit)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢玩家資料", exc), ephemeral=True)
            return
        if not embed:
            await interaction.followup.send(err, ephemeral=True)
            return
        new_view = HoldingsActionView(
            picked_uid,
            limit=self.limit,
            fuzzy_candidates=self.fuzzy_candidates,
            ephemeral=self.ephemeral,
        )
        await interaction.edit_original_response(embed=embed, view=new_view)


def format_tax_summary(taxes: list[dict], not_pay_tax: bool = False) -> str:
    """格式化玩家稅務資訊（股票稅、現金稅、殭屍稅、罰金、已繳與繳稅期限）。"""
    status_prefix = "⚠️ **逾期未繳稅狀態**\n" if not_pay_tax else ""
    if not taxes:
        return f"{status_prefix}目前無待繳稅單"

    total_unpaid = 0
    lines = []
    for idx, t in enumerate(taxes[:5], start=1):
        stock_tax = int(t.get("stockTax") or 0)
        money_tax = int(t.get("moneyTax") or 0)
        zombie_tax = int(t.get("zombieTax") or 0)
        fine = int(t.get("fine") or 0)
        paid = int(t.get("paid") or 0)
        total_due = stock_tax + money_tax + zombie_tax + fine
        unpaid = max(0, total_due - paid)
        total_unpaid += unpaid

        parts = []
        if stock_tax > 0:
            parts.append(f"股票稅 `${fmt_num(stock_tax)}`")
        if money_tax > 0:
            parts.append(f"現金稅 `${fmt_num(money_tax)}`")
        if zombie_tax > 0:
            parts.append(f"殭屍稅 `${fmt_num(zombie_tax)}`")
        if fine > 0:
            parts.append(f"罰金 `${fmt_num(fine)}`")
        breakdown = "＋".join(parts) if parts else "稅額 `$0`"

        exp_sec = _ejson_unix_sec(t.get("expireDate"))
        exp_txt = f"｜期限 <t:{exp_sec}:d> <t:{exp_sec}:T>（<t:{exp_sec}:R>）" if exp_sec else ""
        lines.append(
            f"{idx}. 尚欠 **`${fmt_num(unpaid)}`**（已繳 `${fmt_num(paid)}`／總計 `${fmt_num(total_due)}`）\n"
            f"   明細：{breakdown}{exp_txt}"
        )

    header = f"{status_prefix}待繳稅單共 `{len(taxes)}` 筆｜合計尚欠：**`${fmt_num(total_unpaid)}`**\n"
    text = header + "\n".join(lines)
    return text if len(text) <= 1020 else text[:1015] + "\n…"


async def build_holdings_embed(
    api: ACGNStockClient,
    store: SubscriptionStore,
    user_id: str,
    limit: int = 10,
    *,
    viewer_discord_id: int | None = None,
) -> tuple[discord.Embed | None, str]:
    account_doc, user_http, stocks, taxes, chairman_titles, manager_titles = await asyncio.gather(
        api.get_account_info(user_id),
        api.get_user_info_http(user_id),
        api.get_account_own_stocks(user_id, offset=0, limit=limit, include_seal=False),
        api.get_account_taxes(user_id, offset=0),
        api.get_account_chairman_titles(user_id, offset=0),
        api.get_account_manager_titles(user_id, offset=0),
    )

    profile = (account_doc or {}).get("profile") or {}
    player_name = profile.get("name") or (user_http or {}).get("name") or ""

    if not account_doc and not stocks:
        return None, f"查無玩家 `{user_id}` 的資料，請先執行 `/sync_rank_users` 或確認 User ID。"

    roles = profile.get("roles") or []
    personal_aliases: dict[str, str] | None = None
    if viewer_discord_id and hasattr(store, "get_user_roster_aliases"):
        personal_aliases = await asyncio.to_thread(store.get_user_roster_aliases, int(viewer_discord_id))
    display_name = format_user_display(
        user_id,
        player_name,
        roles=roles,
        fsc_member_ids=bot.fsc_member_ids,
        custom_display_names=getattr(bot, "bound_display_names", None),
        personal_aliases=personal_aliases,
    )
    if player_name and not is_special_account_id(user_id):
        await asyncio.to_thread(store.upsert_user, user_id=user_id, name=player_name, roles=roles)
        if roles:
            bot.user_roles_map[user_id] = list(roles)

    last_wealth = profile.get("lastSeasonTotalWealth")
    money = profile.get("money")
    vouchers = profile.get("vouchers")
    not_pay_tax = bool(profile.get("notPayTax", False))
    is_in_vacation = bool(profile.get("isInVacation", False))
    is_ending_vacation = bool(profile.get("isEndingVacation", False))
    vac_start_ts = _ejson_unix_sec(profile.get("lastVacationStartDate"))

    role_set = set(roles)
    if user_id in bot.fsc_member_ids:
        role_set.add("fscMember")
    role_badges = [
        USER_ROLE_BADGES[rk]
        for rk in ("superAdmin", "generalManager", "fscMember", "developer", "planner")
        if rk in role_set
    ]
    desc_lines: list[str] = []
    if role_badges:
        desc_lines.append(f"身分標示：{' ｜ '.join(role_badges)}")
    elif user_id in SPECIAL_ACCOUNT_LABELS:
        desc_lines.append(f"特殊帳號：{SPECIAL_ACCOUNT_LABELS[user_id]}")
    if is_in_vacation:
        vac_line = "🏖️ **目前正在渡假中**"
        if is_ending_vacation:
            vac_line += "（將於本商業季度結束渡假）"
        if vac_start_ts:
            vac_line += f"｜開始於 <t:{vac_start_ts}:f>"
        desc_lines.append(vac_line)
    embed_desc = "\n".join(desc_lines) if desc_lines else None
    embed_color = (
        discord.Color.red()
        if not_pay_tax
        else (discord.Color.blue() if is_in_vacation else discord.Color.orange())
    )

    embed = discord.Embed(
        title=f"{display_name} — 玩家資產、稅務與持股",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        description=embed_desc,
        color=embed_color,
    )
    embed.add_field(name="上季度財富統計", value=f"`${fmt_num(last_wealth)}`", inline=True)
    embed.add_field(name="帳號當前餘額", value=f"`${fmt_num(money)}`", inline=True)
    embed.add_field(name="帳號剩餘消費券", value=f"`${fmt_num(vouchers)}`", inline=True)

    embed.add_field(
        name="稅務資訊",
        value=format_tax_summary(taxes, not_pay_tax=not_pay_tax),
        inline=False,
    )

    # 彙整所有需要解析名稱的公司 ID（持股＋擔任董事長＋擔任經理）
    all_cids: list[str] = []
    for cid in (
        [str(s.get("companyId") or "") for s in stocks]
        + [str(c.get("_id") or "") for c in chairman_titles]
        + [str(c.get("_id") or "") for c in manager_titles]
    ):
        if cid and cid not in all_cids:
            all_cids.append(cid)

    cname_map: dict[str, str] = {
        str(c.get("_id") or ""): str(c.get("companyName") or "")
        for c in bot.company_catalog
        if c.get("_id") and c.get("companyName")
    }
    missing_cids = [cid for cid in all_cids if cid not in cname_map]
    if missing_cids:
        c_infos = await asyncio.gather(*(api.get_company_info_http(cid) for cid in missing_cids))
        for cid, info in zip(missing_cids, c_infos):
            cname_map[cid] = (info or {}).get("companyName") or cid

    chair_cids = {str(c.get("_id") or "") for c in chairman_titles if c.get("_id")}
    mgr_cids = {str(c.get("_id") or "") for c in manager_titles if c.get("_id")}

    if stocks:
        lines = []
        for idx, s in enumerate(stocks, start=1):
            cid = str(s.get("companyId") or "")
            cname = cname_map.get(cid, cid)
            qty = int(s.get("stocks", 0))
            title_tags = []
            if cid in chair_cids:
                title_tags.append("👑董事長")
            if cid in mgr_cids:
                title_tags.append("📋經理")
            tag_str = f"（{'／'.join(title_tags)}）" if title_tags else ""
            lines.append(f"{idx}. [{cname}]({BASE_URL}/company/detail/{cid}) — `{fmt_num(qty)}` 股{tag_str}")
        holdings_text = "\n".join(lines)
    else:
        holdings_text = "目前無持股"

    embed.add_field(name=f"持股清單（前 {len(stocks)} 筆）", value=holdings_text, inline=False)
    _set_timed_footer(embed, f"User ID: {user_id}")
    return embed, ""


class CompanyChartView(discord.ui.View):
    """互動切換公司股價走勢圖／K 線圖與時間區間的按鈕面板。"""

    def __init__(
        self,
        *,
        company_id: str,
        requester_id: int,
        chart_type: str = "line",
        timeframe: str = "24h",
    ) -> None:
        super().__init__(timeout=300)
        self.company_id = str(company_id)
        self.requester_id = int(requester_id)
        self.chart_type = chart_type if chart_type in ("line", "candlestick") else "line"
        self.timeframe = timeframe if timeframe in CHART_TIMEFRAME_PRESETS else "24h"

        btn_line = discord.ui.Button(
            label="📈 走勢圖",
            style=discord.ButtonStyle.primary if self.chart_type == "line" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_line.callback = self._make_switch_cb(chart_type="line", timeframe=self.timeframe)
        self.add_item(btn_line)

        btn_candle = discord.ui.Button(
            label="🕯️ K 線圖",
            style=discord.ButtonStyle.primary if self.chart_type == "candlestick" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_candle.callback = self._make_switch_cb(chart_type="candlestick", timeframe=self.timeframe)
        self.add_item(btn_candle)

        btn_refresh = discord.ui.Button(
            label="🔄 重新整理",
            style=discord.ButtonStyle.success,
            row=0,
        )
        btn_refresh.callback = self._make_switch_cb(
            chart_type=self.chart_type,
            timeframe=self.timeframe,
            force_refresh=True,
        )
        self.add_item(btn_refresh)

        for idx, (tf_key, preset) in enumerate(CHART_TIMEFRAME_PRESETS.items()):
            tf_btn = discord.ui.Button(
                label=str(preset["label"]),
                style=discord.ButtonStyle.primary if self.timeframe == tf_key else discord.ButtonStyle.secondary,
                row=1 if idx < 3 else 2,
            )
            tf_btn.callback = self._make_switch_cb(chart_type=self.chart_type, timeframe=tf_key)
            self.add_item(tf_btn)

    def _make_switch_cb(self, *, chart_type: str, timeframe: str, force_refresh: bool = False):
        async def _callback(interaction: discord.Interaction) -> None:
            if interaction.user.id != self.requester_id:
                await interaction.response.send_message(
                    "僅限發起查詢的使用者可切換此圖表，請使用 `/chart` 自行查詢。",
                    ephemeral=True,
                )
                return
            await interaction.response.defer()
            try:
                use_cache = not force_refresh
                comp = await bot.api.get_company_detail(self.company_id, use_cache=use_cache)
                if not comp:
                    await interaction.followup.send("查無該公司資料。", ephemeral=True)
                    return
                embed, file = await build_company_chart_message(
                    bot.api,
                    comp,
                    chart_type=chart_type,
                    timeframe=timeframe,
                    use_cache=use_cache,
                    store=getattr(bot, "store", None),
                )
                new_view = CompanyChartView(
                    company_id=self.company_id,
                    requester_id=self.requester_id,
                    chart_type=chart_type,
                    timeframe=timeframe,
                )
                await interaction.edit_original_response(
                    embed=embed,
                    attachments=[file],
                    view=new_view,
                )
            except ValueError as val_exc:
                await interaction.followup.send(str(val_exc), ephemeral=True)
            except Exception as exc:
                err_id = f"ERR-{secrets.token_hex(3).upper()}"
                log.exception("切換公司圖表失敗 (%s, cid=%s): %s", err_id, self.company_id, exc)
                await interaction.followup.send(
                    f"更新圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                    ephemeral=True,
                )

        return _callback


class DividendsChartView(discord.ui.View):
    """附於 /dividends 回覆下方的圖表按鈕（預估分紅排行圖＋資產配置圖）。"""

    def __init__(
        self,
        user_id: str,
        *,
        max_companies: int = 15,
        include_vip_dilution: bool = True,
        ephemeral: bool = False,
    ) -> None:
        super().__init__(timeout=300)
        self.user_id = str(user_id)
        self.max_companies = int(max_companies)
        self.include_vip_dilution = bool(include_vip_dilution)
        self.ephemeral = bool(ephemeral)

    @discord.ui.button(label="📊 預估分紅排行圖", style=discord.ButtonStyle.primary, row=0)
    async def btn_div_rank_chart(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(ephemeral=self.ephemeral, thinking=True)
        try:
            embed, file = await build_dividend_contribution_message(
                bot.api,
                self.user_id,
                max_companies=self.max_companies,
                include_vip_dilution=self.include_vip_dilution,
            )
            await interaction.followup.send(embed=embed, file=file, ephemeral=self.ephemeral)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("產生預估分紅排行圖", exc), ephemeral=True)

    @discord.ui.button(label="🍩 資產與持股配置圖", style=discord.ButtonStyle.secondary, row=0)
    async def btn_alloc_chart(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(ephemeral=self.ephemeral, thinking=True)
        try:
            embed, file = await build_portfolio_allocation_message(
                bot.api,
                self.user_id,
                max_companies=max(15, self.max_companies),
            )
            await interaction.followup.send(embed=embed, file=file, ephemeral=self.ephemeral)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("產生資產配置圖", exc), ephemeral=True)
