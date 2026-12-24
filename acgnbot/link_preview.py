from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import discord

from acgnbot.company_views import (
    CompanyDashboardView,
    HoldingsActionView,
    build_company_embed,
    build_holdings_embed,
    resolve_company_officers,
)
from acgnbot.formatting import _set_timed_footer, fmt_num
from acgnbot.foundations import (
    FoundationPreviewActionView,
    build_foundation_preview_embed,
)
from acgnbot.logsetup import log
from acgnbot.museum import (
    MuseumPlayerView,
    MuseumStockView,
    MuseumTop3View,
    _resolve_museum_round,
    build_museum_company_embed,
    build_museum_player_embed,
    build_museum_top3_embeds,
)
from ddp_client import MUSEUM_BASE_URL

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


async def build_acgn_link_previews(
    links: list[tuple[str, str]],
    requester_id: int | None = None,
    max_items: int = 3,
) -> tuple[list[discord.Embed], discord.ui.View | None, list[str]]:
    """批次解析 acgn-stock.com 連結並產出預覽 Embeds（單筆公司／玩家附互動視圖）。"""
    selected = links[:max_items]
    embeds: list[discord.Embed] = []
    view: discord.ui.View | None = None
    notes: list[str] = []
    single_mode = len(selected) == 1

    if len(links) > max_items:
        notes.append(f"訊息內含 {len(links)} 個連結，僅顯示前 {max_items} 個預覽。")

    for kind, item_id in selected:
        try:
            if kind == "company":
                data = await bot.api.get_company_detail(item_id, use_cache=True)
                if not data:
                    notes.append(f"找不到公司 `{item_id}`。")
                    continue
                cid = data["_id"]
                vip_extra, (chair_disp, mgr_disp) = await asyncio.gather(
                    bot.api.get_company_vip_extra_shares(cid),
                    resolve_company_officers(bot.api, bot.store, data),
                )

                embeds.append(
                    build_company_embed(
                        data,
                        vip_level=0,
                        vip_extra_shares=vip_extra,
                        bound_position=None,
                        chairman_display=chair_disp,
                        manager_display=mgr_disp,
                    )
                )
                if single_mode and requester_id is not None:
                    view = CompanyDashboardView(
                        company_id=cid,
                        requester_id=requester_id,
                        manual_vip_level=None,
                        active_tab="overview",
                    )

            elif kind == "player":
                embed, err = await build_holdings_embed(bot.api, bot.store, item_id, limit=10)
                if not embed:
                    notes.append(err or f"找不到玩家 `{item_id}`。")
                    continue
                embeds.append(embed)
                if single_mode:
                    view = HoldingsActionView(item_id)

            elif kind == "foundation":
                foundation = bot.realtime.docs["foundations"].get(item_id)
                if not foundation:
                    try:
                        flist = await bot.api.get_all_foundations(use_cache=True)
                    except AttributeError:
                        flist = await bot.api.get_foundation_list(use_cache=True)
                    foundation = next((f for f in flist if str(f.get("_id")) == item_id), None)

                if foundation:
                    f_uid = str(foundation.get("founder") or "")
                    founder_name = ""
                    if f_uid:
                        try:
                            raw_fn = await bot._run_db(bot.store.get_saved_user_name, f_uid)
                            if raw_fn:
                                founder_name = raw_fn
                        except Exception:
                            pass
                        if not founder_name:
                            uinfo = await bot.api.get_user_info_http(f_uid)
                            if uinfo and uinfo.get("name"):
                                founder_name = str(uinfo["name"])
                                await bot._run_db(bot.store.upsert_user, user_id=f_uid, name=founder_name)
                    embeds.append(
                        build_foundation_preview_embed(
                            foundation,
                            founder_name or (f_uid[:8] if f_uid else "未知"),
                        )
                    )
                    if single_mode:
                        view = FoundationPreviewActionView(
                            foundation_id=str(foundation.get("_id") or item_id),
                            company_name=str(foundation.get("companyName") or item_id),
                            foundation=foundation,
                        )
                else:
                    # 若該新創已成功上市，其 _id 會直接沿用為公司 ID，自動補查公司卡片
                    data = await bot.api.get_company_detail(item_id, use_cache=True)
                    if data:
                        cid = data["_id"]
                        vip_extra, (chair_disp, mgr_disp) = await asyncio.gather(
                            bot.api.get_company_vip_extra_shares(cid),
                            resolve_company_officers(bot.api, bot.store, data),
                        )
                        embeds.append(
                            build_company_embed(
                                data,
                                vip_level=0,
                                vip_extra_shares=vip_extra,
                                bound_position=None,
                                chairman_display=chair_disp,
                                manager_display=mgr_disp,
                            )
                        )
                        if single_mode and requester_id is not None:
                            view = CompanyDashboardView(
                                company_id=cid,
                                requester_id=requester_id,
                                manual_vip_level=None,
                                active_tab="overview",
                            )
                    else:
                        notes.append(f"找不到進行中的新創計畫 `{item_id}`（可能已結束或下架）。")
            elif kind == "museum_company":
                rkey, cid = item_id.split(":", 1)
                if hasattr(bot, "get_verified_museum_rounds"):
                    rounds = await bot.get_verified_museum_rounds()
                else:
                    rounds = list(getattr(bot, "museum_rounds", None) or [])
                round_info = _resolve_museum_round(rounds, rkey)
                if not round_info:
                    notes.append(f"找不到博物館歷史賽季 `{rkey}`。")
                    continue
                companies, user_map = await asyncio.gather(
                    bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                    bot.api.get_museum_round_users(round_info["round"], use_cache=True),
                )
                comp = next((c for c in companies if str(c.get("_id") or "") == cid), None)
                if not comp:
                    notes.append(f"在博物館 `{round_info['title']}` 中找不到公司 `{cid}`。")
                    continue
                embeds.append(build_museum_company_embed(round_info, comp, user_map=user_map))
                if single_mode:
                    view = MuseumStockView(
                        round_info,
                        [comp],
                        user_map=user_map,
                        selected_cid=cid,
                        active_tab="overview",
                    )

            elif kind == "museum_player":
                rkey, uid = item_id.split(":", 1)
                if hasattr(bot, "get_verified_museum_rounds"):
                    rounds = await bot.get_verified_museum_rounds()
                else:
                    rounds = list(getattr(bot, "museum_rounds", None) or [])
                round_info = _resolve_museum_round(rounds, rkey)
                if not round_info:
                    notes.append(f"找不到博物館歷史賽季 `{rkey}`。")
                    continue
                companies, user_map, wealth_data, player_detail = await asyncio.gather(
                    bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                    bot.api.get_museum_round_users(round_info["round"], use_cache=True),
                    bot.api.get_museum_round_wealth_rank(round_info["round"], use_cache=True),
                    bot.api.get_museum_player_detail(round_info["round"], uid, use_cache=True),
                )
                player_stocks = player_detail.get("stocks") or []
                player_wealth = player_detail.get("wealth") or {}
                p_emb, p_total_pages = build_museum_player_embed(
                    round_info,
                    uid,
                    user_map=user_map,
                    companies=companies,
                    wealth_data=wealth_data,
                    player_stocks=player_stocks,
                    player_wealth=player_wealth,
                    active_tab="overview",
                    page=0,
                )
                embeds.append(p_emb)
                if single_mode:
                    uname = user_map.get(uid) or uid
                    view = MuseumPlayerView(
                        round_info,
                        [(round_info, uid, uname)],
                        user_map=user_map,
                        companies=companies,
                        wealth_data=wealth_data,
                        player_stocks=player_stocks,
                        player_wealth=player_wealth,
                        selected_uid=uid,
                        selected_round=round_info["round"],
                        active_tab="overview",
                        page=0,
                        total_pages=p_total_pages,
                    )

            elif kind == "museum_round":
                rkey = item_id
                if hasattr(bot, "get_verified_museum_rounds"):
                    rounds = await bot.get_verified_museum_rounds()
                else:
                    rounds = list(getattr(bot, "museum_rounds", None) or [])
                round_info = _resolve_museum_round(rounds, rkey)
                if not round_info:
                    notes.append(f"找不到博物館歷史賽季 `{rkey}`。")
                    continue
                companies, user_map, wealth_data = await asyncio.gather(
                    bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                    bot.api.get_museum_round_users(round_info["round"], use_cache=True),
                    bot.api.get_museum_round_wealth_rank(round_info["round"], use_cache=True),
                )
                if single_mode:
                    embeds.extend(
                        build_museum_top3_embeds(
                            round_info,
                            companies,
                            sort_key="totalValue",
                            user_map=user_map,
                            wealth_data=wealth_data,
                        )
                    )
                    view = MuseumTop3View(
                        round_info,
                        companies,
                        active_tab="totalValue",
                        user_map=user_map,
                        wealth_data=wealth_data,
                    )
                else:
                    top_co = max(companies, key=lambda c: int(c.get("totalValue") or 0), default=None)
                    wealth_rows = (wealth_data or {}).get("rows") or []
                    top_w = wealth_rows[0] if wealth_rows else None
                    r_emb = discord.Embed(
                        title=f"🏛️ 歷史博物館｜{round_info['title']} 賽季總覽",
                        url=f"{MUSEUM_BASE_URL}/{round_info['round']}/seasonalReport/",
                        color=discord.Color.blue(),
                    )
                    r_emb.add_field(name="收錄公司數", value=f"`{fmt_num(len(companies))}` 家", inline=True)
                    if top_co:
                        r_emb.add_field(
                            name="總市值第 1 名",
                            value=f"**{top_co.get('companyName')}** (`${fmt_num(top_co.get('totalValue', 0))}`)",
                            inline=True,
                        )
                    if top_w:
                        r_emb.add_field(
                            name="最終季報大富翁第 1 名",
                            value=f"**{top_w.get('name')}** (`${fmt_num(top_w.get('totalWealth', 0))}`)",
                            inline=False,
                        )
                    _set_timed_footer(r_emb, f"Museum {round_info['round']}｜可使用 /museum_top3 查看完整五榜")
                    embeds.append(r_emb)

        except Exception as exc:
            log.warning("解析 ACGN 連結 (%s:%s) 失敗: %s", kind, item_id, exc)
            notes.append(f"解析 `{item_id}` 時發生錯誤。")

    return embeds, view, notes
