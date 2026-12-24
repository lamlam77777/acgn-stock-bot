from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Iterable, cast

import discord
from discord import app_commands

from acgnbot.config import (
    FOUNDATION_AUTO_FOLLOW_LABEL,
    FOUNDATION_AUTO_FOLLOW_ORDER,
    FOUNDATION_AUTO_FOLLOW_SHORT,
    FOUNDATION_EXPIRE_SECONDS,
    FOUNDATION_NEED_USERS,
    SPECIAL_ACCOUNT_LABELS,
    SUB_QUOTA_TYPE_LABELS,
)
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
from storage import SubQuotaExceededError, normalize_foundation_auto_follow_types

if TYPE_CHECKING:
    from bot import ACGNStockBot

log = logging.getLogger("acgn-stock-bot")
bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


def _escape_foundation_md(text: str) -> str:
    """跳脫文字中的 Markdown 連結括號與反斜線，避免 Embed 內遭注入可點擊連結。"""
    return str(text).replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _format_foundation_threshold_status(investor_count: int, *, plain: bool = False) -> str:
    """格式化新創創立門檻達標進度（預設門檻 FOUNDATION_NEED_USERS = 5 人）。"""
    cnt = max(0, int(investor_count))
    need = max(1, int(FOUNDATION_NEED_USERS))
    if cnt >= need:
        return "已達門檻" if plain else "✅ 已達創立門檻"
    rem = need - cnt
    return f"還差 {rem} 位達標" if plain else f"還差 `{rem}` 位達標"


def _join_foundation_lines_within_limit(
    lines: list[str],
    *,
    total_count: int,
    overflow_fmt: str = "…其餘尚有 `{rem}` 位投資人",
    max_chars: int = 1000,
) -> str:
    """依 Discord Embed 欄位 1024 字元上限組裝多行內容，超出時自動收斂並附註剩餘人數。"""
    kept: list[str] = []
    used = 0
    for idx, line in enumerate(lines):
        rem_after = max(0, total_count - (idx + 1))
        tail = overflow_fmt.format(rem=rem_after) if rem_after > 0 else ""
        reserve = (len(tail) + 1) if tail else 0
        sep = 1 if kept else 0
        if kept and (used + sep + len(line) + reserve > max_chars):
            break
        if not kept and (len(line) + reserve > max_chars):
            kept.append(line[: max(1, max_chars - reserve - 1)] + "…")
            used = len(kept[0])
            break
        kept.append(line)
        used += sep + len(line)
    remaining = max(0, total_count - len(kept))
    if remaining > 0:
        kept.append(overflow_fmt.format(rem=remaining))
    return "\n".join(kept)


def format_auto_follow_summary(
    auto_follow_types: Iterable[str] | None,
    *,
    short: bool = False,
) -> str:
    """格式化新創上市後自動轉追蹤的項目清單。"""
    norm = normalize_foundation_auto_follow_types(auto_follow_types)
    if not norm:
        return "不自動轉追蹤"
    if short:
        return "／".join(FOUNDATION_AUTO_FOLLOW_SHORT.get(ft, ft) for ft in norm)
    return "、".join(FOUNDATION_AUTO_FOLLOW_LABEL.get(ft, ft) for ft in norm)


def summarize_foundation_investors(
    invest_list: list[dict] | None,
) -> tuple[list[tuple[str, int]], int, int]:
    """依唯一 userId 合併新創投資紀錄，回傳 (依金額降序的 (userId, amount) 清單, 唯一投資人數, 募資總額)。"""
    totals: dict[str, int] = {}
    anon_amount = 0
    for item in invest_list or []:
        if not isinstance(item, dict):
            continue
        amt = int(item.get("amount") or 0)
        uid = str(item.get("userId") or "").strip()
        if not uid:
            if amt > 0:
                anon_amount += amt
            continue
        totals[uid] = totals.get(uid, 0) + amt

    ranked = sorted(
        ((uid, amt) for uid, amt in totals.items() if amt > 0),
        key=lambda kv: (-kv[1], kv[0]),
    )
    total_invest = sum(amt for _, amt in ranked) + anon_amount
    return ranked, len(ranked), total_invest


def diff_foundation_investments(
    old_invest: list[dict] | None,
    new_invest: list[dict] | None,
) -> list[dict]:
    """比對新創 invest 陣列前後快照，回傳所有新增或加碼投資的異動明細（依加碼金額降序）。"""
    old_map: dict[str, int] = {}
    for item in old_invest or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("userId") or "").strip()
        if not uid:
            continue
        old_map[uid] = old_map.get(uid, 0) + int(item.get("amount") or 0)

    new_map: dict[str, int] = {}
    for item in new_invest or []:
        if not isinstance(item, dict):
            continue
        uid = str(item.get("userId") or "").strip()
        if not uid:
            continue
        new_map[uid] = new_map.get(uid, 0) + int(item.get("amount") or 0)

    changes: list[dict] = []
    for uid, new_amt in new_map.items():
        old_amt = old_map.get(uid, 0)
        delta = new_amt - old_amt
        if delta > 0:
            changes.append(
                {
                    "userId": uid,
                    "delta": delta,
                    "old_amount": old_amt,
                    "new_amount": new_amt,
                    "is_new_investor": old_amt == 0,
                }
            )
    changes.sort(key=lambda c: (-int(c["delta"]), str(c["userId"])))
    return changes


def build_foundation_invest_alert_embed(
    foundation: dict,
    changes: list[dict],
    name_map: dict[str, str],
    end_ts: int | None = None,
) -> discord.Embed:
    """建立新創投資即時異動通知 Embed。"""
    fid = str(foundation.get("_id") or "")
    cname = str(foundation.get("companyName") or fid)
    invest_list = [i for i in (foundation.get("invest") or []) if isinstance(i, dict)]
    _, investor_count, total_invest = summarize_foundation_investors(invest_list)
    threshold_txt = _format_foundation_threshold_status(investor_count)

    embed = discord.Embed(
        title=f"💰 [新創投資異動] {cname}",
        url=f"{BASE_URL}/foundation/view/{fid}",
        color=discord.Color.gold() if investor_count >= FOUNDATION_NEED_USERS else discord.Color.brand_green(),
    )
    thumb_url = foundation.get("pictureSmall") or foundation.get("pictureBig")
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)

    lines: list[str] = []
    for ch in changes[:10]:
        u_link = _format_foundation_user_link(ch.get("userId"), name_map)
        delta = int(ch.get("delta") or 0)
        new_amt = int(ch.get("new_amount") or 0)
        if ch.get("is_new_investor"):
            lines.append(f"🆕 {u_link} 新投資 **`+${fmt_num(delta)}`**（累計 `${fmt_num(new_amt)}`）")
        else:
            lines.append(f"➕ {u_link} 加碼 **`+${fmt_num(delta)}`**（累計 `${fmt_num(new_amt)}`）")
    if lines:
        embed.add_field(
            name=f"📥 本次投資異動（{len(changes)} 筆）",
            value=_join_foundation_lines_within_limit(
                lines,
                total_count=len(changes),
                overflow_fmt="…另有 `{rem}` 筆投資異動",
                max_chars=1000,
            ),
            inline=False,
        )

    embed.add_field(
        name="👥 投資人數進度",
        value=f"`{investor_count}` / `{FOUNDATION_NEED_USERS}` 人（{threshold_txt}）",
        inline=True,
    )
    embed.add_field(
        name="💰 目前募資總額",
        value=f"**`${fmt_num(total_invest)}`**",
        inline=True,
    )
    if end_ts:
        embed.add_field(
            name="⏳ 預計截止",
            value=f"<t:{end_ts}:R>（<t:{end_ts}:T>）",
            inline=True,
        )
    _set_timed_footer(embed, f"Foundation ID: {fid}｜上市後將依設定自動轉追蹤")
    return embed


def build_foundation_preview_embed(foundation: dict, founder_name: str) -> discord.Embed:
    """建立進行中新創計畫的即時預覽 Embed。"""
    fid = str(foundation.get("_id") or "")
    cname = foundation.get("companyName") or fid
    f_uid = str(foundation.get("founder") or "")
    safe_founder = _escape_foundation_md(founder_name)
    founder_disp = f"[{safe_founder}]({BASE_URL}/accountInfo/{f_uid})" if f_uid else safe_founder
    invest_list = foundation.get("invest") or []
    _, investor_count, total_invest = summarize_foundation_investors(invest_list)
    threshold_txt = _format_foundation_threshold_status(investor_count)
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
    embed.add_field(
        name="投資人數",
        value=f"`{investor_count}` 人（{threshold_txt}）",
        inline=True,
    )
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
        fsc_member_ids=bot.fsc_member_ids if bot is not None else None,
        user_roles_map=bot.user_roles_map if bot is not None else None,
        custom_display_names=getattr(bot, "bound_display_names", None) if bot is not None else None,
    )
    safe_disp = _escape_foundation_md(disp)
    return f"[{safe_disp}]({BASE_URL}/accountInfo/{uid})"


async def build_foundation_detail_embed(foundation: dict) -> discord.Embed:
    """建立單一新創計畫的完整詳情 Embed（角色簡介、大圖、募資與達標進度、前 10 大投資人、截止時間與標籤）。"""
    fid = str(foundation.get("_id") or "")
    cname = str(foundation.get("companyName") or fid)
    url = f"{BASE_URL}/foundation/view/{fid}"

    invest_list = [i for i in (foundation.get("invest") or []) if isinstance(i, dict)]
    ranked_investors, investor_count, total_invest = summarize_foundation_investors(invest_list)
    threshold_txt = _format_foundation_threshold_status(investor_count)

    uids: set[str] = set()
    if foundation.get("founder"):
        uids.add(str(foundation["founder"]))
    if foundation.get("manager"):
        uids.add(str(foundation["manager"]))
    for inv_uid, _ in ranked_investors[:10]:
        uids.add(inv_uid)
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
        name="💰 目前募資與達標進度",
        value=f"**`${fmt_num(total_invest)}`**（`{investor_count}` 人｜{threshold_txt}）",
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

    if ranked_investors:
        inv_lines: list[str] = []
        for idx, (inv_uid, amt) in enumerate(ranked_investors[:10], start=1):
            u_link = _format_foundation_user_link(inv_uid, name_map)
            pct = (amt / total_invest * 100.0) if total_invest > 0 else 0.0
            inv_lines.append(f"{idx}. {u_link} — `${fmt_num(amt)}`（`{pct:.1f}%`）")
        embed.add_field(
            name=f"👥 投資人排行（前 {min(10, len(ranked_investors))} 名）",
            value=_join_foundation_lines_within_limit(
                inv_lines,
                total_count=len(ranked_investors),
                overflow_fmt="…其餘尚有 `{rem}` 位投資人",
                max_chars=1000,
            ),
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
        cname = str(f.get("companyName") or fid)
        safe_cname = _escape_foundation_md(cname)
        founder = _escape_foundation_md(founder_map.get(str(f.get("founder") or ""), "未知"))
        invest_list = f.get("invest") or []
        _, investor_count, total_invest = summarize_foundation_investors(invest_list)
        status_txt = _format_foundation_threshold_status(investor_count)
        end_ts = await bot.schedule_foundation_end_check_async(f)
        end_txt = f"｜截止 <t:{end_ts}:R>" if end_ts else ""
        lines.append(
            f"{idx}. [{safe_cname}]({BASE_URL}/foundation/view/{fid})｜"
            f"創立人：{founder}｜`{investor_count}` 人（{status_txt}）／`${fmt_num(total_invest)}`{end_txt}"
        )

    embed = discord.Embed(
        title=f"🌱 目前進行中的新創計畫（共 {len(items)} 筆）",
        url=f"{BASE_URL}/foundation/list",
        description="\n".join(lines),
        color=discord.Color.brand_green(),
    )
    _set_timed_footer(
        embed,
        f"創立門檻：{FOUNDATION_NEED_USERS} 人｜可從下方選單檢視詳情並一鍵追蹤投資",
    )
    return embed


def _get_cached_active_foundation(fid: str) -> dict | None:
    """從 DDP 即時快取讀取進行中的新創文件（0ms，不發起網路請求）。"""
    if bot is None:
        return None
    realtime = getattr(bot, "realtime", None)
    docs = getattr(realtime, "docs", None) if realtime is not None else None
    foundations = docs.get("foundations") if isinstance(docs, dict) else None
    if isinstance(foundations, dict):
        doc = foundations.get(fid)
        if isinstance(doc, dict):
            return doc
    return None


async def _resolve_active_foundation(fid: str) -> dict | None:
    """重新驗證指定新創是否仍在進行中（優先讀即時快取，未命中則即時查詢官方清單）。"""
    cached = _get_cached_active_foundation(fid)
    if cached is not None:
        return cached
    if bot is None or getattr(bot, "api", None) is None:
        return None
    try:
        try:
            items = await bot.api.get_all_foundations(keyword="", use_cache=False)
        except AttributeError:
            items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
    except Exception:
        return None
    if not isinstance(items, list):
        return None
    for item in items:
        if isinstance(item, dict) and str(item.get("_id") or "") == fid:
            return item
    return None


class FoundationInvestSetupView(discord.ui.View):
    """設定單一新創投資即時追蹤與上市後自動轉追蹤項目的個人互動面板。"""

    def __init__(
        self,
        *,
        channel_id: int,
        owner_id: int,
        foundation_id: str,
        company_name: str,
        foundation: dict | None = None,
        current_auto_follow: Iterable[str] = (),
        is_existing: bool = False,
    ) -> None:
        super().__init__(timeout=180)
        self.channel_id = int(channel_id)
        self.owner_id = int(owner_id)
        self.foundation_id = str(foundation_id)
        self.company_name = str(company_name or foundation_id)
        self.foundation = dict(foundation) if isinstance(foundation, dict) else None
        self.selected_types: tuple[str, ...] = normalize_foundation_auto_follow_types(current_auto_follow)
        self.is_existing = bool(is_existing)

        desc_map = {
            "price": "上市後自動開啟股價變動通知",
            "order": "上市後自動開啟買單與賣單即時追蹤",
            "trade": "上市後自動開啟即時成交追蹤（全部成交）",
            "vip": "上市後自動開啟單一公司 VIP（Lv.5／升級）監察",
        }
        options = [
            discord.SelectOption(
                label=FOUNDATION_AUTO_FOLLOW_LABEL[ft],
                value=ft,
                description=desc_map[ft],
                default=(ft in self.selected_types),
            )
            for ft in FOUNDATION_AUTO_FOLLOW_ORDER
        ]
        select = discord.ui.Select(
            placeholder="選填：勾選上市後自動轉追蹤項目（可全不選或複選）…",
            min_values=0,
            max_values=len(options),
            options=options,
            row=0,
        )
        select.callback = self._on_select
        self.add_item(select)

        confirm_btn = discord.ui.Button(
            label="✅ 確認更新追蹤設定" if self.is_existing else "✅ 確認訂閱投資追蹤",
            style=discord.ButtonStyle.success,
            row=1,
        )
        confirm_btn.callback = self._on_confirm
        self.add_item(confirm_btn)

        if self.is_existing:
            remove_btn = discord.ui.Button(
                label="🗑️ 取消此新創追蹤",
                style=discord.ButtonStyle.danger,
                row=1,
            )
            remove_btn.callback = self._on_remove
            self.add_item(remove_btn)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("此設定選單僅限操作者本人使用。", ephemeral=True)
            return
        values = interaction.data.get("values") or []  # type: ignore[union-attr]
        self.selected_types = normalize_foundation_auto_follow_types(values)
        await interaction.response.defer()

    async def _on_confirm(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("此設定選單僅限操作者本人使用。", ephemeral=True)
            return
        if bot.is_blacklisted(interaction.user.id):
            await interaction.response.send_message("⛔ 你目前位於黑名單中，無法設定推播訂閱。", ephemeral=True)
            return

        deferred = False
        lock = bot._get_foundation_invest_lock(self.foundation_id)
        if lock.locked() or _get_cached_active_foundation(self.foundation_id) is None:
            await interaction.response.defer()
            deferred = True

        async with lock:
            settled_ids = getattr(bot, "_settled_foundation_ids", set())
            if self.foundation_id in settled_ids:
                fdoc = None
            else:
                fdoc = _get_cached_active_foundation(self.foundation_id)
                if fdoc is None:
                    if not deferred:
                        await interaction.response.defer()
                        deferred = True
                    fdoc = await _resolve_active_foundation(self.foundation_id)

            if not isinstance(fdoc, dict):
                stale_msg = f"⚠️ **{self.company_name}** 已結算或下架，無法建立或更新新創投資追蹤。"
                if deferred:
                    await interaction.edit_original_response(content=stale_msg, embed=None, view=None)
                else:
                    await interaction.response.edit_message(content=stale_msg, embed=None, view=None)
                return

            cname_final = str(fdoc.get("companyName") or self.company_name or self.foundation_id)
            self.company_name = cname_final
            self.foundation = dict(fdoc)
            invest_snap = [dict(i) for i in (fdoc.get("invest") or []) if isinstance(i, dict)]
            # 在新創專屬鎖內重新確認資料庫是否已有該訂閱，避免過時設定面板誤判為新訂閱並覆寫起始基準
            already_subscribed = await bot._run_db(
                bot.store.get_foundation_invest_alert,
                self.channel_id,
                self.owner_id,
                self.foundation_id,
            ) is not None
            self.is_existing = already_subscribed
            initial_sub_baseline = None if already_subscribed else invest_snap
            eff_quota = (
                await bot.get_effective_sub_quota(self.owner_id)
                if hasattr(bot, "get_effective_sub_quota")
                else 0
            )
            try:
                if hasattr(bot, "_upsert_foundation_invest_alert_with_baseline"):
                    await bot._run_db(
                        bot._upsert_foundation_invest_alert_with_baseline,
                        channel_id=self.channel_id,
                        user_id=self.owner_id,
                        foundation_id=self.foundation_id,
                        company_name=cname_final,
                        auto_follow_types=self.selected_types,
                        initial_sub_baseline=initial_sub_baseline,
                        quota_limit=eff_quota,
                    )
                else:
                    await bot._run_db(
                        bot.store.upsert_foundation_invest_alert,
                        channel_id=self.channel_id,
                        user_id=self.owner_id,
                        foundation_id=self.foundation_id,
                        company_name=cname_final,
                        auto_follow_types=self.selected_types,
                        initial_sub_baseline=initial_sub_baseline,
                        quota_limit=eff_quota,
                    )
            except SubQuotaExceededError as q_exc:
                if hasattr(bot, "format_sub_quota_error"):
                    q_msg = bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit)
                else:
                    lbl = SUB_QUOTA_TYPE_LABELS.get(q_exc.sub_type, q_exc.sub_type)
                    q_msg = f"⛔ 您的「**{lbl}**」跨頻道訂閱已達上限（目前 `{q_exc.current}/{q_exc.limit}` 筆）。"
                if deferred:
                    await interaction.edit_original_response(content=q_msg, embed=None, view=None)
                else:
                    await interaction.response.edit_message(content=q_msg, embed=None, view=None)
                return
            except Exception as save_exc:
                log.warning("儲存新創投資追蹤與起始基準失敗 (%s): %s", self.foundation_id, save_exc)
                err_msg = "⚠️ 儲存新創投資追蹤失敗（資料庫暫時忙碌），請稍後再試。"
                if deferred:
                    await interaction.edit_original_response(content=err_msg, embed=None, view=None)
                else:
                    await interaction.response.edit_message(content=err_msg, embed=None, view=None)
                return
            if hasattr(bot, "_update_foundation_invest_snapshot"):
                await bot._run_db(
                    bot._update_foundation_invest_snapshot,
                    self.foundation_id,
                    invest_snap,
                    only_if_missing=True,
                )
            if (
                hasattr(bot, "realtime")
                and bot.realtime is not None
                and hasattr(bot.realtime, "seed_foundation_invest_snapshots")
            ):
                bot.realtime.seed_foundation_invest_snapshots(
                    {self.foundation_id: invest_snap},
                    only_if_unready=True,
                )
            await bot.schedule_foundation_end_check_async(fdoc)
        summary = format_auto_follow_summary(self.selected_types)
        action_txt = "已更新" if self.is_existing else "已訂閱"
        quota_warn = ""
        if eff_quota > 0 and self.selected_types and hasattr(bot.store, "count_user_subscriptions_by_type"):
            counts = await bot._run_db(bot.store.count_user_subscriptions_by_type, self.owner_id)
            full_types = [ft for ft in self.selected_types if int(counts.get(ft, 0)) >= eff_quota]
            if full_types:
                full_lbl = "、".join(FOUNDATION_AUTO_FOLLOW_SHORT.get(ft, ft) for ft in full_types)
                quota_warn = (
                    f"\n• ⚠️ 提醒：您目前的 **{full_lbl}** 訂閱已達上限（`{eff_quota}` 筆），"
                    "若上市結算時仍滿額，對應類型將自動略過轉追蹤。"
                )
        ok_msg = (
            f"✅ {action_txt}本頻道對 **{cname_final}** 的**新創投資即時追蹤**！\n"
            f"• 有新投資人加入或既有人加碼時，將即時於本頻道 @通知你。\n"
            f"• 上市後自動轉追蹤：**{summary}**（結算後將自動清理此新創投資追蹤）。{quota_warn}"
        )
        if deferred:
            await interaction.edit_original_response(content=ok_msg, embed=None, view=None)
        else:
            await interaction.response.edit_message(content=ok_msg, embed=None, view=None)

    async def _on_remove(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("此設定選單僅限操作者本人使用。", ephemeral=True)
            return
        deferred = False
        if bot._get_foundation_invest_lock(self.foundation_id).locked():
            await interaction.response.defer()
            deferred = True
        removed, already_settled = await bot.remove_foundation_invest_alert_locked(
            self.channel_id,
            self.owner_id,
            self.foundation_id,
        )
        if removed:
            msg = f"🗑️ 已取消本頻道對 **{self.company_name}** 的新創投資即時追蹤。"
        elif already_settled:
            msg = (
                f"⚠️ **{self.company_name}** 剛剛已完成結算；若先前有勾選上市自動轉追蹤，"
                "請使用 `/subscriptions` 或 `/unsubscribe` 管理轉換後的訂閱。"
            )
        else:
            msg = f"你在本頻道目前未追蹤 **{self.company_name}** 的新創投資。"
        if deferred:
            await interaction.edit_original_response(content=msg, embed=None, view=None)
        else:
            await interaction.response.edit_message(content=msg, embed=None, view=None)


async def open_foundation_invest_setup(
    interaction: discord.Interaction,
    *,
    fid: str,
    cname: str,
    foundation: dict | None = None,
    use_followup: bool = False,
) -> None:
    """開啟單一新創投資追蹤與上市自動轉追蹤的個人設定面板。"""
    if interaction.guild_id is None or interaction.channel_id is None:
        msg = "此追蹤功能僅支援於伺服器頻道內使用。"
        if use_followup:
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
        return
    if bot.is_blacklisted(interaction.user.id):
        msg = "⛔ 你目前位於黑名單中，無法設定推播訂閱。"
        if use_followup:
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
        return

    existing = await bot._run_db(
        bot.store.get_foundation_invest_alert,
        interaction.channel_id,
        interaction.user.id,
        fid,
    )
    if existing is None and hasattr(bot, "check_sub_quota_or_error"):
        quota_err = await bot.check_sub_quota_or_error(
            interaction.user.id,
            "foundation_invest",
            channel_id=interaction.channel_id,
            existing_key=fid,
        )
        if quota_err:
            if use_followup:
                await interaction.followup.send(quota_err, ephemeral=True)
            else:
                await interaction.response.send_message(quota_err, ephemeral=True)
            return
    fdoc = _get_cached_active_foundation(fid)
    if fdoc is None:
        # 即使帶有舊卡片快照，若已不在即時快取中仍向即時清單確認是否尚未結算
        if not use_followup:
            await interaction.response.defer(ephemeral=True)
            use_followup = True
        fdoc = await _resolve_active_foundation(fid)

    if not isinstance(fdoc, dict):
        stale_msg = f"⚠️ **{cname}** 已結算或下架，無法新增新創投資追蹤。"
        if use_followup:
            await interaction.followup.send(stale_msg, ephemeral=True)
        else:
            await interaction.response.send_message(stale_msg, ephemeral=True)
        return

    cname = str(fdoc.get("companyName") or cname or fid)
    invest_list = fdoc.get("invest") or []
    _, investor_count, total_invest = summarize_foundation_investors(invest_list)
    threshold_txt = _format_foundation_threshold_status(investor_count)

    embed = discord.Embed(
        title=f"🔔 設定新創投資追蹤｜{cname}",
        url=f"{BASE_URL}/foundation/view/{fid}",
        description=(
            "訂閱後，每當有玩家投資或加碼此新創，Bot 會立即於本頻道 @通知你。\n"
            "你可於下方多選單勾選**上市後自動轉追蹤**的項目（可全不選，僅追蹤投資進度），再按確認。"
        ),
        color=discord.Color.brand_green(),
    )
    embed.add_field(
        name="目前進度",
        value=f"`{investor_count}` 人（{threshold_txt}）／`${fmt_num(total_invest)}`",
        inline=False,
    )
    if existing:
        embed.add_field(
            name="目前設定",
            value=f"已訂閱｜自動轉追蹤：{format_auto_follow_summary(existing.auto_follow_types)}",
            inline=False,
        )
    _set_timed_footer(embed, f"Foundation ID: {fid}")

    view = FoundationInvestSetupView(
        channel_id=interaction.channel_id,
        owner_id=interaction.user.id,
        foundation_id=fid,
        company_name=cname,
        foundation=fdoc,
        current_auto_follow=existing.auto_follow_types if existing else (),
        is_existing=existing is not None,
    )
    if use_followup:
        await interaction.followup.send(embed=embed, view=view, ephemeral=True)
    else:
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class FoundationPreviewActionView(discord.ui.View):
    """貼上新創連結預覽時附帶的一鍵追蹤投資按鈕。"""

    def __init__(
        self,
        *,
        foundation_id: str,
        company_name: str,
        foundation: dict | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.foundation_id = str(foundation_id)
        self.company_name = str(company_name or foundation_id)
        self.foundation = dict(foundation) if isinstance(foundation, dict) else None
        btn = discord.ui.Button(
            label="🔔 追蹤此新創投資",
            style=discord.ButtonStyle.primary,
            row=0,
        )
        btn.callback = self._on_track
        self.add_item(btn)

    async def _on_track(self, interaction: discord.Interaction) -> None:
        await open_foundation_invest_setup(
            interaction,
            fid=self.foundation_id,
            cname=self.company_name,
            foundation=_get_cached_active_foundation(self.foundation_id) or self.foundation,
        )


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
            _, investor_count, total_invest = summarize_foundation_investors(invest_list)
            plain_status = _format_foundation_threshold_status(investor_count, plain=True)
            options.append(
                discord.SelectOption(
                    label=truncate_label(cname, 100),
                    value=fid,
                    description=truncate_label(
                        f"{investor_count} 人（{plain_status}）｜${fmt_num(total_invest)}",
                        100,
                    ),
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

            track_btn = discord.ui.Button(
                label="🔔 追蹤此新創投資",
                style=discord.ButtonStyle.primary,
                row=1,
            )
            track_btn.callback = self._on_track
            self.add_item(track_btn)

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

    async def _on_track(self, interaction: discord.Interaction) -> None:
        fid = str(self.selected_fid or "")
        target = next((f for f in self.items if str(f.get("_id") or "") == fid), None)
        cname = str((target or {}).get("companyName") or fid)
        await open_foundation_invest_setup(
            interaction,
            fid=fid,
            cname=cname,
            foundation=target,
        )


async def foundation_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    docs = list(bot.realtime.docs["foundations"].values())
    if not docs or len(docs) >= 12:
        try:
            try:
                coro = bot.api.get_all_foundations(keyword="", use_cache=True)
            except AttributeError:
                coro = bot.api.get_foundation_list(keyword="", offset=0, use_cache=True)
            fetched = await (asyncio.wait_for(coro, timeout=1.5) if docs else coro)
        except Exception:
            fetched = []
        if not docs:
            docs = list(fetched or [])
        elif fetched:
            seen_ids = {str(d.get("_id") or "") for d in docs if d.get("_id")}
            for item in fetched:
                fid = str(item.get("_id") or "")
                if fid and fid not in seen_ids:
                    seen_ids.add(fid)
                    docs.append(item)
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
        _, investor_count, total_invest = summarize_foundation_investors(invest_list)
        plain_status = _format_foundation_threshold_status(investor_count, plain=True)
        label = truncate_label(
            f"{cname} ({investor_count}人・{plain_status} / ${fmt_num(total_invest)})",
            100,
        )
        choices.append(app_commands.Choice(name=label, value=fid))
    return choices


async def channel_foundation_invest_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """自動補全使用者於本頻道已訂閱的新創投資追蹤。"""
    if bot.is_blacklisted(interaction.user.id) or interaction.channel_id is None:
        return []
    try:
        subs = await bot._run_db(
            bot.store.list_channel_foundation_invest_alerts,
            interaction.channel_id,
            user_id=interaction.user.id,
        )
        q = current.strip().lower()
        choices: list[app_commands.Choice[str]] = []
        for s in subs:
            if not q or q in s.company_name.lower() or q in s.foundation_id.lower():
                af_txt = format_auto_follow_summary(s.auto_follow_types, short=True)
                label = truncate_label(f"{s.company_name}（{af_txt}）", 100)
                choices.append(app_commands.Choice(name=label, value=s.foundation_id[:100]))
        return choices[:25]
    except Exception:
        return []
