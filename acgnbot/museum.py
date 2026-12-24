from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import math
import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

import discord
from discord import app_commands

from acgnbot.charts import build_museum_company_trend_message, build_museum_player_trend_message
from acgnbot.config import SPECIAL_ACCOUNT_LABELS
from acgnbot.formatting import (
    _ejson_unix_sec,
    _format_discord_markdown,
    _format_safe_error,
    _moegirl_search_link,
    _set_timed_footer,
    fmt_num,
    truncate_label,
)
from acgnbot.fuzzy import (
    _score_museum_company_match,
    _score_museum_player_match,
    search_museum_companies_fuzzy,
)
from acgnbot.logsetup import log
from ddp_client import MUSEUM_BASE_URL

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)
HoldingsActionView: Any = cast(Any, None)
build_holdings_embed: Any = cast(Any, None)


def install(
    *,
    bot: ACGNStockBot,
    HoldingsActionView: Any,
    build_holdings_embed: Any,
) -> None:
    globals().update(
        bot=bot,
        HoldingsActionView=HoldingsActionView,
        build_holdings_embed=build_holdings_embed,
    )


def _resolve_museum_round(rounds: list[dict], raw: str | None) -> dict | None:
    """彈性解析使用者輸入的歷史賽季（支援 round17、17、01、r17、第17期、(17)、年份／日期片段）。"""
    q = (raw or "").strip()
    if not q:
        return None
    q_low = q.lower()
    if q_low in ("all", "全部", "跨賽季", "*"):
        return None

    # 1. 精確比對 round key（如 round17）
    hit = next((r for r in rounds if str(r.get("round") or "").lower() == q_low), None)
    if hit:
        return hit

    # 2. 純數字或常見簡寫（如 17、01、r17、round 17、第17期、(17)）
    m_num = re.fullmatch(r"(?:round|r|第|\()?\s*0*(\d{1,3})\s*(?:期|季|\))?", q_low)
    if m_num:
        target_num = int(m_num.group(1))
        hit = next((r for r in rounds if int(r.get("num") or 0) == target_num), None)
        if hit:
            return hit

    # 3. 標題／年份子字串比對（由最新往舊回傳第一筆符合）
    return next((r for r in rounds if q_low in str(r.get("title") or "").lower()), None)


async def museum_round_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        try:
            if hasattr(bot, "get_verified_museum_rounds"):
                rounds = await bot.get_verified_museum_rounds(timeout=1.5)
            else:
                rounds = list(getattr(bot, "museum_rounds", None) or [])
        except Exception:
            return []
        if not rounds:
            return []

        q = current.strip().lower()
        choices: list[app_commands.Choice[str]] = []
        cmd_name = getattr(getattr(interaction, "command", None), "name", "")
        if cmd_name in ("museum_stock", "museum_player"):
            all_label = "🌐 全部歷史賽季（跨賽季模糊搜尋） [all]"
            if not q or q in all_label.lower() or q in "all 全部 跨賽季":
                choices.append(app_commands.Choice(name=all_label, value="all"))
        for r in rounds:
            label = f"{r['title']} [{r['round']}]"
            if not q or q in label.lower():
                choices.append(app_commands.Choice(name=truncate_label(label), value=r["round"]))
        return choices[:25]
    except Exception as exc:
        log.warning("museum_round_autocomplete 發生例外: %s", exc)
        return []


MUSEUM_TOP3_TABS = {
    "totalValue": ("🏆 總市值前 3", discord.Color.gold()),
    "lastPrice": ("📈 股價前 3", discord.Color.blue()),
    "profit": ("💰 營利前 3", discord.Color.green()),
    "capital": ("🏦 資本額前 3", discord.Color.purple()),
    "wealth": ("👑 玩家財富前 3", discord.Color.gold()),
}


def _extract_museum_picture_url(company: dict) -> str | None:
    """從博物館公司資料擷取有效角色縮圖網址（優先 pictureSmall，其次 pictureBig）。"""
    for key in ("pictureSmall", "pictureBig"):
        raw = str(company.get(key) or "").strip()
        if not raw:
            continue
        if raw.startswith("//"):
            return f"https:{raw}"
        if raw.startswith("/"):
            return f"{MUSEUM_BASE_URL}{raw}"
        if raw.startswith(("http://", "https://")):
            return raw
    return None


def _format_museum_user(uid: str | None, rkey: str, user_map: dict[str, str] | None) -> str:
    uid_str = str(uid or "").strip()
    if not uid_str or uid_str == "!none":
        return "無"
    if uid_str in SPECIAL_ACCOUNT_LABELS:
        return SPECIAL_ACCOUNT_LABELS[uid_str]
    if uid_str.startswith("!"):
        return f"⚙️ [系統:{uid_str[1:]}]"
    name = (user_map or {}).get(uid_str) or uid_str[:8]
    return f"[{name}]({MUSEUM_BASE_URL}/{rkey}/accountInfo/{uid_str})"


def build_museum_top3_embeds(
    round_info: dict,
    companies: list[dict],
    sort_key: str = "totalValue",
    title_prefix: str = "",
    user_map: dict[str, str] | None = None,
    wealth_data: dict | None = None,
) -> list[discord.Embed]:
    rkey = round_info["round"]
    rtitle = round_info["title"]
    tab_title, tab_color = MUSEUM_TOP3_TABS.get(sort_key, MUSEUM_TOP3_TABS["totalValue"])
    medals = ["🥇 第 1 名", "🥈 第 2 名", "🥉 第 3 名"]
    medal_colors = [
        discord.Color.from_rgb(241, 196, 15),   # 金
        discord.Color.from_rgb(189, 195, 199),  # 銀
        discord.Color.from_rgb(205, 127, 50),   # 銅
    ]

    if sort_key == "wealth":
        rows = (wealth_data or {}).get("rows") or []
        report_url = (wealth_data or {}).get("url") or f"{MUSEUM_BASE_URL}/{rkey}/seasonalReport/"
        header = discord.Embed(
            title=f"🏛️ {title_prefix}歷史博物館 {rtitle} — {tab_title}",
            url=report_url,
            description=(
                f"資料來源：museum.acgn-stock.com（`{rkey}`）｜"
                f"該賽季最終季報大富翁排行（共 `{len(rows)}` 位入榜玩家）"
            ),
            color=tab_color,
        )
        top3_players = rows[:3]
        if not top3_players:
            header.description = "本賽季查無最終季報玩家財富排行資料。"
            _set_timed_footer(header, "點擊下方按鈕即時切換五榜")
            return [header]

        embeds: list[discord.Embed] = [header]
        for idx, p in enumerate(top3_players):
            uid = str(p.get("userId") or "")
            uname = str(p.get("name") or (user_map or {}).get(uid) or uid[:8] or "未知玩家")
            url = f"{MUSEUM_BASE_URL}/{rkey}/accountInfo/{uid}" if uid else report_url
            total_w = p.get("totalWealth")
            stocks_v = p.get("stocksValue")
            money = p.get("money")
            card = discord.Embed(
                title=f"{medals[idx]}：{uname}",
                url=url,
                description=(
                    f"• 總財富：**`${fmt_num(total_w)}`**\n"
                    f"• 持股總值：`${fmt_num(stocks_v)}`｜現金餘額：`${fmt_num(money)}`"
                ),
                color=medal_colors[idx],
            )
            embeds.append(card)

        footer_card = discord.Embed(color=tab_color)
        _set_timed_footer(footer_card, "點擊玩家名稱可開啟博物館帳號頁｜點擊下方按鈕即時切換五榜")
        embeds.append(footer_card)
        return embeds

    # 排除查封公司（若有標記）並依指定欄位取前 3 名
    valid = [c for c in companies if not c.get("isSeal")]
    ranked = sorted(
        valid,
        key=lambda c: float(c.get(sort_key) or 0),
        reverse=True,
    )[:3]

    header = discord.Embed(
        title=f"🏛️ {title_prefix}歷史博物館 {rtitle} — {tab_title}",
        url=f"{MUSEUM_BASE_URL}/{rkey}/",
        description=f"資料來源：museum.acgn-stock.com（`{rkey}`）｜共 `{len(valid)}` 家未查封公司",
        color=tab_color,
    )

    if not ranked:
        header.description = "本賽季查無可顯示的公司資料。"
        _set_timed_footer(header)
        return [header]

    embeds = [header]
    for idx, c in enumerate(ranked):
        cid = c.get("_id", "")
        cname = c.get("companyName") or cid
        url = f"{MUSEUM_BASE_URL}/{rkey}/company/detail/{cid}"
        total_val = c.get("totalValue")
        price = c.get("lastPrice") if c.get("lastPrice") is not None else c.get("listPrice")
        profit = c.get("profit")
        capital = c.get("capital")
        release = c.get("totalRelease")
        chairman_txt = _format_museum_user(c.get("chairman"), rkey, user_map)
        manager_txt = _format_museum_user(c.get("manager"), rkey, user_map)

        card = discord.Embed(
            title=f"{medals[idx]}：{cname}",
            url=url,
            description=(
                f"• 總市值：**`${fmt_num(total_val)}`**｜資本額：`${fmt_num(capital)}`\n"
                f"• 股價：`${fmt_num(price)}`｜營利：`${fmt_num(profit)}`｜釋股：`{fmt_num(release)}`\n"
                f"• 董事長：{chairman_txt}｜經理：{manager_txt}"
            ),
            color=medal_colors[idx],
        )
        pic_url = _extract_museum_picture_url(c)
        if pic_url:
            card.set_thumbnail(url=pic_url)
        embeds.append(card)

    footer_card = discord.Embed(
        color=tab_color,
    )
    _set_timed_footer(footer_card, "點擊公司名稱可開啟博物館詳情頁｜點擊下方按鈕即時切換五榜")
    embeds.append(footer_card)

    return embeds


class MuseumTop3View(discord.ui.View):
    """歷史博物館前 3 名五榜即時切換面板（公司四榜＋玩家財富榜）。"""

    def __init__(
        self,
        round_info: dict,
        companies: list[dict],
        active_tab: str = "totalValue",
        user_map: dict[str, str] | None = None,
        wealth_data: dict | None = None,
        api: Any = None,
    ) -> None:
        super().__init__(timeout=300)
        self.round_info = round_info
        self.companies = companies
        self.active_tab = active_tab
        self.user_map = user_map or {}
        self.wealth_data = wealth_data
        self.api = api

        btn_specs = [
            ("totalValue", "總市值前 3"),
            ("lastPrice", "股價前 3"),
            ("profit", "營利前 3"),
            ("capital", "資本額前 3"),
            ("wealth", "玩家財富前 3"),
        ]
        for idx, (key, label) in enumerate(btn_specs):
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary if key == active_tab else discord.ButtonStyle.secondary,
                row=0 if idx < 3 else 1,
            )
            btn.callback = self._make_callback(key)
            self.add_item(btn)

    def _make_callback(self, target_tab: str):
        async def _callback(interaction: discord.Interaction) -> None:
            wealth_data = self.wealth_data
            deferred = False
            if target_tab == "wealth" and wealth_data is None:
                api_client = self.api or getattr(getattr(interaction, "client", None), "api", None)
                rkey = str((self.round_info or {}).get("round") or "").strip()
                if api_client is not None and rkey and hasattr(api_client, "get_museum_round_wealth_rank"):
                    if hasattr(interaction.response, "defer"):
                        await interaction.response.defer()
                        deferred = True
                    try:
                        wealth_data = await api_client.get_museum_round_wealth_rank(rkey, use_cache=True)
                        self.wealth_data = wealth_data
                    except Exception as exc:
                        log.warning("博物館前 3 名切換財富榜補抓失敗 (%s): %s", rkey, exc)

            embeds = build_museum_top3_embeds(
                self.round_info,
                self.companies,
                sort_key=target_tab,
                user_map=self.user_map,
                wealth_data=wealth_data,
            )
            view = MuseumTop3View(
                self.round_info,
                self.companies,
                active_tab=target_tab,
                user_map=self.user_map,
                wealth_data=wealth_data,
                api=self.api,
            )
            if deferred:
                await interaction.edit_original_response(embeds=embeds, view=view)
            else:
                await interaction.response.edit_message(embeds=embeds, view=view)

        return _callback


def build_museum_company_embed(
    round_info: dict,
    company: dict,
    user_map: dict[str, str] | None = None,
) -> discord.Embed:
    """建立歷史博物館單一公司的詳細資料 Embed。"""
    rkey = round_info["round"]
    rtitle = round_info["title"]
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    url = f"{MUSEUM_BASE_URL}/{rkey}/company/detail/{cid}"

    is_seal = bool(company.get("isSeal"))
    status_badge = "⚠️ 已查封" if is_seal else "🏛️ 歷史存檔"
    last_price = company.get("lastPrice")
    list_price = company.get("listPrice")
    total_val = company.get("totalValue")
    capital = company.get("capital")
    profit = company.get("profit")
    release = company.get("totalRelease")
    eps = company.get("eps")
    emp_cnt = company.get("employeeCount")
    emp_bonus = company.get("employeeBonusRatePercent")
    mgr_bonus = company.get("managerBonusRatePercent")
    cap_inc = company.get("capitalIncreaseRatePercent")

    chair_title = str(company.get("chairmanTitle") or "董事長").strip() or "董事長"
    chair_txt = _format_museum_user(company.get("chairman"), rkey, user_map)
    mgr_txt = _format_museum_user(company.get("manager"), rkey, user_map)
    founder_txt = _format_museum_user(company.get("founder"), rkey, user_map)

    embed = discord.Embed(
        title=f"🏛️ {rtitle}｜{cname}",
        url=url,
        description=f"狀態：**{status_badge}**｜賽季：`{rkey}`",
        color=discord.Color.red() if is_seal else discord.Color.teal(),
    )
    pic_url = _extract_museum_picture_url(company)
    if pic_url:
        embed.set_thumbnail(url=pic_url)

    embed.add_field(name="最後成交價", value=f"`${fmt_num(last_price)}`", inline=True)
    embed.add_field(name="參考價", value=f"`${fmt_num(list_price)}`", inline=True)
    embed.add_field(name="總市值", value=f"**`${fmt_num(total_val)}`**", inline=True)

    embed.add_field(name="資本額", value=f"`${fmt_num(capital)}`", inline=True)
    embed.add_field(name="本季營利", value=f"`${fmt_num(profit)}`", inline=True)
    embed.add_field(name="總釋股數", value=f"`{fmt_num(release)}` 股", inline=True)

    eps_txt = f"`${eps}`" if eps not in (None, "") else "`N/A`"
    emp_txt = f"`{fmt_num(emp_cnt)}` 人" if emp_cnt is not None else "`N/A`"
    ratio_parts = []
    if emp_bonus is not None:
        ratio_parts.append(f"員工 {emp_bonus}%")
    if mgr_bonus is not None:
        ratio_parts.append(f"經理 {mgr_bonus}%")
    if cap_inc is not None:
        ratio_parts.append(f"增資 {cap_inc}%")
    ratio_txt = "｜".join(ratio_parts) if ratio_parts else "N/A"

    embed.add_field(name="每股盈餘 (EPS)", value=eps_txt, inline=True)
    embed.add_field(name="員工數", value=emp_txt, inline=True)
    embed.add_field(name="分紅／增資比例", value=ratio_txt, inline=True)

    embed.add_field(name=f"👑 {truncate_label(chair_title, 24)}", value=chair_txt, inline=True)
    embed.add_field(name="📋 經理", value=mgr_txt, inline=True)
    embed.add_field(name="🌱 創立人", value=founder_txt, inline=True)

    created_raw = company.get("createdAt")
    created_sec: int | None = None
    if isinstance(created_raw, str) and created_raw.strip():
        try:
            dt = datetime.fromisoformat(created_raw.strip().replace("Z", "+00:00"))
            created_sec = int(dt.timestamp())
        except Exception:
            created_sec = None
    else:
        created_sec = _ejson_unix_sec(created_raw)
    if created_sec:
        embed.add_field(
            name="創立時間",
            value=f"<t:{created_sec}:d> <t:{created_sec}:T>",
            inline=False,
        )

    tags = company.get("tags") or []
    if tags:
        embed.add_field(
            name="標籤",
            value=truncate_label(", ".join(str(t) for t in tags), 300),
            inline=False,
        )

    moegirl_txt = _moegirl_search_link(cname)
    if moegirl_txt:
        embed.add_field(name="📚 外部百科", value=moegirl_txt, inline=False)

    _set_timed_footer(embed, f"歷史博物館 {rkey}｜Company ID: {cid}")
    return embed


def build_museum_company_profile_embed(
    round_info: dict,
    company: dict,
    profile: dict[str, str],
    user_map: dict[str, str] | None = None,
) -> discord.Embed:
    """建立 /museum_stock 的角色簡介分頁 Embed（完整介紹、大圖、經營團隊、標籤與萌娘百科連結）。"""
    rkey = round_info["round"]
    rtitle = round_info["title"]
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    url = f"{MUSEUM_BASE_URL}/{rkey}/company/detail/{cid}"

    desc = _format_discord_markdown(
        profile.get("description") or "",
        max_len=3800,
        empty_text="（博物館頁面未提供此公司的角色簡介）",
    )

    embed = discord.Embed(
        title=f"📖 {rtitle}｜{cname} — 角色簡介",
        url=url,
        description=desc,
        color=discord.Color.teal(),
    )

    pic_big = str(profile.get("pictureBig") or "").strip()
    if pic_big.startswith("//"):
        pic_big = f"https:{pic_big}"
    elif pic_big.startswith("/"):
        pic_big = f"{MUSEUM_BASE_URL}{pic_big}"
    pic_url = pic_big if pic_big.startswith(("http://", "https://")) else _extract_museum_picture_url(company)
    if pic_url:
        embed.set_image(url=pic_url)

    chair_title = str(company.get("chairmanTitle") or "董事長").strip() or "董事長"
    chair_txt = _format_museum_user(company.get("chairman"), rkey, user_map)
    mgr_txt = _format_museum_user(company.get("manager"), rkey, user_map)
    founder_txt = _format_museum_user(company.get("founder"), rkey, user_map)

    embed.add_field(name=f"👑 {truncate_label(chair_title, 24)}", value=chair_txt, inline=True)
    embed.add_field(name="📋 經理", value=mgr_txt, inline=True)
    embed.add_field(name="🌱 創立人", value=founder_txt, inline=True)

    tags = company.get("tags") or []
    if tags:
        embed.add_field(
            name="🏷️ 標籤",
            value=truncate_label("、".join(str(t) for t in tags), 900),
            inline=False,
        )

    moegirl_txt = _moegirl_search_link(cname)
    if moegirl_txt:
        embed.add_field(name="📚 外部百科", value=moegirl_txt, inline=False)

    _set_timed_footer(embed, f"歷史博物館 {rkey}｜Company ID: {cid}")
    return embed


async def search_museum_companies_across_rounds(
    rounds: list[dict],
    query: str,
    limit: int | None = None,
) -> list[dict]:
    """跨所有歷史賽季串流模糊搜尋公司（上限隨本地可快取賽季數自動擴展，不設固定 100 筆截斷）。"""
    sem = asyncio.Semaphore(2)
    kw = query.strip()
    total_rounds = len(rounds)
    per_round_cap = min(limit, 10) if limit is not None else 10

    def _score_round(rinfo: dict, recency: int, cos: list[dict]) -> list[tuple[float, int, float, dict]]:
        hits: list[tuple[float, int, float, dict]] = []
        for c in cos:
            sc = _score_museum_company_match(c, kw) if kw else 1.0
            if sc > 0:
                tagged = dict(c)
                tagged["_roundInfo"] = rinfo
                hits.append((sc, recency, float(c.get("totalValue") or 0), tagged))
        hits.sort(key=lambda item: (item[0], item[2]), reverse=True)
        return hits[:per_round_cap]

    async def _scan_one(r_idx: int, rinfo: dict) -> list[tuple[float, int, float, dict]]:
        recency = total_rounds - r_idx
        async with sem:
            try:
                cos = await bot.api.get_museum_round_companies(rinfo["round"], use_cache=True)
            except Exception:
                return []
            if not cos:
                return []
            return await asyncio.to_thread(_score_round, rinfo, recency, cos)

    per_round_hits = await asyncio.gather(*(_scan_one(i, r) for i, r in enumerate(rounds)))
    merged: list[tuple[float, int, float, dict]] = []
    for hits in per_round_hits:
        merged.extend(hits)
    merged.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return [item[3] for item in (merged[:limit] if limit is not None else merged)]


def build_museum_company_directors_embed(
    round_info: dict,
    company: dict,
    directors: list[dict],
    user_map: dict[str, str] | None = None,
    page: int = 0,
    per_page: int = 10,
) -> tuple[discord.Embed, int]:
    """建構歷史博物館公司股東持股排行分頁卡片，回傳 (embed, total_pages)。"""
    rkey = round_info["round"]
    rtitle = round_info["title"]
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    detail_url = f"{MUSEUM_BASE_URL}/{rkey}/company/detail/{cid}/"
    chairman_uid = str(company.get("chairman") or "")
    total_release = int(company.get("totalRelease") or 0)
    if total_release <= 0 and directors:
        total_release = sum(int(d.get("stocks") or 0) for d in directors)

    sorted_dirs = sorted(directors, key=lambda d: int(d.get("stocks") or 0), reverse=True)
    total_pages = max(1, (len(sorted_dirs) + per_page - 1) // per_page)
    cur_page = max(0, min(page, total_pages - 1))
    start_idx = cur_page * per_page
    page_items = sorted_dirs[start_idx : start_idx + per_page]

    lines: list[str] = []
    if sorted_dirs:
        lines.append(
            f"共 **`{len(sorted_dirs)}`** 位股東｜總釋出股數 **`{fmt_num(total_release)}`** 股\n"
        )
        for offset, d in enumerate(page_items, start=start_idx + 1):
            uid = str(d.get("userId") or "")
            qty = int(d.get("stocks") or 0)
            pct = (qty / total_release * 100.0) if total_release > 0 else 0.0
            uname = (user_map or {}).get(uid) or uid
            u_url = f"{MUSEUM_BASE_URL}/{rkey}/accountInfo/{uid}/"
            crown = "👑 " if uid and uid == chairman_uid else ""
            msg = str(d.get("message") or "").strip().replace("\n", " ")
            msg_suffix = f"\n　💬 {truncate_label(msg, 50)}" if msg else ""
            lines.append(
                f"`#{offset}` {crown}[{uname}]({u_url}) — **`{fmt_num(qty)}`** 股（`{pct:.2f}%`）{msg_suffix}"
            )
    else:
        lines.append("查無此公司於該歷史賽季的股東持股資料（可能已查封或無持股紀錄）。")

    embed = discord.Embed(
        title=truncate_label(f"👥 {rtitle} | {cname} — 歷史股東排行", 256),
        url=detail_url,
        description="\n".join(lines)[:4000],
        color=discord.Color.red() if company.get("isSeal") else discord.Color.teal(),
    )
    pic = str(company.get("pictureSmall") or company.get("pictureBig") or "").strip()
    if pic.startswith(("http://", "https://")):
        embed.set_thumbnail(url=pic)
    page_hint = f"｜第 {cur_page + 1}/{total_pages} 頁" if total_pages > 1 else ""
    _set_timed_footer(embed, f"Museum {rkey} | Company ID: {cid}{page_hint}")
    return embed, total_pages


class MuseumStockView(discord.ui.View):
    """歷史博物館公司三頁切換面板（公司總覽／角色簡介／歷史股東排行），支援單賽季與跨賽季多筆模糊結果切換。"""

    def __init__(
        self,
        round_info: dict,
        matches: list[dict],
        user_map: dict[str, str],
        selected_cid: str,
        active_tab: str = "overview",
        selected_round: str | None = None,
        matches_page: int = 0,
        directors_page: int = 0,
        directors_total_pages: int = 1,
    ) -> None:
        super().__init__(timeout=300)
        self.round_info = round_info
        self.matches = list(matches)
        self.user_map = user_map
        self.selected_cid = selected_cid
        self.selected_round = selected_round or round_info["round"]
        self.selected_key = f"{self.selected_round}:{self.selected_cid}"
        self.active_tab = active_tab
        self.matches_page = max(0, int(matches_page))
        self.matches_total_pages = 1
        self.directors_page = max(0, int(directors_page))
        self.directors_total_pages = max(1, int(directors_total_pages))

        btn_overview = discord.ui.Button(
            label="公司總覽",
            style=discord.ButtonStyle.primary if active_tab == "overview" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_overview.callback = self._on_overview
        self.add_item(btn_overview)

        btn_directors = discord.ui.Button(
            label="👥 股東排行",
            style=discord.ButtonStyle.primary if active_tab == "directors" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_directors.callback = self._on_directors
        self.add_item(btn_directors)

        btn_profile = discord.ui.Button(
            label="角色簡介",
            style=discord.ButtonStyle.primary if active_tab == "profile" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_profile.callback = self._on_profile
        self.add_item(btn_profile)

        btn_trend = discord.ui.Button(
            label="📈 跨賽季走勢圖",
            style=discord.ButtonStyle.primary,
            row=1,
        )
        btn_trend.callback = self._on_cross_season_trend
        self.add_item(btn_trend)

        next_row = 2

        if len(self.matches) > 1:
            round_keys = {
                (c.get("_roundInfo") or self.round_info)["round"]
                for c in self.matches
            }
            cross_round = len(round_keys) > 1
            options: list[discord.SelectOption] = []
            seen_vals: set[str] = set()
            for c in self.matches:
                cid = str(c.get("_id") or "")
                if not cid:
                    continue
                rinfo = c.get("_roundInfo") or self.round_info
                rkey = rinfo["round"]
                opt_val = f"{rkey}:{cid}"
                if opt_val in seen_vals:
                    continue
                seen_vals.add(opt_val)
                cname = str(c.get("companyName") or cid)
                price = c.get("lastPrice") if c.get("lastPrice") is not None else c.get("listPrice")
                total_val = c.get("totalValue")
                seal_tag = " [查封]" if c.get("isSeal") else ""
                r_prefix = f"[{rinfo['title']}] " if cross_round else ""
                options.append(
                    discord.SelectOption(
                        label=truncate_label(f"{cname}{seal_tag}", 100),
                        value=opt_val[:100],
                        description=truncate_label(
                            f"{r_prefix}股價 ${fmt_num(price)}｜市值 ${fmt_num(total_val)}", 100
                        ),
                        default=(opt_val == self.selected_key),
                    )
                )

            if options:
                self.matches_total_pages = max(1, (len(options) + 24) // 25)
                self.matches_page = max(0, min(self.matches_page, self.matches_total_pages - 1))
                start_i = self.matches_page * 25
                page_opts = options[start_i : start_i + 25]
                ph = (
                    f"選單第 {self.matches_page + 1}/{self.matches_total_pages} 頁（共 {len(options)} 筆）— 點此切換…"
                    if self.matches_total_pages > 1
                    else f"找到 {len(options)} 筆相似公司，點此切換查看其他結果…"
                )
                select = discord.ui.Select(
                    placeholder=ph,
                    min_values=1,
                    max_values=1,
                    options=page_opts,
                    row=next_row,
                )
                select.callback = self._on_select
                self.add_item(select)
                next_row += 1

                if self.matches_total_pages > 1:
                    btn_mprev = discord.ui.Button(
                        label="⬅️ 選單上頁",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page <= 0),
                        row=next_row,
                    )
                    btn_mprev.callback = self._on_matches_prev
                    self.add_item(btn_mprev)

                    btn_mpage = discord.ui.Button(
                        label=f"選單 {self.matches_page + 1}/{self.matches_total_pages}",
                        style=discord.ButtonStyle.secondary,
                        disabled=True,
                        row=next_row,
                    )
                    self.add_item(btn_mpage)

                    btn_mnext = discord.ui.Button(
                        label="選單下頁 ➡️",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page >= self.matches_total_pages - 1),
                        row=next_row,
                    )
                    btn_mnext.callback = self._on_matches_next
                    self.add_item(btn_mnext)
                    next_row += 1

        if active_tab == "directors" and self.directors_total_pages > 1:
            btn_dprev = discord.ui.Button(
                label="◀️ 上頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.directors_page <= 0),
                row=next_row,
            )
            btn_dprev.callback = self._on_directors_prev
            self.add_item(btn_dprev)

            btn_dnext = discord.ui.Button(
                label="下頁 ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.directors_page >= self.directors_total_pages - 1),
                row=next_row,
            )
            btn_dnext.callback = self._on_directors_next
            self.add_item(btn_dnext)

    async def _on_cross_season_trend(self, interaction: discord.Interaction) -> None:
        found = self._find_match(self.selected_key)
        if not found:
            await interaction.response.send_message("找不到該筆公司資料。", ephemeral=True)
            return
        _, target = found
        cname = str(target.get("companyName") or target.get("_id") or "")
        await interaction.response.defer(thinking=True)
        try:
            if hasattr(bot, "get_verified_museum_rounds"):
                rounds = await bot.get_verified_museum_rounds()
            else:
                rounds = list(getattr(bot, "museum_rounds", None) or [])
            if not rounds:
                await interaction.followup.send("無法取得歷史博物館賽季清單。", ephemeral=True)
                return
            embed, file = await build_museum_company_trend_message(bot.api, rounds, cname)
            await interaction.followup.send(embed=embed, file=file)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("產生角色跨賽季走勢圖", exc), ephemeral=True)

    def _find_match(self, key: str) -> tuple[dict, dict] | None:
        for c in self.matches:
            rinfo = c.get("_roundInfo") or self.round_info
            cid = str(c.get("_id") or "")
            if f"{rinfo['round']}:{cid}" == key or cid == key:
                return rinfo, c
        return None

    async def _render(
        self,
        interaction: discord.Interaction,
        key: str,
        tab: str,
        directors_page: int = 0,
    ) -> None:
        found = self._find_match(key)
        if not found:
            await interaction.response.send_message("找不到該筆公司資料。", ephemeral=True)
            return
        rinfo, target = found
        cid = str(target.get("_id") or "")
        rkey = rinfo["round"]
        need_defer = (tab in ("profile", "directors")) or (rkey != self.round_info["round"])

        if need_defer:
            await interaction.response.defer()
            umap = (
                self.user_map
                if rkey == self.round_info["round"]
                else await bot.api.get_museum_round_users(rkey, use_cache=True)
            )
            d_total = 1
            if tab == "profile":
                profile = await bot.api.get_museum_company_profile(rkey, cid, use_cache=True)
                embed = build_museum_company_profile_embed(rinfo, target, profile, user_map=umap)
            elif tab == "directors":
                profile = await bot.api.get_museum_company_profile(rkey, cid, use_cache=True)
                dirs = profile.get("directors") if isinstance(profile, dict) else []
                embed, d_total = build_museum_company_directors_embed(
                    rinfo,
                    target,
                    dirs or [],
                    user_map=umap,
                    page=directors_page,
                )
            else:
                embed = build_museum_company_embed(rinfo, target, user_map=umap)
            view = MuseumStockView(
                rinfo,
                self.matches,
                umap,
                selected_cid=cid,
                active_tab=tab,
                selected_round=rkey,
                matches_page=self.matches_page,
                directors_page=max(0, min(directors_page, d_total - 1)),
                directors_total_pages=d_total,
            )
            await interaction.edit_original_response(embed=embed, view=view)
        else:
            embed = build_museum_company_embed(rinfo, target, user_map=self.user_map)
            view = MuseumStockView(
                rinfo,
                self.matches,
                self.user_map,
                selected_cid=cid,
                active_tab=tab,
                selected_round=rkey,
                matches_page=self.matches_page,
            )
            await interaction.response.edit_message(embed=embed, view=view)

    async def _on_overview(self, interaction: discord.Interaction) -> None:
        await self._render(interaction, self.selected_key, "overview")

    async def _on_profile(self, interaction: discord.Interaction) -> None:
        await self._render(interaction, self.selected_key, "profile")

    async def _on_directors(self, interaction: discord.Interaction) -> None:
        await self._render(interaction, self.selected_key, "directors", directors_page=0)

    async def _on_directors_prev(self, interaction: discord.Interaction) -> None:
        await self._render(interaction, self.selected_key, "directors", directors_page=max(0, self.directors_page - 1))

    async def _on_directors_next(self, interaction: discord.Interaction) -> None:
        await self._render(
            interaction,
            self.selected_key,
            "directors",
            directors_page=min(self.directors_total_pages - 1, self.directors_page + 1),
        )

    async def _on_select(self, interaction: discord.Interaction) -> None:
        key = interaction.data["values"][0]
        await self._render(interaction, key, self.active_tab, directors_page=0)

    async def _on_matches_prev(self, interaction: discord.Interaction) -> None:
        new_view = MuseumStockView(
            self.round_info,
            self.matches,
            self.user_map,
            selected_cid=self.selected_cid,
            active_tab=self.active_tab,
            selected_round=self.selected_round,
            matches_page=max(0, self.matches_page - 1),
            directors_page=self.directors_page,
            directors_total_pages=self.directors_total_pages,
        )
        await interaction.response.edit_message(view=new_view)

    async def _on_matches_next(self, interaction: discord.Interaction) -> None:
        new_view = MuseumStockView(
            self.round_info,
            self.matches,
            self.user_map,
            selected_cid=self.selected_cid,
            active_tab=self.active_tab,
            selected_round=self.selected_round,
            matches_page=min(self.matches_total_pages - 1, self.matches_page + 1),
            directors_page=self.directors_page,
            directors_total_pages=self.directors_total_pages,
        )
        await interaction.response.edit_message(view=new_view)


_MUSEUM_AC_MAX_CONCURRENT_SCANS = 2
_MUSEUM_AC_RAM_FALLBACK_BUDGET_SEC = 0.15
_MUSEUM_AC_RAM_FALLBACK_COMPANY_MAX_ITEMS = 4000
_MUSEUM_AC_RAM_FALLBACK_PLAYER_MAX_ITEMS = 6000
_MUSEUM_AC_RAM_FALLBACK_YIELD_EVERY = 512
_MUSEUM_AC_SCAN_LOCK = threading.Lock()
_MUSEUM_AC_ACTIVE_SCANS = 0
_MUSEUM_AC_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=_MUSEUM_AC_MAX_CONCURRENT_SCANS,
    thread_name_prefix="museum-ac",
)


def _try_acquire_museum_ac_slot() -> bool:
    """嘗試取得背景磁碟掃描名額（達上限時回傳 False 改走零 I/O 記憶體回退）。"""
    global _MUSEUM_AC_ACTIVE_SCANS
    with _MUSEUM_AC_SCAN_LOCK:
        if _MUSEUM_AC_ACTIVE_SCANS >= _MUSEUM_AC_MAX_CONCURRENT_SCANS:
            return False
        _MUSEUM_AC_ACTIVE_SCANS += 1
        return True


def _release_museum_ac_slot() -> None:
    """歸還背景磁碟掃描名額。"""
    global _MUSEUM_AC_ACTIVE_SCANS
    with _MUSEUM_AC_SCAN_LOCK:
        _MUSEUM_AC_ACTIVE_SCANS = max(0, _MUSEUM_AC_ACTIVE_SCANS - 1)


class _MuseumAcScanSlot:
    """管理單次自動補全磁碟掃描名額，確保啟動前取消或正常結束都恰好歸還一次。"""

    def __init__(self) -> None:
        self._started = False
        self._released = False

    def try_begin(self) -> bool:
        """工作執行緒啟動時呼叫；若已提前取消釋放則回傳 False 以略過磁碟掃描。"""
        with _MUSEUM_AC_SCAN_LOCK:
            if self._released:
                return False
            self._started = True
            return True

    def release_from_worker(self) -> None:
        """工作執行緒結束時歸還名額。"""
        global _MUSEUM_AC_ACTIVE_SCANS
        with _MUSEUM_AC_SCAN_LOCK:
            if self._released:
                return
            self._released = True
            _MUSEUM_AC_ACTIVE_SCANS = max(0, _MUSEUM_AC_ACTIVE_SCANS - 1)

    def release_if_not_started(self, _fut: object = None) -> None:
        """Future 完成／取消回呼或提交失敗時呼叫：若執行緒尚未開始則立即歸還名額。"""
        global _MUSEUM_AC_ACTIVE_SCANS
        with _MUSEUM_AC_SCAN_LOCK:
            if self._started or self._released:
                return
            self._released = True
            _MUSEUM_AC_ACTIVE_SCANS = max(0, _MUSEUM_AC_ACTIVE_SCANS - 1)


async def museum_company_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """指定賽季時補全該季公司；留空或選 all 時於已快取的跨賽季清單即時補全（避免超時）。"""
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        overall_deadline = time.monotonic() + 2.2

        def _remaining(cap: float) -> float:
            return max(0.0, min(cap, overall_deadline - time.monotonic()))

        rounds_timeout = _remaining(0.8)
        if rounds_timeout <= 0.05:
            return []
        rounds = await bot.get_verified_museum_rounds(timeout=rounds_timeout)
        if not rounds:
            return []
        ns_round = getattr(interaction.namespace, "round", None)
        r_raw = str(ns_round).strip().lower() if ns_round else ""
        specific = _resolve_museum_round(rounds, r_raw)

        if specific:
            spec_timeout = _remaining(1.2)
            if spec_timeout <= 0.05:
                return []
            companies = await asyncio.wait_for(
                bot.api.get_museum_round_companies(specific["round"], use_cache=True),
                timeout=spec_timeout,
            )
            matched = search_museum_companies_fuzzy(companies, current, limit=25)
            choices: list[app_commands.Choice[str]] = []
            for c in matched:
                cid = str(c.get("_id") or "")
                cname = str(c.get("companyName") or cid)
                price = c.get("lastPrice") if c.get("lastPrice") is not None else c.get("listPrice")
                seal_tag = " [查封]" if c.get("isSeal") else ""
                label = truncate_label(f"{cname}{seal_tag} (${fmt_num(price)})", 100)
                choices.append(app_commands.Choice(name=label, value=cid))
            return choices

        # 跨賽季即時補全：先掃描零 I/O 的記憶體快取，不足時再於嚴格限時內補掃磁碟快取，避免超過 Discord 3 秒上限
        kw = current.strip().lower()

        scan_timeout = _remaining(1.2)
        if scan_timeout <= 0.05:
            return []
        scan_deadline = min(time.monotonic() + 0.85, overall_deadline - 0.15)

        def _scan_company_caches_sync() -> tuple[list[tuple[float, int, float, dict, dict]], bool]:
            deadline = scan_deadline
            hits: list[tuple[float, int, float, dict, dict]] = []
            any_loaded = False
            total_r = len(rounds)
            ram_rounds: list[tuple[int, dict, list]] = []
            disk_rounds: list[tuple[int, dict, str]] = []
            for idx_r, rinfo in enumerate(rounds):
                key = f"museum:companies:{rinfo['round']}"
                cos = bot.api._get_cached(key)
                if cos:
                    ram_rounds.append((idx_r, rinfo, cos))
                else:
                    disk_rounds.append((idx_r, rinfo, key))

            exact_hits = 0

            def _scan_one(idx_r: int, rinfo: dict, cos: list) -> None:
                nonlocal any_loaded, exact_hits
                any_loaded = True
                rec = total_r - idx_r
                for idx_c, c in enumerate(cos):
                    if (idx_c & 255) == 0 and time.monotonic() >= deadline:
                        break
                    if not kw:
                        hits.append((1.0, rec, float(c.get("totalValue") or 0), rinfo, c))
                        if len(hits) >= 25:
                            break
                        continue
                    cname_l = str(c.get("companyName") or "").lower()
                    cid_l = str(c.get("_id") or "").lower()
                    if kw == cid_l or kw == cname_l:
                        sc = 100.0
                    elif cname_l.startswith(kw):
                        sc = 90.0
                    elif kw in cname_l or kw in cid_l:
                        sc = 80.0
                    elif any(kw in str(t).lower() for t in (c.get("tags") or [])):
                        sc = 70.0
                    else:
                        continue
                    hits.append((sc, rec, float(c.get("totalValue") or 0), rinfo, c))
                    if sc >= 100.0:
                        exact_hits += 1
                        if exact_hits >= 25:
                            break

            for idx_r, rinfo, cos in ram_rounds:
                if time.monotonic() >= deadline:
                    break
                _scan_one(idx_r, rinfo, cos)
                if (not kw and len(hits) >= 25) or (kw and exact_hits >= 25):
                    return hits, any_loaded

            if ((not kw and len(hits) < 25) or (kw and exact_hits < 25)) and time.monotonic() < deadline:
                for idx_r, rinfo, key in disk_rounds:
                    if time.monotonic() >= deadline:
                        break
                    cos = bot.api._read_museum_disk_sync(key)
                    if not cos:
                        continue
                    _scan_one(idx_r, rinfo, cos)
                    if (not kw and len(hits) >= 25) or (kw and exact_hits >= 25):
                        break
            return hits, any_loaded

        async def _scan_company_ram_only() -> tuple[list[tuple[float, int, float, dict, dict]], bool]:
            hits_r: list[tuple[float, int, float, dict, dict]] = []
            loaded_r = False
            total_r = len(rounds)
            ram_deadline = min(
                time.monotonic() + _MUSEUM_AC_RAM_FALLBACK_BUDGET_SEC,
                overall_deadline - 0.15,
            )
            scanned = 0
            exact_hits = 0
            for idx_r, rinfo in enumerate(rounds):
                if time.monotonic() >= ram_deadline or scanned >= _MUSEUM_AC_RAM_FALLBACK_COMPANY_MAX_ITEMS:
                    break
                cos = bot.api._get_cached(f"museum:companies:{rinfo['round']}")
                if not cos:
                    continue
                loaded_r = True
                rec = total_r - idx_r
                for c in cos:
                    scanned += 1
                    if scanned > _MUSEUM_AC_RAM_FALLBACK_COMPANY_MAX_ITEMS:
                        return hits_r, loaded_r
                    if scanned % _MUSEUM_AC_RAM_FALLBACK_YIELD_EVERY == 0:
                        if time.monotonic() >= ram_deadline:
                            return hits_r, loaded_r
                        await asyncio.sleep(0)
                        if time.monotonic() >= ram_deadline:
                            return hits_r, loaded_r
                    if not kw:
                        hits_r.append((1.0, rec, float(c.get("totalValue") or 0), rinfo, c))
                        if len(hits_r) >= 25:
                            return hits_r, loaded_r
                        continue
                    cname_l = str(c.get("companyName") or "").lower()
                    cid_l = str(c.get("_id") or "").lower()
                    if kw == cid_l or kw == cname_l:
                        sc = 100.0
                    elif cname_l.startswith(kw):
                        sc = 90.0
                    elif kw in cname_l or kw in cid_l:
                        sc = 80.0
                    elif any(kw in str(t).lower() for t in (c.get("tags") or [])):
                        sc = 70.0
                    else:
                        continue
                    hits_r.append((sc, rec, float(c.get("totalValue") or 0), rinfo, c))
                    if sc >= 100.0:
                        exact_hits += 1
                        if exact_hits >= 25:
                            return hits_r, loaded_r
            return hits_r, loaded_r

        if not _try_acquire_museum_ac_slot():
            scored, any_loaded = await _scan_company_ram_only()
        else:
            slot = _MuseumAcScanSlot()

            def _run_comp_scan() -> tuple[list[tuple[float, int, float, dict, dict]], bool]:
                if not slot.try_begin():
                    return [], False
                try:
                    return _scan_company_caches_sync()
                finally:
                    slot.release_from_worker()

            try:
                loop = asyncio.get_running_loop()
                fut = loop.run_in_executor(_MUSEUM_AC_EXECUTOR, _run_comp_scan)
                fut.add_done_callback(slot.release_if_not_started)
                scored, any_loaded = await asyncio.wait_for(fut, timeout=scan_timeout)
            except asyncio.CancelledError:
                slot.release_if_not_started()
                raise
            except Exception:
                slot.release_if_not_started()
                return []

        if not any_loaded:
            fallback_timeout = _remaining(1.0)
            if fallback_timeout <= 0.15:
                return []
            latest_cos = await asyncio.wait_for(
                bot.api.get_museum_round_companies(rounds[0]["round"], use_cache=True),
                timeout=fallback_timeout,
            )
            for c in latest_cos:
                if not kw:
                    scored.append((1.0, 1, float(c.get("totalValue") or 0), rounds[0], c))
                    if len(scored) >= 25:
                        break
                    continue
                cname_l = str(c.get("companyName") or "").lower()
                cid_l = str(c.get("_id") or "").lower()
                if kw == cid_l or kw == cname_l:
                    sc = 100.0
                elif cname_l.startswith(kw):
                    sc = 90.0
                elif kw in cname_l or kw in cid_l:
                    sc = 80.0
                elif any(kw in str(t).lower() for t in (c.get("tags") or [])):
                    sc = 70.0
                else:
                    continue
                scored.append((sc, 1, float(c.get("totalValue") or 0), rounds[0], c))

        scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)

        choices = []
        for _, _, _, rinfo, c in scored[:25]:
            cid = str(c.get("_id") or "")
            cname = str(c.get("companyName") or cid)
            price = c.get("lastPrice") if c.get("lastPrice") is not None else c.get("listPrice")
            seal_tag = " [查封]" if c.get("isSeal") else ""
            label = truncate_label(f"[{rinfo['round']}] {cname}{seal_tag} (${fmt_num(price)})", 100)
            val = f"{MUSEUM_BASE_URL}/{rinfo['round']}/company/detail/{cid}"
            choices.append(app_commands.Choice(name=label, value=val[:100]))
        return choices
    except Exception:
        return []


def build_museum_player_embed(
    round_info: dict,
    user_id: str,
    user_map: dict[str, str],
    companies: list[dict],
    wealth_data: dict | None = None,
    player_stocks: list[dict] | None = None,
    player_wealth: dict[str, Any] | None = None,
    active_tab: str = "overview",
    page: int = 0,
    per_page: int = 8,
    wealth_fetch_failed: bool = False,
    detail_fetch_failed: bool = False,
) -> tuple[discord.Embed, int]:
    """
    建立歷史博物館玩家詳情 Embed（雙頁分頁：overview 總覽與職位／stocks 歷史持股明細），
    回傳 (embed, total_pages)。
    """
    rkey = round_info["round"]
    rtitle = round_info["title"]
    uname = user_map.get(user_id) or user_id
    comp_by_id = {str(c.get("_id") or ""): c for c in companies if c.get("_id")}

    wealth_rows = (wealth_data or {}).get("rows") or []
    w_rank = None
    w_row = None
    for idx_w, wr in enumerate(wealth_rows, start=1):
        if str(wr.get("userId") or "") == user_id:
            w_rank = idx_w
            w_row = wr
            if uname == user_id and wr.get("name"):
                uname = str(wr["name"])
            break

    # 整理持股清單並結合該季公司參考價計算參考市值（依參考市值由高到低、同值依股數排序）
    enriched_stocks: list[dict] = []
    total_stock_val = 0
    total_shares = 0
    for st in player_stocks or []:
        cid = str(st.get("companyId") or "")
        qty = int(st.get("stocks") or 0)
        if not cid or qty <= 0:
            continue
        c_obj = comp_by_id.get(cid) or {}
        price = c_obj.get("listPrice") if c_obj.get("listPrice") is not None else c_obj.get("lastPrice")
        price_val = int(price or 0)
        mkt_val = qty * price_val
        total_stock_val += mkt_val
        total_shares += qty
        enriched_stocks.append(
            {
                "companyId": cid,
                "companyName": st.get("companyName") or c_obj.get("companyName") or cid,
                "stocks": qty,
                "price": price_val,
                "marketValue": mkt_val,
                "isSeal": bool(st.get("isSeal") or c_obj.get("isSeal")),
            }
        )
    enriched_stocks.sort(key=lambda x: (x["marketValue"], x["stocks"]), reverse=True)

    if active_tab == "stocks":
        stocks_per_page = 10
        total_pages = max(1, math.ceil(len(enriched_stocks) / stocks_per_page))
        page = max(0, min(page, total_pages - 1))
        start = page * stocks_per_page

        embed = discord.Embed(
            title=f"📈 歷史博物館｜{rtitle} 玩家持股：{uname}",
            url=f"{MUSEUM_BASE_URL}/{rkey}/accountInfo/{user_id}/",
            color=discord.Color.teal(),
        )
        embed.add_field(name="持股公司數", value=f"`{fmt_num(len(enriched_stocks))}` 家", inline=True)
        embed.add_field(name="參考持股總值", value=f"`${fmt_num(total_stock_val)}`", inline=True)
        embed.add_field(name="合計持股數", value=f"`{fmt_num(total_shares)}` 股", inline=True)

        if detail_fetch_failed:
            embed.description = "⚠️ 玩家持股資料讀取失敗，暫無法顯示該賽季持股清單，請稍後重試。"
        elif not enriched_stocks:
            embed.description = "該賽季查無持股資料（或博物館頁面未收錄持股清單）。"
        else:
            chunk = enriched_stocks[start : start + stocks_per_page]
            lines = []
            for idx_s, s in enumerate(chunk, start=start + 1):
                c_url = f"{MUSEUM_BASE_URL}/{rkey}/company/detail/{s['companyId']}"
                seal_tag = " `[查封]`" if s["isSeal"] else ""
                val_txt = f"（參考值 `${fmt_num(s['marketValue'])}`）" if s["marketValue"] > 0 else ""
                lines.append(
                    f"{idx_s}. [{s['companyName']}]({c_url}){seal_tag}｜`{fmt_num(s['stocks'])}` 股{val_txt}"
                )
            desc = "\n".join(lines)
            embed.description = desc if len(desc) <= 4090 else desc[:4085] + "\n…"

        page_note = f"第 {page + 1}/{total_pages} 頁｜" if total_pages > 1 else ""
        _set_timed_footer(embed, f"{page_note}Museum {rkey}｜User ID: {user_id}")
        return embed, total_pages

    # overview 分頁
    chair_cos = sorted(
        [c for c in companies if str(c.get("chairman") or "") == user_id],
        key=lambda c: float(c.get("totalValue") or 0),
        reverse=True,
    )
    mgr_cos = sorted(
        [c for c in companies if str(c.get("manager") or "") == user_id],
        key=lambda c: float(c.get("totalValue") or 0),
        reverse=True,
    )

    max_len = max(len(chair_cos), len(mgr_cos))
    total_pages = max(1, math.ceil(max_len / per_page))
    page = max(0, min(page, total_pages - 1))
    start = page * per_page

    pw = player_wealth or {}
    desc_parts: list[str] = []
    if pw.get("isInVacation"):
        vac_txt = "🏖️ **該季結算時處於渡假中**"
        if pw.get("isEndingVacation"):
            vac_txt += "（將於本商業季度結束渡假）"
        desc_parts.append(vac_txt)
    if detail_fetch_failed:
        desc_parts.append("⚠️ 玩家詳情與持股資料讀取失敗（現金與持股欄位暫缺，顯示可能不完整）")
    museum_desc = "\n".join(desc_parts) if desc_parts else None

    embed = discord.Embed(
        title=f"🏛️ 歷史博物館｜{rtitle} 玩家：{uname}",
        url=f"{MUSEUM_BASE_URL}/{rkey}/accountInfo/{user_id}/",
        description=museum_desc,
        color=discord.Color.blue() if pw.get("isInVacation") else discord.Color.gold(),
    )
    if "money" in pw:
        est_total = int(pw["money"]) + total_stock_val
        embed.add_field(name="💰 估算總資產", value=f"`${fmt_num(est_total)}`", inline=True)
        embed.add_field(name="💵 賽季結算現金", value=f"`${fmt_num(pw['money'])}`", inline=True)
        embed.add_field(name="📈 持股參考市值", value=f"`${fmt_num(total_stock_val)}`", inline=True)

    if w_row:
        embed.add_field(
            name="🏆 最終季報財富排行",
            value=(
                f"第 **`#{w_rank}`** 名｜季報總財富 **`${fmt_num(w_row.get('totalWealth', 0))}`**"
                f"（現金 `${fmt_num(w_row.get('money', 0))}` ＋ 持股 `${fmt_num(w_row.get('stocksValue', 0))}`）"
            ),
            inline=False,
        )
    elif wealth_fetch_failed:
        embed.add_field(
            name="🏆 最終季報財富排行",
            value="⚠️ 財富排行榜資料讀取失敗，暫無法確認名次",
            inline=False,
        )
    else:
        embed.add_field(
            name="🏆 最終季報財富排行",
            value="未進入最終季報大富翁前段榜單",
            inline=False,
        )

    if enriched_stocks:
        embed.add_field(
            name="歷史持股摘要",
            value=f"共持有 **`{fmt_num(len(enriched_stocks))}`** 家公司（參考總值 `${fmt_num(total_stock_val)}`）｜點下方「📈 歷史持股明細」查看完整清單",
            inline=False,
        )

    def _fmt_company_page(cos: list[dict]) -> str:
        if not cos:
            return "無"
        chunk = cos[start : start + per_page]
        if not chunk:
            return "（已於前頁顯示完畢）"
        lines = []
        for idx_c, c in enumerate(chunk, start=start + 1):
            cid = str(c.get("_id") or "")
            cname = str(c.get("companyName") or cid)
            val = int(c.get("totalValue") or 0)
            c_url = f"{MUSEUM_BASE_URL}/{rkey}/company/detail/{cid}"
            lines.append(f"{idx_c}. [{cname}]({c_url})（市值 `${fmt_num(val)}`）")
        txt = "\n".join(lines)
        return txt if len(txt) <= 1020 else txt[:1015] + "\n…"

    embed.add_field(
        name=f"擔任董事長（共 {len(chair_cos)} 家）",
        value=_fmt_company_page(chair_cos),
        inline=False,
    )
    embed.add_field(
        name=f"擔任經理（共 {len(mgr_cos)} 家）",
        value=_fmt_company_page(mgr_cos),
        inline=False,
    )
    page_note = f"第 {page + 1}/{total_pages} 頁｜" if total_pages > 1 else ""
    _set_timed_footer(embed, f"{page_note}Museum {rkey}｜User ID: {user_id}")
    return embed, total_pages


async def search_museum_players_across_rounds_with_status(
    rounds: list[dict],
    query: str,
    limit: int | None = None,
    *,
    exact_id_only: bool = False,
    allow_fuzzy: bool = True,
    dedupe_by_uid: bool = False,
) -> dict[str, Any]:
    """
    跨所有歷史賽季串流搜尋玩家並回報各屆名冊讀取完整性（低記憶體、不卡住事件迴圈）：
    - 優先呼叫嚴格版 get_museum_round_users_strict()，逐屆記錄讀取失敗賽季，避免把失敗誤判成「無紀錄」。
    - 第一階段（快速掃描）：O(1) 精確 User ID 與純字串子字串比對；全程包在 Semaphore 內避免同時載入多份大型字典。
    - 第二階段（低優先容錯補查）：僅在所有賽季皆無任何快速命中、且查詢字詞並非 17 碼 Meteor User ID 時，
      以單執行緒分季執行 difflib 容錯比對，徹底避免在 0.25 vCPU 環境下搶佔 GIL 造成 Discord／DDP 逾時斷線。
    """
    kw = query.strip()
    kw_l = kw.lower()
    total_rounds = len(rounds)
    is_meteor_id = (len(kw) == 17 and kw.isalnum()) or kw.startswith("!")
    effective_fuzzy = allow_fuzzy and (not exact_id_only) and (not is_meteor_id)

    def _round_label(rinfo: dict) -> str:
        num = int(rinfo.get("num") or 0)
        return f"R{num}" if num > 0 else str(rinfo.get("round") or "")

    async def _fetch_users(rkey: str) -> dict[str, str]:
        if hasattr(bot.api, "get_museum_round_users_strict"):
            umap = await bot.api.get_museum_round_users_strict(rkey, use_cache=True)
        else:
            umap = await bot.api.get_museum_round_users(rkey, use_cache=True)
        if not isinstance(umap, dict):
            raise RuntimeError(f"博物館名冊格式異常：{rkey}")
        return umap

    def _scan_fast_sync(rinfo: dict, recency: int, umap: dict[str, str]) -> list[tuple[float, int, dict, str, str]]:
        # 1. O(1) 精確 User ID 命中（毫秒級完成）
        if kw in umap:
            return [(100.0, recency, rinfo, kw, umap[kw])]
        if exact_id_only:
            return []

        # 2. 快速 C 層級字串比對（無 difflib）
        fast_hits: list[tuple[float, int, dict, str, str]] = []
        for uid, uname in umap.items():
            uname_l = uname.lower()
            if kw_l == uname_l or kw_l == uid.lower():
                fast_hits.append((100.0, recency, rinfo, uid, uname))
            elif uname_l.startswith(kw_l):
                fast_hits.append((90.0, recency, rinfo, uid, uname))
            elif kw_l in uname_l:
                fast_hits.append((80.0, recency, rinfo, uid, uname))
        per_round_fast_cap = (max(5, int(limit)) if limit is not None else None) if dedupe_by_uid else 5
        if fast_hits:
            fast_hits.sort(key=lambda x: x[0], reverse=True)
            return fast_hits[:per_round_fast_cap] if per_round_fast_cap is not None else fast_hits
        return []

    def _scan_fuzzy_sync(rinfo: dict, recency: int, umap: dict[str, str]) -> list[tuple[float, int, dict, str, str]]:
        fuzzy_hits: list[tuple[float, int, dict, str, str]] = []
        for uid, uname in umap.items():
            sc = _score_museum_player_match(uid, uname, kw, allow_fuzzy=True)
            if sc > 0:
                fuzzy_hits.append((sc, recency, rinfo, uid, uname))
        fuzzy_hits.sort(key=lambda x: x[0], reverse=True)
        per_round_fuzzy_cap = (max(3, int(limit)) if limit is not None else None) if dedupe_by_uid else 3
        return fuzzy_hits[:per_round_fuzzy_cap] if per_round_fuzzy_cap is not None else fuzzy_hits

    # 第一階段：控制在 Semaphore(2) 內逐批讀取與快速比對，兼顧速度與 1 GB RAM／0.25 vCPU 穩定度
    sem = asyncio.Semaphore(2)
    failed_rkeys: set[str] = set()
    round_meta_map: dict[str, tuple[int, str]] = {
        str(r.get("round") or ""): (int(r.get("num") or 0), _round_label(r))
        for r in rounds
        if isinstance(r, dict) and str(r.get("round") or "").strip()
    }

    async def _scan_one_fast(r_idx: int, rinfo: dict) -> list[tuple[float, int, dict, str, str]]:
        recency = total_rounds - r_idx
        rkey = str(rinfo.get("round") or "")
        async with sem:
            try:
                umap = await _fetch_users(rkey)
            except Exception:
                if rkey:
                    failed_rkeys.add(rkey)
                return []
            if not umap:
                return []
            return await asyncio.to_thread(_scan_fast_sync, rinfo, recency, umap)

    per_round_hits = await asyncio.gather(*(_scan_one_fast(i, r) for i, r in enumerate(rounds)))
    merged: list[tuple[float, int, dict, str, str]] = []
    for hits in per_round_hits:
        merged.extend(hits)

    # 第二階段：僅在全部賽季皆無任何快速命中、且允許容錯搜尋時，逐季單線低負載補查（每季讓出事件迴圈）
    if not merged and effective_fuzzy:
        for r_idx, rinfo in enumerate(rounds):
            recency = total_rounds - r_idx
            rkey = str(rinfo.get("round") or "")
            if rkey in failed_rkeys:
                continue
            try:
                umap = await _fetch_users(rkey)
            except Exception:
                if rkey:
                    failed_rkeys.add(rkey)
                continue
            if not umap:
                continue
            hits = await asyncio.to_thread(_scan_fuzzy_sync, rinfo, recency, umap)
            if hits:
                merged.extend(hits)
            await asyncio.sleep(0.02)

    merged.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if dedupe_by_uid:
        deduped: list[tuple[float, int, dict, str, str]] = []
        seen_uids: set[str] = set()
        for item in merged:
            uid_s = str(item[3] or "").strip()
            if not uid_s or uid_s in seen_uids:
                continue
            seen_uids.add(uid_s)
            deduped.append(item)
        merged = deduped
    final_items = merged[:limit] if limit is not None else merged
    failed_sorted = sorted(
        failed_rkeys,
        key=lambda rk: (round_meta_map.get(rk, (0, rk))[0], rk),
    )
    failed_labels = [round_meta_map.get(rk, (0, rk))[1] for rk in failed_sorted]
    succeeded_rounds = max(0, total_rounds - len(failed_labels))
    return {
        "matches": [(rinfo, uid, uname) for _, _, rinfo, uid, uname in final_items],
        "failed_rounds": failed_labels,
        "total_rounds": total_rounds,
        "succeeded_rounds": succeeded_rounds,
        "status": "partial" if failed_labels else "complete",
    }


async def search_museum_players_across_rounds(
    rounds: list[dict],
    query: str,
    limit: int | None = None,
    *,
    exact_id_only: bool = False,
    allow_fuzzy: bool = True,
    dedupe_by_uid: bool = False,
) -> list[tuple[dict, str, str]]:
    """相容包裝：跨所有歷史賽季串流搜尋玩家並直接回傳命中清單。"""
    res = await search_museum_players_across_rounds_with_status(
        rounds,
        query,
        limit=limit,
        exact_id_only=exact_id_only,
        allow_fuzzy=allow_fuzzy,
        dedupe_by_uid=dedupe_by_uid,
    )
    return res["matches"]


async def fetch_museum_wealth_rank_checked(api: Any, rkey: str) -> tuple[dict | None, bool]:
    """嚴格讀取賽季財富排行榜；回傳 (wealth_data, fetch_failed)。"""
    try:
        if hasattr(api, "get_museum_round_wealth_rank_strict"):
            data = await api.get_museum_round_wealth_rank_strict(rkey, use_cache=True)
        else:
            data = await api.get_museum_round_wealth_rank(rkey, use_cache=True)
        if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
            return (None, True)
        return (data, False)
    except Exception:
        return (None, True)


async def fetch_museum_player_detail_checked(api: Any, rkey: str, uid: str) -> tuple[dict, bool]:
    """嚴格讀取玩家詳情（現金與持股）；回傳 (detail_dict, fetch_failed)。"""
    try:
        if hasattr(api, "get_museum_player_detail_strict"):
            data = await api.get_museum_player_detail_strict(rkey, uid, use_cache=True)
        else:
            data = await api.get_museum_player_detail(rkey, uid, use_cache=True)
        if not isinstance(data, dict) or not isinstance(data.get("stocks"), list):
            return ({"stocks": [], "wealth": {}}, True)
        return (data, False)
    except Exception:
        return ({"stocks": [], "wealth": {}}, True)


class MuseumPlayerView(discord.ui.View):
    """歷史博物館玩家互動面板（總覽與職位／歷史持股明細雙頁切換＋分頁瀏覽＋一鍵查詢本賽季資料＋單／跨賽季玩家切換）。"""

    def __init__(
        self,
        round_info: dict,
        matches: list[tuple[dict, str, str]],
        user_map: dict[str, str],
        companies: list[dict],
        wealth_data: dict | None,
        player_stocks: list[dict] | None,
        selected_uid: str,
        selected_round: str | None = None,
        active_tab: str = "overview",
        page: int = 0,
        total_pages: int = 1,
        matches_page: int = 0,
        player_wealth: dict[str, Any] | None = None,
        ephemeral: bool = False,
        wealth_fetch_failed: bool = False,
        detail_fetch_failed: bool = False,
    ) -> None:
        super().__init__(timeout=300)
        self.ephemeral = bool(ephemeral)
        self.wealth_fetch_failed = bool(wealth_fetch_failed)
        self.detail_fetch_failed = bool(detail_fetch_failed)
        self.round_info = round_info
        self.matches = list(matches)
        self.user_map = user_map
        self.companies = companies
        self.wealth_data = wealth_data
        self.player_stocks = player_stocks or []
        self.player_wealth = player_wealth or {}
        self.selected_uid = selected_uid
        self.selected_round = selected_round or round_info["round"]
        self.selected_key = f"{self.selected_round}:{self.selected_uid}"
        self.active_tab = active_tab
        self.page = max(0, min(page, max(1, total_pages) - 1))
        self.total_pages = max(1, total_pages)
        self.matches_page = max(0, int(matches_page))
        self.matches_total_pages = 1

        btn_overview = discord.ui.Button(
            label="👤 總覽與職位",
            style=discord.ButtonStyle.primary if active_tab == "overview" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_overview.callback = self._on_overview
        self.add_item(btn_overview)

        stocks_label = f"📈 歷史持股 ({len(self.player_stocks)})" if self.player_stocks else "📈 歷史持股明細"
        btn_stocks = discord.ui.Button(
            label=stocks_label,
            style=discord.ButtonStyle.primary if active_tab == "stocks" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_stocks.callback = self._on_stocks
        self.add_item(btn_stocks)

        btn_player_trend = discord.ui.Button(
            label="📈 跨賽季財富曲線",
            style=discord.ButtonStyle.primary,
            row=1,
        )
        btn_player_trend.callback = self._on_cross_season_wealth_trend
        self.add_item(btn_player_trend)

        btn_current_season = discord.ui.Button(
            label="📊 查詢本賽季資料",
            style=discord.ButtonStyle.secondary,
            row=1,
        )
        btn_current_season.callback = self._on_current_season
        self.add_item(btn_current_season)

        next_row = 2

        if len(self.matches) > 1:
            round_keys = {rinfo["round"] for rinfo, _, _ in self.matches}
            cross_round = len(round_keys) > 1
            wealth_rank_map = {
                str(w.get("userId") or ""): idx
                for idx, w in enumerate((wealth_data or {}).get("rows") or [], start=1)
            }
            options: list[discord.SelectOption] = []
            seen_vals: set[str] = set()
            for rinfo, uid, uname in self.matches:
                rkey = rinfo["round"]
                opt_val = f"{rkey}:{uid}"
                if opt_val in seen_vals:
                    continue
                seen_vals.add(opt_val)
                rk = wealth_rank_map.get(uid) if rkey == self.round_info["round"] else None
                if cross_round:
                    desc = f"[{rinfo['title']}] " + (f"財富榜 #{rk}｜ID: {uid}" if rk else f"ID: {uid}")
                else:
                    desc = f"財富榜 #{rk}｜ID: {uid}" if rk else f"ID: {uid}"
                options.append(
                    discord.SelectOption(
                        label=truncate_label(uname, 95),
                        value=opt_val[:100],
                        description=truncate_label(desc, 95),
                        default=(opt_val == self.selected_key),
                    )
                )
            if options:
                self.matches_total_pages = max(1, (len(options) + 24) // 25)
                self.matches_page = max(0, min(self.matches_page, self.matches_total_pages - 1))
                start_i = self.matches_page * 25
                page_opts = options[start_i : start_i + 25]
                ph = (
                    f"選單第 {self.matches_page + 1}/{self.matches_total_pages} 頁（共 {len(options)} 筆）— 點此切換…"
                    if self.matches_total_pages > 1
                    else "切換其他符合的歷史玩家..."
                )
                sel = discord.ui.Select(
                    placeholder=ph,
                    options=page_opts,
                    min_values=1,
                    max_values=1,
                    row=next_row,
                )
                sel.callback = self._on_select
                self.add_item(sel)
                next_row += 1

                if self.matches_total_pages > 1:
                    btn_mprev = discord.ui.Button(
                        label="⬅️ 選單上頁",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page <= 0),
                        row=next_row,
                    )
                    btn_mprev.callback = self._on_matches_prev
                    self.add_item(btn_mprev)

                    btn_mpage = discord.ui.Button(
                        label=f"選單 {self.matches_page + 1}/{self.matches_total_pages}",
                        style=discord.ButtonStyle.secondary,
                        disabled=True,
                        row=next_row,
                    )
                    self.add_item(btn_mpage)

                    btn_mnext = discord.ui.Button(
                        label="選單下頁 ➡️",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page >= self.matches_total_pages - 1),
                        row=next_row,
                    )
                    btn_mnext.callback = self._on_matches_next
                    self.add_item(btn_mnext)
                    next_row += 1

        if self.total_pages > 1:
            btn_prev = discord.ui.Button(
                label="◀️ 上一頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page <= 0),
                row=next_row,
            )
            btn_prev.callback = self._on_prev
            self.add_item(btn_prev)

            btn_next = discord.ui.Button(
                label="下一頁 ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page >= self.total_pages - 1),
                row=next_row,
            )
            btn_next.callback = self._on_next
            self.add_item(btn_next)

    async def _on_cross_season_wealth_trend(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(thinking=True, ephemeral=self.ephemeral)
        try:
            if hasattr(bot, "get_verified_museum_rounds"):
                rounds = await bot.get_verified_museum_rounds()
            else:
                rounds = list(getattr(bot, "museum_rounds", None) or [])
            if not rounds:
                await interaction.followup.send("無法取得歷史博物館賽季清單。", ephemeral=True)
                return
            pname = str(self.user_map.get(self.selected_uid) or "")
            if not pname:
                for _, uid, uname in self.matches:
                    if uid == self.selected_uid and uname:
                        pname = uname
                        break
            embed, file = await build_museum_player_trend_message(
                bot.api,
                rounds,
                self.selected_uid,
                player_name=pname,
            )
            await interaction.followup.send(embed=embed, file=file, ephemeral=self.ephemeral)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("產生玩家跨賽季財富曲線", exc), ephemeral=True)

    async def _render_state(self, interaction: discord.Interaction, tab: str, new_page: int) -> None:
        embed, total_pages = build_museum_player_embed(
            self.round_info,
            self.selected_uid,
            user_map=self.user_map,
            companies=self.companies,
            wealth_data=self.wealth_data,
            player_stocks=self.player_stocks,
            player_wealth=self.player_wealth,
            active_tab=tab,
            page=new_page,
            wealth_fetch_failed=self.wealth_fetch_failed,
            detail_fetch_failed=self.detail_fetch_failed,
        )
        new_view = MuseumPlayerView(
            self.round_info,
            self.matches,
            user_map=self.user_map,
            companies=self.companies,
            wealth_data=self.wealth_data,
            player_stocks=self.player_stocks,
            player_wealth=self.player_wealth,
            selected_uid=self.selected_uid,
            selected_round=self.selected_round,
            active_tab=tab,
            page=max(0, min(new_page, total_pages - 1)),
            total_pages=total_pages,
            matches_page=self.matches_page,
            ephemeral=self.ephemeral,
            wealth_fetch_failed=self.wealth_fetch_failed,
            detail_fetch_failed=self.detail_fetch_failed,
        )
        await interaction.response.edit_message(embed=embed, view=new_view)

    async def _on_overview(self, interaction: discord.Interaction) -> None:
        await self._render_state(interaction, "overview", 0)

    async def _on_stocks(self, interaction: discord.Interaction) -> None:
        await self._render_state(interaction, "stocks", 0)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        await self._render_state(interaction, self.active_tab, max(0, self.page - 1))

    async def _on_next(self, interaction: discord.Interaction) -> None:
        await self._render_state(interaction, self.active_tab, min(self.total_pages - 1, self.page + 1))

    async def _on_current_season(self, interaction: discord.Interaction) -> None:
        """從歷史博物館玩家頁一鍵查詢該玩家於本賽季的即時資料與持股。"""
        await interaction.response.defer(thinking=True, ephemeral=self.ephemeral)
        try:
            embed, err = await build_holdings_embed(bot.api, bot.store, self.selected_uid, limit=10)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢本賽季玩家資料", exc), ephemeral=True)
            return
        if not embed:
            await interaction.followup.send(
                err or f"在本賽季中找不到該玩家（ID: `{self.selected_uid}`）的資料。",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            embed=embed,
            view=HoldingsActionView(self.selected_uid, limit=10, ephemeral=self.ephemeral),
            ephemeral=self.ephemeral,
        )

    async def _on_select(self, interaction: discord.Interaction) -> None:
        picked_key = interaction.data["values"][0]
        picked_rkey, picked_uid = picked_key.split(":", 1)
        picked_rinfo = next(
            (rinfo for rinfo, uid, _ in self.matches if rinfo["round"] == picked_rkey and uid == picked_uid),
            self.round_info,
        )

        await interaction.response.defer()
        try:
            if picked_rkey != self.round_info["round"]:
                async def _fetch_round_users_strict(rk: str) -> dict[str, str]:
                    if hasattr(bot.api, "get_museum_round_users_strict"):
                        umap = await bot.api.get_museum_round_users_strict(rk, use_cache=True)
                    else:
                        umap = await bot.api.get_museum_round_users(rk, use_cache=True)
                    if not isinstance(umap, dict):
                        raise RuntimeError(f"博物館名冊格式異常：{rk}")
                    return umap

                async def _fetch_round_companies_checked(rk: str) -> list[dict]:
                    comps = await bot.api.get_museum_round_companies(rk, use_cache=True)
                    if not isinstance(comps, list):
                        raise RuntimeError(f"博物館公司清單格式異常：{rk}")
                    return comps

                companies, user_map, (wealth_data, wealth_failed), (player_detail, detail_failed) = await asyncio.gather(
                    _fetch_round_companies_checked(picked_rkey),
                    _fetch_round_users_strict(picked_rkey),
                    fetch_museum_wealth_rank_checked(bot.api, picked_rkey),
                    fetch_museum_player_detail_checked(bot.api, picked_rkey, picked_uid),
                )
            else:
                companies, user_map, wealth_data = self.companies, self.user_map, self.wealth_data
                wealth_failed = self.wealth_fetch_failed
                player_detail, detail_failed = await fetch_museum_player_detail_checked(bot.api, picked_rkey, picked_uid)

            player_stocks = player_detail.get("stocks") or []
            player_wealth = player_detail.get("wealth") or {}

            embed, total_pages = build_museum_player_embed(
                picked_rinfo,
                picked_uid,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                active_tab=self.active_tab,
                page=0,
                wealth_fetch_failed=wealth_failed,
                detail_fetch_failed=detail_failed,
            )
            new_view = MuseumPlayerView(
                picked_rinfo,
                self.matches,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                selected_uid=picked_uid,
                selected_round=picked_rkey,
                active_tab=self.active_tab,
                page=0,
                total_pages=total_pages,
                matches_page=self.matches_page,
                ephemeral=self.ephemeral,
                wealth_fetch_failed=wealth_failed,
                detail_fetch_failed=detail_failed,
            )
            await interaction.edit_original_response(embed=embed, view=new_view)
        except Exception:
            rtitle = picked_rinfo.get("title") or picked_rkey
            await interaction.followup.send(
                f"⚠️ 切換至 **{rtitle}** 時讀取賽季公司或玩家名冊失敗，已保留目前畫面，請稍後重試。",
                ephemeral=True,
            )

    async def _on_matches_prev(self, interaction: discord.Interaction) -> None:
        new_view = MuseumPlayerView(
            self.round_info,
            self.matches,
            user_map=self.user_map,
            companies=self.companies,
            wealth_data=self.wealth_data,
            player_stocks=self.player_stocks,
            player_wealth=self.player_wealth,
            selected_uid=self.selected_uid,
            selected_round=self.selected_round,
            active_tab=self.active_tab,
            page=self.page,
            total_pages=self.total_pages,
            matches_page=max(0, self.matches_page - 1),
            ephemeral=self.ephemeral,
            wealth_fetch_failed=self.wealth_fetch_failed,
            detail_fetch_failed=self.detail_fetch_failed,
        )
        await interaction.response.edit_message(view=new_view)

    async def _on_matches_next(self, interaction: discord.Interaction) -> None:
        new_view = MuseumPlayerView(
            self.round_info,
            self.matches,
            user_map=self.user_map,
            companies=self.companies,
            wealth_data=self.wealth_data,
            player_stocks=self.player_stocks,
            player_wealth=self.player_wealth,
            selected_uid=self.selected_uid,
            selected_round=self.selected_round,
            active_tab=self.active_tab,
            page=self.page,
            total_pages=self.total_pages,
            matches_page=min(self.matches_total_pages - 1, self.matches_page + 1),
            ephemeral=self.ephemeral,
            wealth_fetch_failed=self.wealth_fetch_failed,
            detail_fetch_failed=self.detail_fetch_failed,
        )
        await interaction.response.edit_message(view=new_view)

    async def on_timeout(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True


async def museum_player_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """指定賽季時補全該季玩家；留空或選 all 時於已快取的跨賽季名單即時補全（避免超時）。"""
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        overall_deadline = time.monotonic() + 2.2

        def _remaining(cap: float) -> float:
            return max(0.0, min(cap, overall_deadline - time.monotonic()))

        if hasattr(bot, "get_verified_museum_rounds"):
            rounds_timeout = _remaining(0.8)
            if rounds_timeout <= 0.05:
                return []
            rounds = await bot.get_verified_museum_rounds(timeout=rounds_timeout)
        else:
            rounds = list(getattr(bot, "museum_rounds", None) or [])
        if not rounds:
            return []
        ns_round = getattr(interaction.namespace, "round", None)
        r_raw = str(ns_round).strip().lower() if ns_round else ""
        specific = _resolve_museum_round(rounds, r_raw)

        if specific:
            spec_timeout = _remaining(1.2)
            if spec_timeout <= 0.05:
                return []
            user_map = await asyncio.wait_for(
                bot.api.get_museum_round_users(specific["round"], use_cache=True),
                timeout=spec_timeout,
            )
            if not user_map:
                return []
            kw_s = current.strip()
            if not kw_s:
                matches = list(user_map.items())[:25]
            else:
                hits_s = [
                    (_score_museum_player_match(uid, uname, kw_s, allow_fuzzy=False), uid, uname)
                    for uid, uname in user_map.items()
                ]
                hits_s = [h for h in hits_s if h[0] > 0]
                hits_s.sort(key=lambda x: x[0], reverse=True)
                matches = [(uid, uname) for _, uid, uname in hits_s[:25]]
            return [
                app_commands.Choice(
                    name=truncate_label(f"{uname} ({uid})", 100),
                    value=uid,
                )
                for uid, uname in matches[:25]
            ]

        # 跨賽季即時補全：先掃描零 I/O 的記憶體快取並依 uid 去重；因各期 user-data.js 皆含全站帳號，磁碟回退最多讀 1 期即可
        kw = current.strip().lower()

        scan_timeout = _remaining(1.2)
        if scan_timeout <= 0.05:
            return []
        scan_deadline = min(time.monotonic() + 0.85, overall_deadline - 0.15)

        def _scan_player_caches_sync() -> tuple[list[tuple[float, int, dict, str, str]], bool]:
            deadline = scan_deadline
            best_by_uid: dict[str, tuple[float, int, dict, str, str]] = {}
            exact_uids: set[str] = set()
            any_loaded = False
            total_r = len(rounds)
            ram_rounds: list[tuple[int, dict, dict]] = []
            disk_rounds: list[tuple[int, dict, str]] = []
            for idx_r, rinfo in enumerate(rounds):
                key = f"museum:users:v2:{rinfo['round']}"
                umap = bot.api._get_cached(key)
                if umap:
                    ram_rounds.append((idx_r, rinfo, umap))
                else:
                    disk_rounds.append((idx_r, rinfo, key))

            def _scan_one(idx_r: int, rinfo: dict, umap: dict) -> None:
                nonlocal any_loaded
                any_loaded = True
                rec = total_r - idx_r
                for idx_u, (uid, uname) in enumerate(umap.items()):
                    if (idx_u & 255) == 0 and time.monotonic() >= deadline:
                        break
                    prev = best_by_uid.get(uid)
                    if not kw:
                        if prev is None or rec > prev[1]:
                            best_by_uid[uid] = (1.0, rec, rinfo, uid, uname)
                        if len(best_by_uid) >= 25:
                            break
                        continue
                    if prev is not None and prev[0] >= 100.0 and rec <= prev[1]:
                        continue
                    sc = _score_museum_player_match(uid, uname, kw, allow_fuzzy=False)
                    if sc > 0:
                        if prev is None or (sc, rec) > (prev[0], prev[1]):
                            best_by_uid[uid] = (sc, rec, rinfo, uid, uname)
                        if sc >= 100.0:
                            exact_uids.add(uid)
                            if len(exact_uids) >= 25:
                                break

            for idx_r, rinfo, umap in ram_rounds:
                if time.monotonic() >= deadline:
                    break
                _scan_one(idx_r, rinfo, umap)
                if (not kw and len(best_by_uid) >= 25) or (kw and len(exact_uids) >= 25):
                    return list(best_by_uid.values()), any_loaded

            if (not any_loaded or (not kw and len(best_by_uid) < 25) or (kw and len(exact_uids) < 25)) and time.monotonic() < deadline:
                for idx_r, rinfo, key in disk_rounds:
                    if time.monotonic() >= deadline:
                        break
                    umap = bot.api._read_museum_disk_sync(key)
                    if not umap:
                        continue
                    _scan_one(idx_r, rinfo, umap)
                    if (not kw and len(best_by_uid) >= 25) or (kw and len(exact_uids) >= 25):
                        break
            return list(best_by_uid.values()), any_loaded

        async def _scan_player_ram_only() -> tuple[list[tuple[float, int, dict, str, str]], bool]:
            best_by_uid: dict[str, tuple[float, int, dict, str, str]] = {}
            exact_uids: set[str] = set()
            loaded_r = False
            total_r = len(rounds)
            ram_deadline = min(
                time.monotonic() + _MUSEUM_AC_RAM_FALLBACK_BUDGET_SEC,
                overall_deadline - 0.15,
            )
            scanned = 0
            for idx_r, rinfo in enumerate(rounds):
                if time.monotonic() >= ram_deadline or scanned >= _MUSEUM_AC_RAM_FALLBACK_PLAYER_MAX_ITEMS:
                    break
                umap = bot.api._get_cached(f"museum:users:v2:{rinfo['round']}")
                if not umap:
                    continue
                loaded_r = True
                rec = total_r - idx_r
                for uid, uname in umap.items():
                    scanned += 1
                    if scanned > _MUSEUM_AC_RAM_FALLBACK_PLAYER_MAX_ITEMS:
                        return list(best_by_uid.values()), loaded_r
                    if scanned % _MUSEUM_AC_RAM_FALLBACK_YIELD_EVERY == 0:
                        if time.monotonic() >= ram_deadline:
                            return list(best_by_uid.values()), loaded_r
                        await asyncio.sleep(0)
                        if time.monotonic() >= ram_deadline:
                            return list(best_by_uid.values()), loaded_r
                    prev = best_by_uid.get(uid)
                    if not kw:
                        if prev is None or rec > prev[1]:
                            best_by_uid[uid] = (1.0, rec, rinfo, uid, uname)
                        if len(best_by_uid) >= 25:
                            return list(best_by_uid.values()), loaded_r
                        continue
                    if prev is not None and prev[0] >= 100.0 and rec <= prev[1]:
                        continue
                    sc = _score_museum_player_match(uid, uname, kw, allow_fuzzy=False)
                    if sc > 0:
                        if prev is None or (sc, rec) > (prev[0], prev[1]):
                            best_by_uid[uid] = (sc, rec, rinfo, uid, uname)
                        if sc >= 100.0:
                            exact_uids.add(uid)
                            if len(exact_uids) >= 25:
                                return list(best_by_uid.values()), loaded_r
            return list(best_by_uid.values()), loaded_r

        if not _try_acquire_museum_ac_slot():
            scored, any_loaded = await _scan_player_ram_only()
        else:
            slot = _MuseumAcScanSlot()

            def _run_pl_scan() -> tuple[list[tuple[float, int, dict, str, str]], bool]:
                if not slot.try_begin():
                    return [], False
                try:
                    return _scan_player_caches_sync()
                finally:
                    slot.release_from_worker()

            try:
                loop = asyncio.get_running_loop()
                fut = loop.run_in_executor(_MUSEUM_AC_EXECUTOR, _run_pl_scan)
                fut.add_done_callback(slot.release_if_not_started)
                scored, any_loaded = await asyncio.wait_for(fut, timeout=scan_timeout)
            except asyncio.CancelledError:
                slot.release_if_not_started()
                raise
            except Exception:
                slot.release_if_not_started()
                return []

        if not any_loaded:
            fallback_timeout = _remaining(1.0)
            if fallback_timeout <= 0.15:
                return []
            latest_u = await asyncio.wait_for(
                bot.api.get_museum_round_users(rounds[0]["round"], use_cache=True),
                timeout=fallback_timeout,
            )
            if latest_u:
                for uid, uname in latest_u.items():
                    if not kw:
                        scored.append((1.0, 1, rounds[0], uid, uname))
                        if len(scored) >= 25:
                            break
                        continue
                    sc = _score_museum_player_match(uid, uname, kw, allow_fuzzy=False)
                    if sc > 0:
                        scored.append((sc, 1, rounds[0], uid, uname))

        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [
            app_commands.Choice(
                name=truncate_label(f"[{rinfo['round']}] {uname} ({uid})", 100),
                value=f"{MUSEUM_BASE_URL}/{rinfo['round']}/accountInfo/{uid}"[:100],
            )
            for _, _, rinfo, uid, uname in scored[:25]
        ]
    except Exception:
        return []
