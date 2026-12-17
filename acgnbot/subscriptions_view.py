from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, cast

import discord
from discord import app_commands

from acgnbot.config import (
    DIRECTION_LABEL,
    MARKET_EVENT_META,
    MARKET_EVENT_ORDER,
    MARKET_NOTIFY_MODE_LABEL,
    ORDER_WATCH_LABEL,
    PRICE_FIELD_LABEL,
    VIP_ALERT_SCOPE_LABEL,
    VIP_ALERT_SCOPES,
)
from acgnbot.formatting import (
    _fmt_interval_label,
    _set_timed_footer,
    fmt_num,
    truncate_label,
)
from acgnbot.foundations import _escape_foundation_md, format_auto_follow_summary
from acgnbot.logsetup import log
from storage import SubscriptionStore

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


def build_subscriptions_embed(store: SubscriptionStore, channel_id: int) -> discord.Embed:
    """建立本頻道訂閱清單（手機友善精簡排版，依即時行情→盤口成交→定時→新創排列）。"""
    alerts = sorted(
        store.list_channel_price_alerts(channel_id),
        key=lambda a: (a.company_name, a.user_id),
    )
    targets = sorted(
        store.list_channel_target_price_alerts(channel_id),
        key=lambda t: (t.company_name, t.price_field, t.target_price, t.id),
    )
    order_subs = sorted(
        store.list_channel_order_alerts(channel_id),
        key=lambda o: (o.company_name, o.watch_type, o.user_id),
    )
    trade_subs = sorted(
        store.list_channel_trade_alerts(channel_id),
        key=lambda t: (t.company_name, t.min_total, t.user_id),
    )
    sched = sorted(
        store.list_channel_scheduled_subs(channel_id),
        key=lambda s: (s.company_name, s.interval_minutes, s.user_id),
    )
    found_subs = sorted(
        store.list_channel_foundation_alerts(channel_id),
        key=lambda f: f.user_id,
    )
    found_invest_subs = sorted(
        store.list_channel_foundation_invest_alerts(channel_id),
        key=lambda fi: (fi.company_name, fi.foundation_id, fi.user_id),
    )
    market_subs = sorted(
        store.list_channel_market_event_alerts(channel_id),
        key=lambda m: (
            MARKET_EVENT_ORDER.index(m.event_type) if m.event_type in MARKET_EVENT_ORDER else 99,
            m.user_id,
        ),
    )
    vip_subs = sorted(
        store.list_channel_vip_alerts(channel_id),
        key=lambda v: (
            VIP_ALERT_SCOPES.index(v.scope) if v.scope in VIP_ALERT_SCOPES else 99,
            v.company_name,
            v.company_id,
            v.user_id,
        ),
    )

    def fmt_users(uids: list[int]) -> str:
        seen: list[int] = []
        for u in uids:
            if u not in seen:
                seen.append(u)
        parts = [f"<@{u}>" if u > 0 else "全頻道" for u in seen]
        return f" · {'、'.join(parts)}" if parts else ""

    def clamp(lines: list[str]) -> str:
        txt = "\n".join(lines)
        return txt if len(txt) <= 1020 else txt[:1015] + "\n…"

    short_price_field = {"lastPrice": "最後價", "listPrice": "參考價"}
    short_dir = {"above": "≥", "below": "≤"}
    short_order = {"both": "買/賣", "buy": "買單", "sell": "賣單"}

    total_count = len(alerts) + len(targets) + len(order_subs) + len(trade_subs) + len(sched) + len(market_subs) + len(found_subs) + len(found_invest_subs) + len(vip_subs)
    embed = discord.Embed(
        title=f"📋 本頻道訂閱清單（共 {total_count} 筆）",
        color=discord.Color.blurple(),
    )

    if total_count == 0:
        embed.description = "目前本頻道尚未設定任何訂閱。"
        _set_timed_footer(embed)
        return embed

    # 1) 股價更新通知：同公司合併 @提及
    alert_groups: dict[tuple, list] = {}
    for a in alerts:
        alert_groups.setdefault((a.company_id, a.company_name), []).append(a)
    alert_lines = [
        f"• **{grp[0].company_name}**｜`${fmt_num(grp[0].last_price)}` / `${fmt_num(grp[0].list_price)}`"
        f"{fmt_users([x.user_id for x in grp])}"
        for grp in alert_groups.values()
    ]

    # 2) 指定價位通知：同公司與同條件合併 @提及（取消時可於下方互動選單檢視 #ID）
    target_groups: dict[tuple, list] = {}
    for t in targets:
        target_groups.setdefault(
            (t.company_id, t.company_name, t.price_field, t.direction, t.target_price, t.one_shot),
            [],
        ).append(t)
    target_lines = [
        f"• **{grp[0].company_name}**｜"
        f"{short_price_field.get(grp[0].price_field, grp[0].price_field)} "
        f"{short_dir.get(grp[0].direction, grp[0].direction)} `${fmt_num(grp[0].target_price)}`"
        f"（{'單次' if grp[0].one_shot else '持續'}）{fmt_users([x.user_id for x in grp])}"
        for grp in target_groups.values()
    ]

    # 3) 新買賣單追蹤：同公司與同方向合併 @提及
    order_groups: dict[tuple, list] = {}
    for o in order_subs:
        order_groups.setdefault((o.company_id, o.company_name, o.watch_type), []).append(o)
    order_lines = [
        f"• **{grp[0].company_name}**｜{short_order.get(grp[0].watch_type, grp[0].watch_type)}"
        f"{fmt_users([x.user_id for x in grp])}"
        for grp in order_groups.values()
    ]

    # 4) 即時成交追蹤：同公司與同門檻合併 @提及
    trade_groups: dict[tuple, list] = {}
    for t in trade_subs:
        trade_groups.setdefault((t.company_id, t.company_name, t.min_total), []).append(t)
    trade_lines = [
        f"• **{grp[0].company_name}**｜"
        + (f"≥ `${fmt_num(grp[0].min_total)}`" if grp[0].min_total > 0 else "全部成交")
        + fmt_users([x.user_id for x in grp])
        for grp in trade_groups.values()
    ]

    # 5) 定時推播通知：同公司與同週期合併 @提及（顯示最近一次排定時間）
    now_ts = time.time()
    sched_groups: dict[tuple, list] = {}
    for s in sched:
        sched_groups.setdefault((s.company_id, s.company_name, s.interval_minutes), []).append(s)
    sched_lines: list[str] = []
    for grp in sched_groups.values():
        next_times = [
            int(x.last_sent_ts + x.interval_minutes * 60)
            for x in grp
            if x.last_sent_ts > 0 and (x.last_sent_ts + x.interval_minutes * 60) > now_ts
        ]
        next_txt = (
            f"｜下次 <t:{min(next_times)}:d> <t:{min(next_times)}:T>（<t:{min(next_times)}:R>）"
            if next_times
            else "｜下次 `即將推播`"
        )
        sched_lines.append(
            f"• **{grp[0].company_name}**｜每 `{_fmt_interval_label(grp[0].interval_minutes)}`"
            f"{next_txt}{fmt_users([x.user_id for x in grp])}"
        )

    # 6) 系統市場事件：先合併同事件同設定的用戶，再把「模式＋提早分鐘＋訂閱者集合」完全相同的事件合併成同一行
    mkt_by_rule: dict[tuple, list[int]] = {}
    for m in market_subs:
        lead = m.lead_minutes if (m.lead_minutes > 0 and m.notify_mode in ("both", "window_start")) else 0
        mkt_by_rule.setdefault((m.event_type, m.notify_mode, lead), []).append(m.user_id)
    mkt_merged: dict[tuple, list[str]] = {}
    for (ev_type, mode, lead), uids in mkt_by_rule.items():
        dedup_uids = tuple(dict.fromkeys(uids))
        mkt_merged.setdefault((mode, lead, dedup_uids), []).append(ev_type)
    market_lines: list[str] = []
    for (mode, lead, dedup_uids), ev_types in mkt_merged.items():
        ev_names = "／".join(
            MARKET_EVENT_META.get(et, {}).get("short", et) for et in ev_types
        )
        lead_txt = f"（提早 `{lead}` 分）" if lead > 0 else ""
        market_lines.append(
            f"• **{ev_names}**｜{MARKET_NOTIFY_MODE_LABEL.get(mode, mode)}{lead_txt}"
            f"{fmt_users(list(dedup_uids))}"
        )

    # 7) 新創計畫通知：全體訂閱者合併一行
    found_uids = list(dict.fromkeys(f.user_id for f in found_subs))
    found_lines = (
        ["• " + "、".join(f"<@{u}>" if u > 0 else "全頻道" for u in found_uids)]
        if found_uids
        else []
    )

    # 7b) 新創投資即時追蹤：同新創與同自動轉追蹤設定合併 @提及
    fi_groups: dict[tuple[str, str, tuple[str, ...]], list] = {}
    for fi in found_invest_subs:
        fi_groups.setdefault((fi.foundation_id, fi.company_name, fi.auto_follow_types), []).append(fi)
    found_invest_lines = [
        f"• **{_escape_foundation_md(grp[0].company_name)}**｜{format_auto_follow_summary(grp[0].auto_follow_types, short=True)}"
        f"{fmt_users([x.user_id for x in grp])}"
        for grp in fi_groups.values()
    ]

    # 8) VIP 監察通知：同範圍與同公司合併 @提及
    vip_groups: dict[tuple[str, str, str], list] = {}
    for v in vip_subs:
        vip_groups.setdefault((v.scope, v.company_id, v.company_name), []).append(v)
    vip_lines: list[str] = []
    for (v_scope, v_cid, v_cname), grp in vip_groups.items():
        if v_scope == "company":
            label = f"**{v_cname or v_cid}**｜單一公司（Lv.5／個人升級／第 7 名威脅）"
        else:
            scope_lbl = VIP_ALERT_SCOPE_LABEL.get(v_scope, v_scope)
            label = f"**{scope_lbl}**｜動態監察（升級／Lv.5／第 7 名威脅）"
        vip_lines.append(f"• {label}{fmt_users([x.user_id for x in grp])}")

    sections: list[tuple[str, list[str]]] = [
        (f"📈 股價更新通知（{len(alerts)}）", alert_lines),
        (f"🎯 指定價位通知（{len(targets)}）", target_lines),
        (f"📋 新買賣單追蹤（{len(order_subs)}）", order_lines),
        (f"🤝 即時成交追蹤（{len(trade_subs)}）", trade_lines),
        (f"⏰ 定時推播通知（{len(sched)}）", sched_lines),
        (f"⚡ 系統市場事件（{len(market_subs)}）", market_lines),
        (f"🌱 新創計畫通知（{len(found_subs)}）", found_lines),
        (f"💰 新創投資追蹤（{len(found_invest_subs)}）", found_invest_lines),
        (f"👑 VIP 監察通知（{len(vip_subs)}）", vip_lines),
    ]

    for sec_name, sec_lines in sections:
        if sec_lines:
            embed.add_field(name=sec_name, value=clamp(sec_lines), inline=False)

    _set_timed_footer(embed, "點選下方選單可一次勾選取消自己的訂閱")
    return embed


def build_unsubscribe_options(
    store: SubscriptionStore,
    channel_id: int,
    user_id: int,
    category: str = "all",
) -> list[discord.SelectOption]:
    """依與 /subscriptions 相同的分類順序產生取消訂閱選項。"""
    options: list[discord.SelectOption] = []

    if category in ("all", "price"):
        alerts = sorted(
            store.list_channel_price_alerts(channel_id, user_id=user_id),
            key=lambda a: a.company_name,
        )
        for a in alerts:
            options.append(
                discord.SelectOption(
                    label=truncate_label(f"[股價變動] {a.company_name}"),
                    description=truncate_label(
                        f"目前紀錄最後價 ${fmt_num(a.last_price)} / 參考價 ${fmt_num(a.list_price)}"
                    ),
                    value=f"price:{a.company_id}",
                )
            )

    if category in ("all", "target"):
        targets = sorted(
            store.list_channel_target_price_alerts(channel_id, user_id=user_id),
            key=lambda t: (t.company_name, t.price_field, t.target_price, t.id),
        )
        for t in targets:
            field_lbl = PRICE_FIELD_LABEL.get(t.price_field, t.price_field)
            dir_lbl = DIRECTION_LABEL.get(t.direction, t.direction)
            options.append(
                discord.SelectOption(
                    label=truncate_label(f"[指定價位 #{t.id}] {t.company_name}"),
                    description=truncate_label(f"{field_lbl} {dir_lbl} ${fmt_num(t.target_price)}"),
                    value=f"target:{t.id}",
                )
            )

    if category in ("all", "order"):
        order_subs = sorted(
            store.list_channel_order_alerts(channel_id, user_id=user_id),
            key=lambda o: o.company_name,
        )
        for o in order_subs:
            options.append(
                discord.SelectOption(
                    label=truncate_label(f"[新買賣單] {o.company_name}"),
                    description=truncate_label(f"追蹤：{ORDER_WATCH_LABEL.get(o.watch_type, o.watch_type)}"),
                    value=f"order:{o.company_id}",
                )
            )

    if category in ("all", "trade"):
        trade_subs = sorted(
            store.list_channel_trade_alerts(channel_id, user_id=user_id),
            key=lambda t: t.company_name,
        )
        for t in trade_subs:
            desc = f"門檻 ≥ ${fmt_num(t.min_total)}" if t.min_total > 0 else "全部成交皆通知"
            options.append(
                discord.SelectOption(
                    label=truncate_label(f"[成交追蹤] {t.company_name}"),
                    description=truncate_label(desc),
                    value=f"trade:{t.company_id}",
                )
            )

    if category in ("all", "sched"):
        sched = sorted(
            store.list_channel_scheduled_subs(channel_id, user_id=user_id),
            key=lambda s: (s.company_name, s.interval_minutes),
        )
        for s in sched:
            options.append(
                discord.SelectOption(
                    label=truncate_label(f"[定時] {s.company_name}"),
                    description=truncate_label(f"每 {s.interval_minutes} 分鐘推播"),
                    value=f"sched:{s.company_id}",
                )
            )

    if category in ("all", "market"):
        market_subs = sorted(
            store.list_channel_market_event_alerts(channel_id, user_id=user_id),
            key=lambda m: MARKET_EVENT_ORDER.index(m.event_type) if m.event_type in MARKET_EVENT_ORDER else 99,
        )
        for m in market_subs:
            ev_short = MARKET_EVENT_META.get(m.event_type, {}).get("short", m.event_type)
            mode_lbl = MARKET_NOTIFY_MODE_LABEL.get(m.notify_mode, m.notify_mode)
            lead_txt = f"（提早 {m.lead_minutes} 分）" if (m.lead_minutes > 0 and m.notify_mode in ("both", "window_start")) else ""
            options.append(
                discord.SelectOption(
                    label=truncate_label(f"[系統事件] {ev_short}"),
                    description=truncate_label(f"目前模式：{mode_lbl}{lead_txt}"),
                    value=f"mkt:{m.event_type}",
                )
            )

    if category in ("all", "foundation"):
        if store.list_channel_foundation_alerts(channel_id, user_id=user_id):
            options.append(
                discord.SelectOption(
                    label="[新創計畫] 新公司發起通知",
                    description="取消本頻道的新創計畫 @通知",
                    value="foundation:all",
                )
            )

    if category in ("all", "foundation_invest"):
        fi_subs = sorted(
            store.list_channel_foundation_invest_alerts(channel_id, user_id=user_id),
            key=lambda fi: (fi.company_name, fi.foundation_id),
        )
        for fi in fi_subs:
            af_short = format_auto_follow_summary(fi.auto_follow_types, short=True)
            desc = f"上市自動轉追蹤：{af_short}" if fi.auto_follow_types else "僅追蹤新創投資異動（不自動轉追蹤）"
            options.append(
                discord.SelectOption(
                    label=truncate_label(f"[新創投資] {fi.company_name}"),
                    description=truncate_label(desc),
                    value=f"finvest:{fi.foundation_id}"[:100],
                )
            )

    if category in ("all", "vip"):
        vip_subs = sorted(
            store.list_channel_vip_alerts(channel_id, user_id=user_id),
            key=lambda v: (
                VIP_ALERT_SCOPES.index(v.scope) if v.scope in VIP_ALERT_SCOPES else 99,
                v.company_name,
                v.company_id,
            ),
        )
        for v in vip_subs:
            if v.scope == "company":
                lbl = f"[VIP監察] {v.company_name or v.company_id}"
                desc = "單一公司 Lv.5 名單異動（已綁定含個人升級／第 7 名威脅）"
            else:
                scope_lbl = VIP_ALERT_SCOPE_LABEL.get(v.scope, v.scope)
                lbl = f"[VIP監察] {scope_lbl}"
                desc = "動態監察個人升級／Lv.5 降級、Lv.5 名單與第 7 名威脅"
            options.append(
                discord.SelectOption(
                    label=truncate_label(lbl),
                    description=truncate_label(desc),
                    value=f"vip:{v.scope}:{v.company_id}"[:100],
                )
            )

    return options


def _is_discord_moderator(member: discord.Member | discord.User | None) -> bool:
    """判斷成員是否具備 Discord 伺服器管理人員權限（管理員／管理伺服器／管理頻道／管理訊息或伺服器擁有者）。"""
    if not isinstance(member, discord.Member):
        return False
    if member.guild and member.id == member.guild.owner_id:
        return True
    perms = member.guild_permissions
    return bool(
        perms.administrator
        or perms.manage_guild
        or perms.manage_channels
        or perms.manage_messages
    )


async def _fetch_guild_member_checked(
    guild: discord.Guild | None,
    user_id: int,
) -> tuple[discord.Member | None, bool]:
    """查詢伺服器成員並回傳 (member, verified)。成員已離開伺服器視為 verified=True、member=None；API 失敗則 verified=False。"""
    if guild is None or user_id <= 0:
        return None, False
    cached = guild.get_member(user_id)
    if cached is not None:
        return cached, True
    try:
        fetched = await guild.fetch_member(user_id)
        return fetched, True
    except discord.NotFound:
        return None, True
    except (discord.Forbidden, discord.HTTPException):
        return None, False


def _list_channel_subscriber_ids(store: SubscriptionStore, channel_id: int) -> list[int]:
    """列出本頻道所有擁有訂閱紀錄的不重複 Discord User ID（> 0）。"""
    seen: list[int] = []
    seen_set: set[int] = set()
    all_rows = (
        list(store.list_channel_price_alerts(channel_id))
        + list(store.list_channel_target_price_alerts(channel_id))
        + list(store.list_channel_order_alerts(channel_id))
        + list(store.list_channel_trade_alerts(channel_id))
        + list(store.list_channel_scheduled_subs(channel_id))
        + list(store.list_channel_market_event_alerts(channel_id))
        + list(store.list_channel_foundation_alerts(channel_id))
        + list(store.list_channel_foundation_invest_alerts(channel_id))
        + list(store.list_channel_vip_alerts(channel_id))
    )
    for row in all_rows:
        uid = int(getattr(row, "user_id", 0) or 0)
        if uid > 0 and uid not in seen_set:
            seen_set.add(uid)
            seen.append(uid)
    return seen


async def build_mod_non_admin_member_options(
    store: SubscriptionStore,
    guild: discord.Guild | None,
    channel_id: int,
    actor_id: int,
) -> list[discord.SelectOption]:
    """為伺服器管理人員建立本頻道內『其他非管理人員（含已離開成員）』的下拉選項。"""
    if guild is None:
        return []
    other_uids = [u for u in await asyncio.to_thread(_list_channel_subscriber_ids, store, channel_id) if u != actor_id]
    if not other_uids:
        return []
    results = await asyncio.gather(*(_fetch_guild_member_checked(guild, uid) for uid in other_uids[:25]))
    opts: list[discord.SelectOption] = []
    for uid, (member, verified) in zip(other_uids[:25], results):
        if not verified:
            continue
        if member is not None and _is_discord_moderator(member):
            continue
        cnt = len(await asyncio.to_thread(build_unsubscribe_options, store, channel_id, uid, category="all"))
        if cnt <= 0:
            continue
        if member is not None:
            label = truncate_label(f"{member.display_name}（{cnt} 筆訂閱）", 100)
            desc = truncate_label(f"@{member.name}｜User ID: {uid}", 100)
        else:
            label = truncate_label(f"已離開成員 {uid}（{cnt} 筆訂閱）", 100)
            desc = truncate_label(f"該成員已不在本伺服器｜User ID: {uid}", 100)
        opts.append(discord.SelectOption(label=label, value=str(uid), description=desc))
    return opts[:25]


class UnsubscribeView(discord.ui.View):
    PAGE_SIZE = 25

    def __init__(
        self,
        channel_id: int,
        owner_id: int,
        options: list[discord.SelectOption],
        category: str = "all",
        refresh_channel_embed: bool = False,
        target_user_id: int | None = None,
        target_label: str | None = None,
        mod_member_options: list[discord.SelectOption] | None = None,
        page: int = 0,
        show_cross_channel_button: bool = False,
    ) -> None:
        super().__init__(timeout=180)
        self.channel_id = channel_id
        self.owner_id = owner_id
        self.target_user_id = target_user_id if target_user_id is not None else owner_id
        self.target_label = target_label
        self.category = category
        self.refresh_channel_embed = refresh_channel_embed
        self.mod_member_options = list(mod_member_options or [])
        self.show_cross_channel_button = bool(show_cross_channel_button)
        self.all_options = list(options)
        self.total_pages = max(1, (len(self.all_options) + self.PAGE_SIZE - 1) // self.PAGE_SIZE) if self.all_options else 0
        self.page = max(0, min(int(page), self.total_pages - 1)) if self.total_pages else 0

        next_row = 0
        if self.all_options:
            if self.target_user_id != self.owner_id:
                placeholder = f"選取要替 {truncate_label(self.target_label or str(self.target_user_id), 25)} 取消的訂閱（可多選）…"
            else:
                placeholder_map = {
                    "all": "選取要取消的訂閱（可多選）…",
                    "sched": "選取要取消的定時推播（可多選）…",
                    "price": "選取要取消的股價更新通知（可多選）…",
                    "target": "選取要取消的指定價位通知（可多選）…",
                    "order": "選取要取消的新買賣單追蹤通知（可多選）…",
                    "trade": "選取要取消的即時成交追蹤通知（可多選）…",
                    "market": "選取要取消的系統市場事件通知（可多選）…",
                    "foundation_invest": "選取要取消的新創投資追蹤（可多選）…",
                    "vip": "選取要取消的 VIP 監察通知（可多選）…",
                }
                placeholder = placeholder_map.get(category, "選取要取消的訂閱（可多選）…")
            if self.total_pages > 1:
                placeholder = f"{placeholder}（第 {self.page + 1}/{self.total_pages} 頁）"
            start = self.page * self.PAGE_SIZE
            safe_options = self.all_options[start : start + self.PAGE_SIZE]
            select = discord.ui.Select(
                placeholder=truncate_label(placeholder, 150),
                min_values=1,
                max_values=len(safe_options),
                options=safe_options,
                row=0,
            )
            select.callback = self._on_select
            self.add_item(select)
            next_row = 1

        if self.mod_member_options:
            mod_select = discord.ui.Select(
                placeholder="🛡️ 管理人員：選取要管理訂閱的非管理成員…",
                min_values=1,
                max_values=1,
                options=self.mod_member_options[:25],
                row=next_row,
            )
            mod_select.callback = self._on_mod_select_member
            self.add_item(mod_select)
            next_row += 1

        if self.all_options and self.total_pages > 1:
            prev_btn = discord.ui.Button(
                label="⬅️ 上一頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page <= 0),
                row=next_row,
            )
            prev_btn.callback = self._on_prev_page
            self.add_item(prev_btn)

            page_btn = discord.ui.Button(
                label=f"第 {self.page + 1} / {self.total_pages} 頁（共 {len(self.all_options)} 項）",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=next_row,
            )
            self.add_item(page_btn)

            next_btn = discord.ui.Button(
                label="下一頁 ➡️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page >= self.total_pages - 1),
                row=next_row,
            )
            next_btn.callback = self._on_next_page
            self.add_item(next_btn)
            next_row += 1

        if self.show_cross_channel_button and next_row <= 4:
            cross_btn = discord.ui.Button(
                label="🌐 我的全部跨頻道訂閱（私密）",
                style=discord.ButtonStyle.primary,
                row=next_row,
            )
            cross_btn.callback = self._on_open_cross_channel
            self.add_item(cross_btn)

    async def _switch_page(self, interaction: discord.Interaction, new_page: int) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "這個選單僅限發起指令的操作者使用。",
                ephemeral=True,
            )
            return
        new_view = UnsubscribeView(
            self.channel_id,
            self.owner_id,
            self.all_options,
            category=self.category,
            refresh_channel_embed=self.refresh_channel_embed,
            target_user_id=self.target_user_id,
            target_label=self.target_label,
            mod_member_options=self.mod_member_options,
            page=new_page,
            show_cross_channel_button=self.show_cross_channel_button,
        )
        await interaction.response.edit_message(view=new_view)

    async def _on_prev_page(self, interaction: discord.Interaction) -> None:
        await self._switch_page(interaction, self.page - 1)

    async def _on_next_page(self, interaction: discord.Interaction) -> None:
        await self._switch_page(interaction, self.page + 1)

    async def _on_mod_select_member(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "這個選單僅限發起指令的管理人員操作；請重新輸入 `/unsubscribe`。",
                ephemeral=True,
            )
            return
        if not _is_discord_moderator(interaction.user):
            await interaction.response.send_message(
                "⛔ 僅限伺服器管理人員可管理其他非管理人員的訂閱。",
                ephemeral=True,
            )
            return

        picked_raw = interaction.data["values"][0]  # type: ignore[index]
        if not str(picked_raw).isdigit():
            await interaction.response.send_message("無法識別目標成員 ID。", ephemeral=True)
            return
        target_uid = int(picked_raw)

        member, verified = await _fetch_guild_member_checked(interaction.guild, target_uid)
        if not verified:
            await interaction.response.send_message(
                "暫時無法驗證目標成員權限，請稍後再試。",
                ephemeral=True,
            )
            return
        if member is not None and _is_discord_moderator(member):
            await interaction.response.send_message(
                f"⛔ 無法取消其他管理人員（{member.mention}）的訂閱，僅可取消非管理人員的訂閱。",
                ephemeral=True,
            )
            return

        target_opts = await asyncio.to_thread(build_unsubscribe_options, bot.store, self.channel_id, target_uid, category="all")
        if not target_opts:
            await interaction.response.send_message(
                f"<@{target_uid}> 在本頻道目前沒有任何訂閱項目。",
                ephemeral=True,
            )
            return

        target_name = member.display_name if member is not None else f"已離開成員 {target_uid}"
        view = UnsubscribeView(
            self.channel_id,
            self.owner_id,
            target_opts,
            category="all",
            refresh_channel_embed=False,
            target_user_id=target_uid,
            target_label=target_name,
        )
        await interaction.response.send_message(
            f"🛡️ 管理人員模式：請勾選要替 <@{target_uid}>（{target_name}）取消的訂閱項目（支援多選）：",
            view=view,
            ephemeral=True,
        )

    async def _on_open_cross_channel(self, interaction: discord.Interaction) -> None:
        uid = interaction.user.id
        embed = await asyncio.to_thread(
            build_user_cross_channel_embed,
            bot.store,
            uid,
        )
        opts = await asyncio.to_thread(
            build_cross_channel_unsubscribe_options,
            bot.store,
            uid,
        )
        if opts:
            view = CrossChannelUnsubscribeView(uid, opts)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "這個選單僅限發起指令的操作者使用；請輸入 `/unsubscribe` 或 `/subscriptions` 開啟你的專屬取消選單。",
                ephemeral=True,
            )
            return

        is_mod_action = self.target_user_id != self.owner_id
        if is_mod_action:
            if not _is_discord_moderator(interaction.user):
                await interaction.response.send_message(
                    "⛔ 僅限伺服器管理人員可取消其他成員的訂閱。",
                    ephemeral=True,
                )
                return
            member, verified = await _fetch_guild_member_checked(interaction.guild, self.target_user_id)
            if not verified:
                await interaction.response.send_message(
                    "暫時無法驗證目標成員權限，請稍後再試。",
                    ephemeral=True,
                )
                return
            if member is not None and _is_discord_moderator(member):
                await interaction.response.send_message(
                    f"⛔ 無法取消其他管理人員（{member.mention}）的訂閱，僅可取消非管理人員的訂閱。",
                    ephemeral=True,
                )
                return

        selected_values: list[str] = interaction.data["values"]  # type: ignore[index]
        removed_count = 0
        settled_finvest_count = 0
        deferred = False
        if hasattr(bot, "_get_foundation_invest_lock"):
            for val in selected_values:
                if val.startswith("finvest:"):
                    _, fkey = val.split(":", 1)
                    if bot._get_foundation_invest_lock(fkey).locked():
                        await interaction.response.defer()
                        deferred = True
                        break

        for val in selected_values:
            kind, key = val.split(":", 1)
            if kind == "sched":
                if await bot._run_db(bot.store.remove_scheduled_sub, self.channel_id, self.target_user_id, key):
                    removed_count += 1
            elif kind == "price":
                if await bot._run_db(bot.store.remove_price_alert, self.channel_id, self.target_user_id, key):
                    removed_count += 1
            elif kind == "target":
                if await bot._run_db(bot.store.remove_target_price_alert, self.channel_id, self.target_user_id, int(key)):
                    removed_count += 1
            elif kind == "order":
                if await bot._run_db(bot.store.remove_order_alert, self.channel_id, self.target_user_id, key):
                    removed_count += 1
            elif kind == "trade":
                if await bot._run_db(bot.store.remove_trade_alert, self.channel_id, self.target_user_id, key):
                    removed_count += 1
            elif kind == "mkt":
                if await bot._run_db(bot.store.remove_market_event_alert, self.channel_id, self.target_user_id, key):
                    removed_count += 1
            elif kind == "foundation":
                if await bot._run_db(bot.store.remove_foundation_alert, self.channel_id, self.target_user_id):
                    removed_count += 1
            elif kind == "finvest":
                if hasattr(bot, "remove_foundation_invest_alert_locked"):
                    removed_fi, settled_fi = await bot.remove_foundation_invest_alert_locked(
                        self.channel_id,
                        self.target_user_id,
                        key,
                    )
                    if removed_fi:
                        removed_count += 1
                    elif settled_fi:
                        settled_finvest_count += 1
                elif await bot._run_db(bot.store.remove_foundation_invest_alert, self.channel_id, self.target_user_id, key):
                    removed_count += 1
            elif kind == "vip":
                sub_scope, sub_cid = key.split(":", 1) if ":" in key else (key, "")
                if await bot._run_db(
                    bot.store.remove_vip_alert,
                    self.channel_id,
                    self.target_user_id,
                    sub_scope,
                    sub_cid,
                ):
                    removed_count += 1

        if removed_count > 0:
            await bot.sync_realtime_watchers()

        remaining_options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store,
            self.channel_id,
            self.target_user_id,
            category=self.category,
        )
        refreshed_mod_opts = (
            await build_mod_non_admin_member_options(
                bot.store, interaction.guild, self.channel_id, self.owner_id
            )
            if (self.mod_member_options and not is_mod_action and _is_discord_moderator(interaction.user))
            else []
        )
        new_view = (
            UnsubscribeView(
                self.channel_id,
                self.owner_id,
                remaining_options,
                category=self.category,
                refresh_channel_embed=self.refresh_channel_embed,
                target_user_id=self.target_user_id,
                target_label=self.target_label,
                mod_member_options=refreshed_mod_opts,
                page=self.page,
            )
            if (remaining_options or refreshed_mod_opts)
            else None
        )

        settled_note = (
            f"（另有 **{settled_finvest_count}** 筆新創剛剛已完成結算，請以 `/subscriptions` 確認自動轉追蹤項目）"
            if settled_finvest_count > 0
            else ""
        )
        if self.refresh_channel_embed:
            embed = await asyncio.to_thread(build_subscriptions_embed, bot.store, self.channel_id)
            content_txt = f"已為 {interaction.user.mention} 取消 **{removed_count}** 筆訂閱。{settled_note}"
            if deferred:
                await interaction.edit_original_response(content=content_txt, embed=embed, view=new_view)
            else:
                await interaction.response.edit_message(content=content_txt, embed=embed, view=new_view)
        elif is_mod_action:
            msg = (
                f"🛡️ 管理人員已取消 <@{self.target_user_id}> 的 **{removed_count}** 筆訂閱。"
                + settled_note
                + ("（該成員在本頻道已無其他訂閱）" if not remaining_options else "（可繼續勾選取消該成員其他項目）")
            )
            if deferred:
                await interaction.edit_original_response(content=msg, view=new_view)
            else:
                await interaction.response.edit_message(content=msg, view=new_view)
        else:
            msg = (
                f"已取消 **{removed_count}** 筆訂閱。"
                + settled_note
                + ("（你在此分類已無其他訂閱）" if not remaining_options else "（可繼續勾選取消其他項目）")
            )
            if deferred:
                await interaction.edit_original_response(content=msg, view=new_view)
            else:
                await interaction.response.edit_message(content=msg, view=new_view)


async def channel_schedule_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        if interaction.channel_id is None:
            return []
        subs = await bot._run_db(bot.store.list_channel_scheduled_subs, interaction.channel_id, user_id=interaction.user.id)
        q = current.strip().lower()
        choices = []
        for s in subs:
            if not q or q in s.company_name.lower() or q in s.company_id.lower():
                label = truncate_label(f"{s.company_name}（每 {s.interval_minutes} 分鐘）")
                choices.append(app_commands.Choice(name=label, value=s.company_id[:100]))
        return choices[:25]
    except Exception as exc:
        log.warning("channel_schedule_autocomplete 發生例外: %s", exc)
        return []


async def channel_price_alert_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        if interaction.channel_id is None:
            return []
        alerts = await bot._run_db(bot.store.list_channel_price_alerts, interaction.channel_id, user_id=interaction.user.id)
        q = current.strip().lower()
        choices = []
        for a in alerts:
            if not q or q in a.company_name.lower() or q in a.company_id.lower():
                label = truncate_label(f"{a.company_name}（最後價 ${fmt_num(a.last_price)}）")
                choices.append(app_commands.Choice(name=label, value=a.company_id[:100]))
        return choices[:25]
    except Exception as exc:
        log.warning("channel_price_alert_autocomplete 發生例外: %s", exc)
        return []


async def channel_target_alert_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[int]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        if interaction.channel_id is None:
            return []
        targets = await bot._run_db(bot.store.list_channel_target_price_alerts, interaction.channel_id, user_id=interaction.user.id)
        q = current.strip().lower()
        choices = []
        for t in targets:
            text = (
                f"#{t.id} {t.company_name} "
                f"{PRICE_FIELD_LABEL.get(t.price_field, t.price_field)} "
                f"{DIRECTION_LABEL.get(t.direction, t.direction)} ${fmt_num(t.target_price)}"
            )
            if not q or q in text.lower():
                choices.append(app_commands.Choice(name=truncate_label(text), value=t.id))
        return choices[:25]
    except Exception as exc:
        log.warning("channel_target_alert_autocomplete 發生例外: %s", exc)
        return []


async def channel_order_alert_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        if interaction.channel_id is None:
            return []
        subs = await bot._run_db(bot.store.list_channel_order_alerts, interaction.channel_id, user_id=interaction.user.id)
        q = current.strip().lower()
        choices = []
        for o in subs:
            if not q or q in o.company_name.lower() or q in o.company_id.lower():
                label = truncate_label(
                    f"{o.company_name}（{ORDER_WATCH_LABEL.get(o.watch_type, o.watch_type)}）"
                )
                choices.append(app_commands.Choice(name=label, value=o.company_id[:100]))
        return choices[:25]
    except Exception as exc:
        log.warning("channel_order_alert_autocomplete 發生例外: %s", exc)
        return []


async def channel_trade_alert_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        if interaction.channel_id is None:
            return []
        subs = await bot._run_db(bot.store.list_channel_trade_alerts, interaction.channel_id, user_id=interaction.user.id)
        q = current.strip().lower()
        choices = []
        for t in subs:
            if not q or q in t.company_name.lower() or q in t.company_id.lower():
                suffix = f"（≥ ${fmt_num(t.min_total)}）" if t.min_total > 0 else "（全部成交）"
                choices.append(
                    app_commands.Choice(name=truncate_label(f"{t.company_name}{suffix}"), value=t.company_id[:100])
                )
        return choices[:25]
    except Exception as exc:
        log.warning("channel_trade_alert_autocomplete 發生例外: %s", exc)
        return []


async def channel_vip_alert_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        if interaction.channel_id is None:
            return []
        subs = await bot._run_db(
            bot.store.list_channel_vip_alerts,
            interaction.channel_id,
            user_id=interaction.user.id,
        )
        q = current.strip().lower()
        choices: list[app_commands.Choice[str]] = []
        for v in subs:
            scope_lbl = VIP_ALERT_SCOPE_LABEL.get(v.scope, v.scope)
            if v.scope == "company":
                display = f"{v.company_name or v.company_id}（指定單一公司）"
                haystack = f"{v.company_name} {v.company_id} {scope_lbl} company".lower()
            else:
                display = f"{scope_lbl}（{v.scope}）"
                haystack = f"{scope_lbl} {v.scope}".lower()
            if not q or q in haystack:
                choices.append(
                    app_commands.Choice(
                        name=truncate_label(display),
                        value=f"{v.scope}:{v.company_id}"[:100],
                    )
                )
        return choices[:25]
    except Exception as exc:
        log.warning("channel_vip_alert_autocomplete 發生例外: %s", exc)
        return []


def _resolve_channel_label(channel_id: int) -> str:
    """將頻道 ID 轉為易讀名稱（伺服器 / #頻道 或私訊）。"""
    cid = int(channel_id)
    ch = bot.get_channel(cid) if bot is not None else None
    if ch is None:
        return f"頻道 {cid}"
    guild = getattr(ch, "guild", None)
    ch_name = getattr(ch, "name", None)
    if guild is not None and ch_name:
        return f"{guild.name} / #{ch_name}"
    if ch_name:
        return f"#{ch_name}"
    return f"私訊 ({cid})"


def build_user_cross_channel_embed(
    store: SubscriptionStore,
    user_id: int,
    *,
    channel_labels: dict[int, str] | None = None,
) -> discord.Embed:
    """建立使用者的跨伺服器／跨頻道訂閱總覽（限私密顯示）。"""
    all_subs = store.get_user_all_subscriptions(user_id)
    by_channel: dict[int, list[str]] = {}
    total = 0

    def _add(ch_id: int, text: str) -> None:
        nonlocal total
        total += 1
        by_channel.setdefault(int(ch_id), []).append(text)

    for a in all_subs["price"]:
        _add(a.channel_id, f"📈 股價：{a.company_name}")
    for t in all_subs["target"]:
        sym = "≥" if t.direction == "above" else "≤"
        _add(t.channel_id, f"🎯 到價：{t.company_name} {sym} ${fmt_num(t.target_price)}")
    for o in all_subs["order"]:
        w = ORDER_WATCH_LABEL.get(o.watch_type, o.watch_type)
        _add(o.channel_id, f"📋 掛單：{o.company_name}（{w}）")
    for tr in all_subs["trade"]:
        min_s = f" ≥${fmt_num(tr.min_total)}" if tr.min_total > 0 else ""
        _add(tr.channel_id, f"🤝 成交：{tr.company_name}{min_s}")
    for s in all_subs["scheduled"]:
        _add(s.channel_id, f"⏰ 定時：{s.company_name}（每 {_fmt_interval_label(s.interval_minutes)}）")
    for f in all_subs["foundation"]:
        _add(f.channel_id, "🚀 新創計畫即時通知")
    for fi in all_subs["foundation_invest"]:
        _add(fi.channel_id, f"💰 新創投資：{fi.company_name}")
    for m in all_subs["market_event"]:
        meta = MARKET_EVENT_META.get(m.event_type, {})
        lbl = str(meta.get("short") or m.event_type)
        _add(m.channel_id, f"🏛️ 市場事件：{lbl}")
    for v in all_subs["vip"]:
        lbl = v.company_name if v.scope == "company" else VIP_ALERT_SCOPE_LABEL.get(v.scope, v.scope)
        _add(v.channel_id, f"👑 VIP：{lbl}")

    embed = discord.Embed(
        title="🌐 我的全部跨頻道訂閱",
        color=discord.Color.blurple(),
        description=(
            f"您目前在 **`{len(by_channel)}`** 個頻道共有 **`{total}`** 筆有效訂閱（僅您自己可見）。"
            if total > 0
            else "您目前在任何伺服器或頻道都沒有有效訂閱。"
        ),
    )
    # Discord 單一 Embed 總字數上限為 6,000（標題 + 描述 + 所有欄位名稱與內容 + Footer），
    # 預留 Footer 與「其他頻道」提示空間，確保多頻道大量訂閱時絕不超過 API 上限。
    EMBED_TOTAL_BUDGET = 5400
    OVERFLOW_NOTICE_RESERVE = 140
    embed_used = len(embed.title or "") + len(embed.description or "") + 80

    shown_channels = 0
    sorted_cids = sorted(by_channel.keys())
    for ch_id in sorted_cids:
        if shown_channels >= 12:
            remain = len(sorted_cids) - shown_channels
            embed.add_field(
                name="其他頻道",
                value=f"…另有 `{remain}` 個頻道未全部展開，請使用下方選單分頁檢視與退訂。",
                inline=False,
            )
            break
        lines = by_channel[ch_id]
        raw_lbl = channel_labels[ch_id] if (channel_labels and ch_id in channel_labels) else _resolve_channel_label(ch_id)
        ch_label = truncate_label(raw_lbl, 80)
        field_name = f"📌 {ch_label}（{len(lines)} 筆）"
        avail_for_value = min(
            920,
            EMBED_TOTAL_BUDGET - OVERFLOW_NOTICE_RESERVE - embed_used - len(field_name),
        )
        if avail_for_value < 80:
            remain = len(sorted_cids) - shown_channels
            embed.add_field(
                name="其他頻道",
                value=f"…另有 `{remain}` 個頻道因篇幅限制未展開，請使用下方選單分頁檢視與退訂。",
                inline=False,
            )
            break
        body_lines: list[str] = []
        used_len = 0
        # 預留 32 字給「…其餘 N 筆」截斷尾註
        line_cap = max(40, avail_for_value - 32)
        for ln in lines:
            if body_lines and used_len + len(ln) + 1 > line_cap:
                body_lines.append(f"…其餘 {len(lines) - len(body_lines)} 筆")
                break
            if not body_lines and len(ln) > line_cap:
                body_lines.append(truncate_label(ln, line_cap))
                if len(lines) > 1:
                    body_lines.append(f"…其餘 {len(lines) - 1} 筆")
                break
            body_lines.append(ln)
            used_len += len(ln) + 1
        field_value = "\n".join(body_lines)
        embed.add_field(
            name=field_name,
            value=field_value,
            inline=False,
        )
        embed_used += len(field_name) + len(field_value)
        shown_channels += 1
    _set_timed_footer(embed, "ACGN Stock Bot 跨頻道訂閱管理")
    return embed


def build_cross_channel_unsubscribe_options(
    store: SubscriptionStore,
    user_id: int,
    *,
    channel_labels: dict[int, str] | None = None,
) -> list[discord.SelectOption]:
    """建立跨頻道多選退訂下拉選單選項（value 編碼包含 channel_id）。"""
    all_subs = store.get_user_all_subscriptions(user_id)
    opts: list[discord.SelectOption] = []

    def _desc(ch_id: int, extra: str = "") -> str:
        ch_lbl = channel_labels[ch_id] if (channel_labels and ch_id in channel_labels) else _resolve_channel_label(ch_id)
        txt = f"{ch_lbl}｜{extra}" if extra else ch_lbl
        return truncate_label(txt, 100)

    for a in all_subs["price"]:
        opts.append(discord.SelectOption(
            label=truncate_label(f"[股價] {a.company_name}", 100),
            value=f"price:{a.channel_id}:{a.company_id}",
            description=_desc(a.channel_id),
        ))
    for t in all_subs["target"]:
        sym = "≥" if t.direction == "above" else "≤"
        opts.append(discord.SelectOption(
            label=truncate_label(f"[到價] {t.company_name} {sym}${fmt_num(t.target_price)}", 100),
            value=f"target:{t.channel_id}:{t.id}",
            description=_desc(t.channel_id, f"#{t.id}"),
        ))
    for o in all_subs["order"]:
        w = ORDER_WATCH_LABEL.get(o.watch_type, o.watch_type)
        opts.append(discord.SelectOption(
            label=truncate_label(f"[掛單] {o.company_name}", 100),
            value=f"order:{o.channel_id}:{o.company_id}",
            description=_desc(o.channel_id, w),
        ))
    for tr in all_subs["trade"]:
        min_s = f"≥${fmt_num(tr.min_total)}" if tr.min_total > 0 else "全部"
        opts.append(discord.SelectOption(
            label=truncate_label(f"[成交] {tr.company_name}", 100),
            value=f"trade:{tr.channel_id}:{tr.company_id}",
            description=_desc(tr.channel_id, min_s),
        ))
    for s in all_subs["scheduled"]:
        opts.append(discord.SelectOption(
            label=truncate_label(f"[定時] {s.company_name}", 100),
            value=f"sched:{s.channel_id}:{s.company_id}",
            description=_desc(s.channel_id, f"每 {_fmt_interval_label(s.interval_minutes)}"),
        ))
    for f in all_subs["foundation"]:
        opts.append(discord.SelectOption(
            label="[新創] 新創計畫即時通知",
            value=f"found:{f.channel_id}:all",
            description=_desc(f.channel_id),
        ))
    for fi in all_subs["foundation_invest"]:
        opts.append(discord.SelectOption(
            label=truncate_label(f"[新創投資] {fi.company_name}", 100),
            value=f"finv:{fi.channel_id}:{fi.foundation_id}",
            description=_desc(fi.channel_id),
        ))
    for m in all_subs["market_event"]:
        meta = MARKET_EVENT_META.get(m.event_type, {})
        lbl = str(meta.get("short") or m.event_type)
        opts.append(discord.SelectOption(
            label=truncate_label(f"[市場事件] {lbl}", 100),
            value=f"mkt:{m.channel_id}:{m.event_type}",
            description=_desc(m.channel_id),
        ))
    for v in all_subs["vip"]:
        lbl = v.company_name if v.scope == "company" else VIP_ALERT_SCOPE_LABEL.get(v.scope, v.scope)
        opts.append(discord.SelectOption(
            label=truncate_label(f"[VIP] {lbl}", 100),
            value=f"vip:{v.channel_id}:{v.scope}:{v.company_id}",
            description=_desc(v.channel_id),
        ))
    return opts


class CrossChannelUnsubscribeView(discord.ui.View):
    """跨伺服器／跨頻道個人訂閱分頁多選退訂面板（僅私密顯示）。"""

    PAGE_SIZE = 25

    def __init__(
        self,
        owner_id: int,
        options: list[discord.SelectOption],
        *,
        page: int = 0,
        channel_labels: dict[int, str] | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.owner_id = int(owner_id)
        self.all_options = list(options)
        self._channel_labels = channel_labels
        self.total_pages = max(1, (len(self.all_options) + self.PAGE_SIZE - 1) // self.PAGE_SIZE) if self.all_options else 0
        self.page = max(0, min(int(page), self.total_pages - 1)) if self.total_pages else 0

        if self.all_options:
            start = self.page * self.PAGE_SIZE
            page_opts = self.all_options[start : start + self.PAGE_SIZE]
            ph = "選取要跨頻道取消的訂閱（可多選）…"
            if self.total_pages > 1:
                ph = f"{ph}（第 {self.page + 1}/{self.total_pages} 頁）"
            sel = discord.ui.Select(
                placeholder=truncate_label(ph, 150),
                min_values=1,
                max_values=len(page_opts),
                options=page_opts,
                row=0,
            )
            sel.callback = self._on_select
            self.add_item(sel)

        if self.all_options and self.total_pages > 1:
            prev_btn = discord.ui.Button(
                label="⬅️ 上一頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page <= 0),
                row=1,
            )
            prev_btn.callback = self._on_prev
            self.add_item(prev_btn)

            page_btn = discord.ui.Button(
                label=f"第 {self.page + 1} / {self.total_pages} 頁（共 {len(self.all_options)} 項）",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=1,
            )
            self.add_item(page_btn)

            next_btn = discord.ui.Button(
                label="下一頁 ➡️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page >= self.total_pages - 1),
                row=1,
            )
            next_btn.callback = self._on_next
            self.add_item(next_btn)

    async def _switch_page(self, interaction: discord.Interaction, new_page: int) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("⛔ 僅限開啟此面板的使用者操作。", ephemeral=True)
            return
        new_view = CrossChannelUnsubscribeView(
            self.owner_id,
            self.all_options,
            page=new_page,
            channel_labels=self._channel_labels,
        )
        await interaction.response.edit_message(view=new_view)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        await self._switch_page(interaction, self.page - 1)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        await self._switch_page(interaction, self.page + 1)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("⛔ 僅限開啟此面板的使用者操作。", ephemeral=True)
            return

        values = interaction.data.get("values", []) if isinstance(interaction.data, dict) else []
        parsed_items: list[tuple[str, int, str]] = []
        for raw in values:
            parts = str(raw).split(":", 2)
            if len(parts) < 3:
                continue
            kind, ch_raw, key = parts[0], parts[1], parts[2]
            try:
                ch_id = int(ch_raw)
            except ValueError:
                continue
            parsed_items.append((kind, ch_id, key))

        deferred = False
        if hasattr(bot, "_get_foundation_invest_lock"):
            for kind, _ch_id, key in parsed_items:
                if kind == "finv" and bot._get_foundation_invest_lock(key).locked():
                    await interaction.response.defer()
                    deferred = True
                    break

        non_finv_items = [(kind, ch_id, key) for kind, ch_id, key in parsed_items if kind != "finv"]
        finv_items = [(ch_id, key) for kind, ch_id, key in parsed_items if kind == "finv"]

        def _apply_non_finv_removals() -> tuple[int, bool]:
            cnt = 0
            rt = False
            for kind, ch_id, key in non_finv_items:
                ok = False
                if kind == "sched":
                    ok = bot.store.remove_scheduled_sub(ch_id, self.owner_id, key)
                elif kind == "price":
                    ok = bot.store.remove_price_alert(ch_id, self.owner_id, key)
                    rt = rt or ok
                elif kind == "target":
                    try:
                        ok = bot.store.remove_target_price_alert(ch_id, self.owner_id, int(key))
                    except ValueError:
                        ok = False
                    rt = rt or ok
                elif kind == "order":
                    ok = bot.store.remove_order_alert(ch_id, self.owner_id, key)
                    rt = rt or ok
                elif kind == "trade":
                    ok = bot.store.remove_trade_alert(ch_id, self.owner_id, key)
                    rt = rt or ok
                elif kind == "found":
                    ok = bot.store.remove_foundation_alert(ch_id, self.owner_id)
                    rt = rt or ok
                elif kind == "mkt":
                    ok = bot.store.remove_market_event_alert(ch_id, self.owner_id, key)
                    rt = rt or ok
                elif kind == "vip":
                    vparts = key.split(":", 1)
                    vscope = vparts[0]
                    vcid = vparts[1] if len(vparts) > 1 else ""
                    ok = bot.store.remove_vip_alert(ch_id, self.owner_id, vscope, vcid)
                if ok:
                    cnt += 1
            return (cnt, rt)

        removed_count = 0
        need_realtime_sync = False
        if non_finv_items:
            removed_count, need_realtime_sync = await bot._run_db(_apply_non_finv_removals)

        settled_finvest_count = 0
        for ch_id, key in finv_items:
            if hasattr(bot, "remove_foundation_invest_alert_locked"):
                removed_fi, settled_fi = await bot.remove_foundation_invest_alert_locked(
                    ch_id,
                    self.owner_id,
                    key,
                )
                if removed_fi:
                    removed_count += 1
                    need_realtime_sync = True
                elif settled_fi:
                    settled_finvest_count += 1
            elif await bot._run_db(bot.store.remove_foundation_invest_alert, ch_id, self.owner_id, key):
                removed_count += 1
                need_realtime_sync = True

        if need_realtime_sync:
            try:
                await bot.sync_realtime_watchers()
            except Exception as exc:
                bot._watchers_sync_dirty = True
                log.warning("跨頻道退訂後同步即時監控失敗，已標記背景重試: %s", exc)

        new_embed = await asyncio.to_thread(
            build_user_cross_channel_embed,
            bot.store,
            self.owner_id,
            channel_labels=self._channel_labels,
        )
        new_opts = await asyncio.to_thread(
            build_cross_channel_unsubscribe_options,
            bot.store,
            self.owner_id,
            channel_labels=self._channel_labels,
        )
        new_view = (
            CrossChannelUnsubscribeView(
                self.owner_id,
                new_opts,
                page=self.page,
                channel_labels=self._channel_labels,
            )
            if new_opts
            else None
        )
        notes: list[str] = []
        if removed_count > 0:
            notes.append(f"✅ 已成功跨頻道取消 **`{removed_count}`** 筆訂閱。")
        if settled_finvest_count > 0:
            notes.append(f"ℹ️ 有 **`{settled_finvest_count}`** 筆新創投資追蹤剛完成結算並已自動清理。")
        if not notes:
            notes.append("ℹ️ 選取的訂閱已不存在或已被取消。")
        note = "\n".join(notes)
        if deferred:
            await interaction.edit_original_response(content=note, embed=new_embed, view=new_view)
        else:
            await interaction.response.edit_message(content=note, embed=new_embed, view=new_view)
