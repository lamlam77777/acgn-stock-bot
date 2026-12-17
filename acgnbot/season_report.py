from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, cast

import discord

from acgnbot.charts import build_season_report_chart_message
from acgnbot.logsetup import log
from acgnbot.formatting import (
    _ejson_unix_sec,
    _set_timed_footer,
    fmt_num,
    escape_markdown_link_label,
    format_user_display,
    is_special_account_id,
)
from ddp_client import BASE_URL

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


SEASON_REPORT_TABS = {
    "profit": ("💰 公司營利排行", discord.Color.gold()),
    "price": ("🔥 熱門交易排行", discord.Color.blue()),
    "value": ("🏢 公司市值排行", discord.Color.teal()),
    "capital": ("🏦 公司資本額排行", discord.Color.purple()),
    "wealth": ("👑 玩家財富排行", discord.Color.orange()),
}


def build_season_report_embed(
    season_doc: dict,
    report: dict[str, list[dict]],
    company_names: dict[str, str],
    user_names: dict[str, str],
    tab: str = "profit",
    page: int = 0,
    page_size: int = 10,
) -> discord.Embed:
    sid = season_doc.get("_id", "")
    begin_sec = _ejson_unix_sec(season_doc.get("beginDate"))
    end_sec = _ejson_unix_sec(season_doc.get("endDate"))
    period_txt = (
        f"<t:{begin_sec}:d> <t:{begin_sec}:T> ～ <t:{end_sec}:d> <t:{end_sec}:T>"
        if (begin_sec and end_sec)
        else f"季度 `{sid}`"
    )

    tab_title, tab_color = SEASON_REPORT_TABS.get(tab, SEASON_REPORT_TABS["profit"])
    all_rows = report.get(tab, [])
    total_rows = len(all_rows)
    total_pages = max(1, (total_rows + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    start_idx = page * page_size
    rows = all_rows[start_idx : start_idx + page_size]

    lines = []
    if tab == "wealth":
        for idx, r in enumerate(rows, start=start_idx + 1):
            uid = r.get("userId", "")
            uname = format_user_display(
                uid,
                user_names.get(uid),
                fsc_member_ids=bot.fsc_member_ids,
                user_roles_map=bot.user_roles_map,
                custom_display_names=getattr(bot, "bound_display_names", None),
            )
            money = int(r.get("money") or 0)
            stocks_val = int(r.get("stocksValue") or 0)
            total = money + stocks_val
            lines.append(
                f"{idx}. [{escape_markdown_link_label(uname)}]({BASE_URL}/accountInfo/{uid}) — 總財富 **`${fmt_num(total)}`**"
                f"（現金 `${fmt_num(money)}`｜持股 `${fmt_num(stocks_val)}`）"
            )
    elif tab == "profit":
        for idx, r in enumerate(rows, start=start_idx + 1):
            cid = r.get("companyId", "")
            cname = company_names.get(cid) or cid[:8]
            profit = float(r.get("profit") or 0)
            rel = int(r.get("totalRelease") or 0)
            eps = (profit / rel) if rel > 0 else 0.0
            avg_p = r.get("avgPrice")
            p2e = r.get("priceToEarn")
            extra = f"｜均價 `${fmt_num(avg_p, 1)}`" if avg_p is not None else ""
            if p2e is not None:
                extra += f"｜益本比 `{float(p2e) * 100:.1f}%`"
            lines.append(
                f"{idx}. [{cname}]({BASE_URL}/company/detail/{cid}) — 營利 **`${fmt_num(profit)}`**"
                f"（每股 `{fmt_num(eps, 2)}`{extra}）"
            )
    elif tab == "price":
        for idx, r in enumerate(rows, start=start_idx + 1):
            cid = r.get("companyId", "")
            cname = company_names.get(cid) or cid[:8]
            deal_money = int(r.get("totalDealMoney") or 0)
            deal_amt = int(r.get("totalDealAmount") or 0)
            prod_profit = int(r.get("productProfit") or 0)
            total_money = deal_money + prod_profit
            lines.append(
                f"{idx}. [{cname}]({BASE_URL}/company/detail/{cid}) — 總金額 **`${fmt_num(total_money)}`**"
                f"（成交 `${fmt_num(deal_money)}`／`{fmt_num(deal_amt)}` 股｜產品營利 `${fmt_num(prod_profit)}`）"
            )
    elif tab == "value":
        for idx, r in enumerate(rows, start=start_idx + 1):
            cid = r.get("companyId", "")
            cname = company_names.get(cid) or cid[:8]
            last_p = int(r.get("lastPrice") or 0)
            rel = int(r.get("totalRelease") or 0)
            total_val = int(r.get("totalValue") or 0) or (last_p * rel)
            lines.append(
                f"{idx}. [{cname}]({BASE_URL}/company/detail/{cid}) — 總市值 **`${fmt_num(total_val)}`**"
                f"（最後價 `${fmt_num(last_p)}` × `{fmt_num(rel)}` 股）"
            )
    elif tab == "capital":
        for idx, r in enumerate(rows, start=start_idx + 1):
            cid = r.get("companyId", "")
            cname = company_names.get(cid) or cid[:8]
            lines.append(
                f"{idx}. [{cname}]({BASE_URL}/company/detail/{cid}) — 資本額 **`${fmt_num(r.get('capital'))}`**"
                f"（總市值 `${fmt_num(r.get('totalValue'))}`）"
            )

    body = "\n".join(lines) if lines else "本季度尚無此排行榜資料"
    if len(body) > 4000:
        body = body[:3990] + "\n…"

    rank_range = (
        f"第 {start_idx + 1}～{start_idx + len(rows)} 名／共 {total_rows} 筆"
        if rows
        else "無資料"
    )
    embed = discord.Embed(
        title=f"📊 商業季度報告 — {tab_title}",
        url=f"{BASE_URL}/seasonalReport/{sid}" if sid else BASE_URL,
        description=f"季度區間：{period_txt}（{rank_range}）\n\n{body}",
        color=tab_color,
    )
    _set_timed_footer(embed, f"Season ID: {sid}｜第 {page + 1} / {total_pages} 頁")
    return embed


class SeasonReportView(discord.ui.View):
    """商業季度報告五合一互動分頁面板（支援五榜切換＋上下頁翻閱全部排名）。"""

    def __init__(
        self,
        season_doc: dict,
        report: dict[str, list[dict]],
        company_names: dict[str, str],
        user_names: dict[str, str],
        active_tab: str = "profit",
        page: int = 0,
        page_size: int = 10,
    ) -> None:
        super().__init__(timeout=300)
        self.season_doc = season_doc
        self.report = report
        self.company_names = company_names
        self.user_names = user_names
        self.active_tab = active_tab
        self.page_size = page_size

        total_rows = len(report.get(active_tab, []))
        self.total_pages = max(1, (total_rows + page_size - 1) // page_size)
        self.page = max(0, min(page, self.total_pages - 1))

        # Row 0–1：五張排行榜切換按鈕（同類分頁集中 3+2）
        btn_specs = [
            ("profit", "營利排行"),
            ("price", "熱門排行"),
            ("value", "市值排行"),
            ("capital", "資本額排行"),
            ("wealth", "大富翁排行"),
        ]
        for idx, (key, label) in enumerate(btn_specs):
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary if key == active_tab else discord.ButtonStyle.secondary,
                row=0 if idx < 3 else 1,
            )
            btn.callback = self._make_tab_callback(key)
            self.add_item(btn)

        # Row 2：圖表功能獨立一列
        btn_chart = discord.ui.Button(
            label="📊 Top 10 圖表",
            style=discord.ButtonStyle.primary,
            row=2,
        )
        btn_chart.callback = self._on_top10_chart
        self.add_item(btn_chart)

        # Row 3：上下頁分頁按鈕統一置於最底
        btn_prev = discord.ui.Button(
            label="◀️ 上一頁",
            style=discord.ButtonStyle.secondary,
            disabled=(self.page <= 0),
            row=3,
        )
        btn_prev.callback = self._make_page_callback(self.page - 1)
        self.add_item(btn_prev)

        btn_indicator = discord.ui.Button(
            label=f"第 {self.page + 1} / {self.total_pages} 頁",
            style=discord.ButtonStyle.secondary,
            disabled=True,
            row=3,
        )
        self.add_item(btn_indicator)

        btn_next = discord.ui.Button(
            label="下一頁 ▶️",
            style=discord.ButtonStyle.secondary,
            disabled=(self.page >= self.total_pages - 1),
            row=3,
        )
        btn_next.callback = self._make_page_callback(self.page + 1)
        self.add_item(btn_next)

    async def _ensure_page_names(self, tab: str, page: int) -> None:
        """翻到後面頁面時自動補查尚未解析的公司或玩家名稱。"""
        start = page * self.page_size
        slice_rows = self.report.get(tab, [])[start : start + self.page_size]
        if tab == "wealth":
            missing_uids = [
                r["userId"]
                for r in slice_rows
                if r.get("userId")
                and r["userId"] not in self.user_names
                and not is_special_account_id(r["userId"])
            ]
            if missing_uids:
                infos = await asyncio.gather(*(bot.api.get_user_info_http(u) for u in missing_uids))
                for u, info in zip(missing_uids, infos):
                    uname = (info or {}).get("name")
                    self.user_names[u] = uname or u[:8]
                    if uname:
                        await bot._run_db(bot.store.upsert_user, user_id=u, name=uname)
        else:
            missing_cids = [
                r["companyId"]
                for r in slice_rows
                if r.get("companyId") and r["companyId"] not in self.company_names
            ]
            if missing_cids:
                infos = await asyncio.gather(*(bot.api.get_company_info_http(c) for c in missing_cids))
                for c, info in zip(missing_cids, infos):
                    self.company_names[c] = (info or {}).get("companyName") or c[:8]

    def _make_tab_callback(self, target_tab: str):
        async def _callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            await self._ensure_page_names(target_tab, 0)
            embed = build_season_report_embed(
                self.season_doc,
                self.report,
                self.company_names,
                self.user_names,
                tab=target_tab,
                page=0,
                page_size=self.page_size,
            )
            view = SeasonReportView(
                self.season_doc,
                self.report,
                self.company_names,
                self.user_names,
                active_tab=target_tab,
                page=0,
                page_size=self.page_size,
            )
            await interaction.edit_original_response(embed=embed, view=view)

        return _callback

    def _make_page_callback(self, target_page: int):
        async def _callback(interaction: discord.Interaction) -> None:
            await interaction.response.defer()
            await self._ensure_page_names(self.active_tab, target_page)
            embed = build_season_report_embed(
                self.season_doc,
                self.report,
                self.company_names,
                self.user_names,
                tab=self.active_tab,
                page=target_page,
                page_size=self.page_size,
            )
            view = SeasonReportView(
                self.season_doc,
                self.report,
                self.company_names,
                self.user_names,
                active_tab=self.active_tab,
                page=target_page,
                page_size=self.page_size,
            )
            await interaction.edit_original_response(embed=embed, view=view)

        return _callback


    async def _on_top10_chart(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        try:
            await self._ensure_page_names(self.active_tab, 0)
            embed, file = await build_season_report_chart_message(
                self.season_doc,
                self.report,
                self.company_names,
                self.user_names,
                tab=self.active_tab,
            )
            chart_view = SeasonReportChartView(
                self.season_doc,
                self.report,
                self.company_names,
                self.user_names,
                active_tab=self.active_tab,
                requester_id=interaction.user.id,
            )
            await interaction.followup.send(embed=embed, file=file, view=chart_view)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("產生商業季報 Top 10 圖表失敗 (%s): %s", err_id, exc)
            await interaction.followup.send(
                f"產生季報圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                ephemeral=True,
            )


class SeasonReportChartView(discord.ui.View):
    """商業季度報告 Top 10 圖表五榜即時切換面板。"""

    def __init__(
        self,
        season_doc: dict,
        report: dict[str, list[dict]],
        company_names: dict[str, str],
        user_names: dict[str, str],
        active_tab: str = "profit",
        requester_id: int | None = None,
    ) -> None:
        super().__init__(timeout=300)
        self.season_doc = season_doc
        self.report = report
        self.company_names = company_names
        self.user_names = user_names
        self.active_tab = active_tab
        self.requester_id = requester_id

        btn_specs = [
            ("profit", "營利 Top 10"),
            ("price", "熱門 Top 10"),
            ("value", "市值 Top 10"),
            ("capital", "資本額 Top 10"),
            ("wealth", "大富翁 Top 10"),
        ]
        for idx, (key, label) in enumerate(btn_specs):
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary if key == active_tab else discord.ButtonStyle.secondary,
                row=0 if idx < 3 else 1,
            )
            btn.callback = self._make_switch_callback(key)
            self.add_item(btn)

    async def _ensure_top10_names(self, tab: str) -> None:
        slice_rows = (self.report.get(tab) or [])[:10]
        if tab == "wealth":
            missing_uids = [
                r["userId"]
                for r in slice_rows
                if r.get("userId")
                and r["userId"] not in self.user_names
                and not is_special_account_id(r["userId"])
            ]
            if missing_uids:
                infos = await asyncio.gather(*(bot.api.get_user_info_http(u) for u in missing_uids))
                for u, info in zip(missing_uids, infos):
                    uname = (info or {}).get("name")
                    self.user_names[u] = uname or u[:8]
                    if uname:
                        await bot._run_db(bot.store.upsert_user, user_id=u, name=uname)
        else:
            missing_cids = [
                r["companyId"]
                for r in slice_rows
                if r.get("companyId") and r["companyId"] not in self.company_names
            ]
            if missing_cids:
                infos = await asyncio.gather(*(bot.api.get_company_info_http(c) for c in missing_cids))
                for c, info in zip(missing_cids, infos):
                    self.company_names[c] = (info or {}).get("companyName") or c[:8]

    def _make_switch_callback(self, target_tab: str):
        async def _callback(interaction: discord.Interaction) -> None:
            if self.requester_id is not None and interaction.user.id != self.requester_id:
                await interaction.response.send_message(
                    "僅限發起查詢的使用者可切換此圖表。",
                    ephemeral=True,
                )
                return
            await interaction.response.defer()
            try:
                await self._ensure_top10_names(target_tab)
                embed, file = await build_season_report_chart_message(
                    self.season_doc,
                    self.report,
                    self.company_names,
                    self.user_names,
                    tab=target_tab,
                )
                new_view = SeasonReportChartView(
                    self.season_doc,
                    self.report,
                    self.company_names,
                    self.user_names,
                    active_tab=target_tab,
                    requester_id=self.requester_id,
                )
                await interaction.edit_original_response(embed=embed, attachments=[file], view=new_view)
            except ValueError as val_exc:
                await interaction.followup.send(str(val_exc), ephemeral=True)
            except Exception as exc:
                err_id = f"ERR-{secrets.token_hex(3).upper()}"
                log.exception("切換商業季報 Top 10 圖表失敗 (%s): %s", err_id, exc)
                await interaction.followup.send(
                    f"切換季報圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。",
                    ephemeral=True,
                )

        return _callback
