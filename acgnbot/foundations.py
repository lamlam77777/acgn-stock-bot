from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import discord
from discord import app_commands

from acgnbot.config import FOUNDATION_EXPIRE_SECONDS, SPECIAL_ACCOUNT_LABELS
from acgnbot.formatting import (
    _ejson_unix_sec,
    _format_discord_markdown,
    _moegirl_search_link,
    _set_timed_footer,
    fmt_num,
    format_user_display,
    is_special_account_id,
    truncate_label,
)
from acgnbot.fuzzy import _score_museum_company_match
from ddp_client import BASE_URL

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


def build_foundation_preview_embed(foundation: dict, founder_name: str) -> discord.Embed:
    """建立進行中新創計畫的即時預覽 Embed。"""
    fid = str(foundation.get("_id") or "")
    cname = foundation.get("companyName") or fid
    f_uid = str(foundation.get("founder") or "")
    founder_disp = f"[{founder_name}]({BASE_URL}/accountInfo/{f_uid})" if f_uid else founder_name
    invest_list = foundation.get("invest") or []
    total_invest = sum(int(i.get("amount") or 0) for i in invest_list)
    tags = ", ".join(foundation.get("tags") or []) or "無"
    desc = _format_discord_markdown(
        foundation.get("description") or "",
        max_len=300,
        empty_text="無簡介",
    )
    created_sec = _ejson_unix_sec(foundation.get("createdAt"))
    created_txt = f"<t:{created_sec}:d> <t:{created_sec}:T>（<t:{created_sec}:R>）" if created_sec else "未知"
    end_ts = (created_sec + FOUNDATION_EXPIRE_SECONDS) if created_sec else None

    embed = discord.Embed(
        title=f"🌱 新創計畫｜{cname}",
        url=f"{BASE_URL}/foundation/view/{fid}",
        description=desc or "無簡介",
        color=discord.Color.brand_green(),
    )
    thumb_url = foundation.get("pictureSmall") or foundation.get("pictureBig")
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)
    embed.add_field(name="創立人", value=founder_disp, inline=True)
    embed.add_field(name="投資人數", value=f"`{len(invest_list)}` 人", inline=True)
    embed.add_field(name="目前募資金額", value=f"`${fmt_num(total_invest)}`", inline=True)
    embed.add_field(name="標籤", value=truncate_label(tags, 200), inline=False)
    embed.add_field(name="發起時間", value=created_txt, inline=True)
    if end_ts:
        embed.add_field(
            name="預計截止（12 小時）",
            value=f"<t:{end_ts}:d> <t:{end_ts}:T>（<t:{end_ts}:R>）",
            inline=True,
        )
    moegirl_txt = _moegirl_search_link(cname)
    if moegirl_txt:
        embed.add_field(name="📚 外部百科", value=moegirl_txt, inline=False)
    _set_timed_footer(embed, f"Foundation ID: {fid}")
    return embed


async def _resolve_foundation_user_names(uids: set[str]) -> dict[str, str]:
    """批次解析新創相關玩家名稱（優先本地名冊 0ms，查無才補查 HTTP）。"""
    clean_uids = {u for u in uids if u and u != "!none" and not is_special_account_id(u)}
    result: dict[str, str] = {}
    if not clean_uids:
        return result

    missing: list[str] = []
    try:
        found_names = await bot._run_db(bot.store.get_saved_user_names, clean_uids)
        for u in clean_uids:
            if u in found_names:
                result[u] = found_names[u]
            else:
                missing.append(u)
    except Exception:
        missing = list(clean_uids)

    if missing:
        async def _fetch_one(uid: str) -> tuple[str, str | None]:
            try:
                info = await asyncio.wait_for(bot.api.get_user_info_http(uid), timeout=2.0)
                name = (info or {}).get("name")
                if name:
                    await bot._run_db(bot.store.upsert_user, user_id=uid, name=str(name))
                return uid, str(name) if name else None
            except Exception:
                return uid, None

        fetched = await asyncio.gather(*(_fetch_one(u) for u in missing[:15]))
        for uid, name in fetched:
            if name:
                result[uid] = name
    return result


def _format_foundation_user_link(uid_raw: str | None, name_map: dict[str, str]) -> str:
    uid = str(uid_raw or "").strip()
    if not uid or uid == "!none":
        return "無"
    if uid in SPECIAL_ACCOUNT_LABELS:
        return SPECIAL_ACCOUNT_LABELS[uid]
    if uid.startswith("!"):
        return f"⚙️ [系統:{uid[1:]}]"
    disp = format_user_display(
        uid,
        name_map.get(uid),
        fsc_member_ids=bot.fsc_member_ids,
        user_roles_map=bot.user_roles_map,
    )
    return f"[{disp}]({BASE_URL}/accountInfo/{uid})"


async def build_foundation_detail_embed(foundation: dict) -> discord.Embed:
    """建立單一新創計畫的完整詳情 Embed（角色簡介、大圖、募資進度、前 10 大投資人、截止時間與標籤）。"""
    fid = str(foundation.get("_id") or "")
    cname = str(foundation.get("companyName") or fid)
    url = f"{BASE_URL}/foundation/view/{fid}"

    invest_list = [i for i in (foundation.get("invest") or []) if isinstance(i, dict)]
    invest_sorted = sorted(invest_list, key=lambda i: int(i.get("amount") or 0), reverse=True)
    total_invest = sum(int(i.get("amount") or 0) for i in invest_list)

    uids: set[str] = set()
    if foundation.get("founder"):
        uids.add(str(foundation["founder"]))
    if foundation.get("manager"):
        uids.add(str(foundation["manager"]))
    for inv in invest_sorted[:10]:
        if inv.get("userId"):
            uids.add(str(inv["userId"]))
    name_map = await _resolve_foundation_user_names(uids)

    desc = _format_discord_markdown(
        foundation.get("description") or "",
        max_len=3200,
        empty_text="（此新創計畫尚未填寫角色簡介）",
    )

    embed = discord.Embed(
        title=f"🌱 新創詳情｜{cname}",
        url=url,
        description=desc,
        color=discord.Color.brand_green(),
    )

    pic_big = str(foundation.get("pictureBig") or "").strip()
    pic_small = str(foundation.get("pictureSmall") or "").strip()
    if pic_big:
        embed.set_image(url=pic_big)
    elif pic_small:
        embed.set_image(url=pic_small)

    founder_txt = _format_foundation_user_link(foundation.get("founder"), name_map)
    mgr_raw = foundation.get("manager")
    mgr_txt = _format_foundation_user_link(mgr_raw, name_map) if mgr_raw else "暫定創立人"

    embed.add_field(name="🌱 創立人", value=founder_txt, inline=True)
    embed.add_field(name="📋 經理人", value=mgr_txt, inline=True)
    embed.add_field(
        name="💰 目前募資",
        value=f"**`${fmt_num(total_invest)}`**（`{len(invest_list)}` 人）",
        inline=True,
    )

    created_sec = _ejson_unix_sec(foundation.get("createdAt"))
    end_ts = await bot.schedule_foundation_end_check_async(foundation)
    if created_sec:
        embed.add_field(
            name="發起時間",
            value=f"<t:{created_sec}:d> <t:{created_sec}:T>（<t:{created_sec}:R>）",
            inline=True,
        )
    if end_ts:
        embed.add_field(
            name="預計截止（12 小時）",
            value=f"<t:{end_ts}:d> <t:{end_ts}:T>（<t:{end_ts}:R>）",
            inline=True,
        )

    if invest_sorted:
        inv_lines: list[str] = []
        for idx, inv in enumerate(invest_sorted[:10], start=1):
            u_link = _format_foundation_user_link(inv.get("userId"), name_map)
            amt = int(inv.get("amount") or 0)
            pct = (amt / total_invest * 100.0) if total_invest > 0 else 0.0
            inv_lines.append(f"{idx}. {u_link} — `${fmt_num(amt)}`（`{pct:.1f}%`）")
        if len(invest_sorted) > 10:
            inv_lines.append(f"…其餘尚有 `{len(invest_sorted) - 10}` 位投資人")
        embed.add_field(
            name=f"👥 投資人排行（前 {min(10, len(invest_sorted))} 名）",
            value="\n".join(inv_lines),
            inline=False,
        )

    tags = foundation.get("tags") or []
    if tags:
        embed.add_field(
            name="🏷️ 標籤",
            value=truncate_label("、".join(str(t) for t in tags), 900),
            inline=False,
        )

    moegirl_txt = _moegirl_search_link(cname)
    if moegirl_txt:
        embed.add_field(name="📚 外部百科", value=moegirl_txt, inline=False)

    _set_timed_footer(embed, f"Foundation ID: {fid}")
    return embed


async def _build_foundations_list_embed(items: list[dict], founder_map: dict[str, str]) -> discord.Embed:
    lines = []
    for idx, f in enumerate(items[:15], start=1):
        fid = str(f.get("_id") or "")
        cname = f.get("companyName") or fid
        founder = founder_map.get(str(f.get("founder") or ""), "未知")
        invest_list = f.get("invest") or []
        total_invest = sum(int(i.get("amount") or 0) for i in invest_list)
        end_ts = await bot.schedule_foundation_end_check_async(f)
        end_txt = f"｜截止 <t:{end_ts}:R>" if end_ts else ""
        lines.append(
            f"{idx}. [{cname}]({BASE_URL}/foundation/view/{fid})｜"
            f"創立人：{founder}｜`{len(invest_list)}` 人／`${fmt_num(total_invest)}`{end_txt}"
        )

    embed = discord.Embed(
        title=f"🌱 目前進行中的新創計畫（共 {len(items)} 筆）",
        url=f"{BASE_URL}/foundation/list",
        description="\n".join(lines),
        color=discord.Color.brand_green(),
    )
    _set_timed_footer(embed, "可從下方選單選取新創查看完整詳情與投資人排行")
    return embed


class FoundationBrowserView(discord.ui.View):
    """新創計畫清單與單一新創詳情互動切換面板。"""

    def __init__(
        self,
        items: list[dict],
        founder_map: dict[str, str],
        selected_fid: str | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.items = items
        self.founder_map = founder_map
        self.selected_fid = selected_fid

        options: list[discord.SelectOption] = []
        for f in items[:25]:
            fid = str(f.get("_id") or "")
            if not fid:
                continue
            cname = str(f.get("companyName") or fid)
            invest_list = f.get("invest") or []
            total_invest = sum(int(i.get("amount") or 0) for i in invest_list)
            options.append(
                discord.SelectOption(
                    label=truncate_label(cname, 100),
                    value=fid,
                    description=truncate_label(f"{len(invest_list)} 人投資｜${fmt_num(total_invest)}", 100),
                    default=(fid == selected_fid),
                )
            )

        if options:
            select = discord.ui.Select(
                placeholder="點此選取新創計畫查看完整簡介與投資人明細…",
                min_values=1,
                max_values=1,
                options=options,
                row=0,
            )
            select.callback = self._on_select
            self.add_item(select)

        if selected_fid is not None:
            back_btn = discord.ui.Button(
                label="⬅️ 返回新創清單",
                style=discord.ButtonStyle.secondary,
                row=1,
            )
            back_btn.callback = self._on_back
            self.add_item(back_btn)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        fid = interaction.data["values"][0]
        await interaction.response.defer()
        target = next((f for f in self.items if str(f.get("_id") or "") == fid), None)
        if not target:
            await interaction.followup.send("找不到該新創計畫（可能已結算結束）。", ephemeral=True)
            return
        embed = await build_foundation_detail_embed(target)
        view = FoundationBrowserView(self.items, self.founder_map, selected_fid=fid)
        await interaction.edit_original_response(embed=embed, view=view)

    async def _on_back(self, interaction: discord.Interaction) -> None:
        embed = await _build_foundations_list_embed(self.items, self.founder_map)
        view = FoundationBrowserView(self.items, self.founder_map, selected_fid=None)
        await interaction.response.edit_message(embed=embed, view=view)


async def foundation_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    docs = list(bot.realtime.docs["foundations"].values())
    if not docs:
        try:
            docs = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=True)
        except Exception:
            docs = []
    kw = current.strip()
    if not kw:
        matched = sorted(
            docs,
            key=lambda f: sum(int(i.get("amount") or 0) for i in (f.get("invest") or [])),
            reverse=True,
        )
    else:
        scored = []
        for f in docs:
            sc = _score_museum_company_match(f, kw)
            if sc > 0:
                total_inv = sum(int(i.get("amount") or 0) for i in (f.get("invest") or []))
                scored.append((sc, total_inv, f))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        matched = [item[2] for item in scored]
    choices: list[app_commands.Choice[str]] = []
    for f in matched[:25]:
        fid = str(f.get("_id") or "")
        cname = str(f.get("companyName") or fid)
        invest_list = f.get("invest") or []
        total_invest = sum(int(i.get("amount") or 0) for i in invest_list)
        label = truncate_label(f"{cname} ({len(invest_list)}人 / ${fmt_num(total_invest)})", 100)
        choices.append(app_commands.Choice(name=label, value=fid))
    return choices
