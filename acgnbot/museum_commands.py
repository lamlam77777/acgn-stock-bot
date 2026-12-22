"""商業季報與歷史博物館斜線指令實作模組（Phase 9）。

包含 7 個斜線指令實作：``cmd_season_report``、``cmd_museum_top3``、
``cmd_museum_stock``、``cmd_museum_player``、``cmd_museum_history``、
``cmd_museum_career`` 與 ``cmd_museum_gacha``。遵循嚴格單向相依原則
（執行期禁止 ``import bot``），由 ``bot.py`` 啟動階段透過 ``install(...)``
注入動態 ``get_bot`` 與 Top3 建構器委派函式，以保留測試 monkeypatch 相容性。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands

from acgnbot.ai_storyteller import (
    build_career_story_payload,
    build_history_story_payload,
)
from acgnbot.formatting import _format_safe_error
from acgnbot.fuzzy import (
    search_museum_companies_fuzzy,
    search_museum_players_fuzzy,
)
from acgnbot.museum import (
    MuseumPlayerView,
    MuseumStockView,
    MuseumTop3View as _default_museum_top3_view_cls,
    _resolve_museum_round,
    build_museum_company_embed,
    build_museum_player_embed,
    build_museum_top3_embeds as _default_build_museum_top3_embeds,
    fetch_museum_player_detail_checked,
    fetch_museum_wealth_rank_checked,
    search_museum_companies_across_rounds,
    search_museum_players_across_rounds_with_status,
)
from acgnbot.museum_fun import (
    GACHA_MODE_ALL,
    GACHA_MODE_TOP3,
    MuseumCareerSelectView,
    MuseumGachaView,
    MuseumStoryView,
    build_museum_career_with_data,
    build_museum_history_with_data,
    draw_museum_gacha,
    resolve_museum_career_candidates,
)
from acgnbot.season_report import SeasonReportView, build_season_report_embed
from ddp_client import extract_acgn_links, extract_museum_company_link

if TYPE_CHECKING:
    from bot import ACGNStockBot


def _uninstalled_get_bot() -> ACGNStockBot:
    raise RuntimeError("acgnbot.museum_commands.install() 尚未於 bot.py 完成呼叫")


_get_bot: Callable[[], ACGNStockBot] = _uninstalled_get_bot
_build_museum_top3_embeds: Callable[..., Any] = _default_build_museum_top3_embeds
_museum_top3_view_cls: Callable[..., Any] = _default_museum_top3_view_cls


def install(
    *,
    get_bot: Callable[[], ACGNStockBot],
    build_museum_top3_embeds: Callable[..., Any],
    museum_top3_view_cls: Callable[..., Any],
) -> None:
    """由 bot.py 啟動階段注入執行期 bot 與 Top3 建構器委派函式（避免反向 import bot）。"""
    global _get_bot, _build_museum_top3_embeds, _museum_top3_view_cls
    _get_bot = get_bot
    _build_museum_top3_embeds = build_museum_top3_embeds
    _museum_top3_view_cls = museum_top3_view_cls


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


async def cmd_museum_top3(
    interaction: discord.Interaction,
    round: str | None = None,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        if round:
            rkey = round.strip()
            round_info = _resolve_museum_round(rounds, rkey)
            if not round_info:
                await interaction.followup.send(f"找不到歷史賽季 `{rkey}`，請從下拉選單選取。")
                return
        else:
            round_info = rounds[0]

        companies, user_map, wealth_data = await asyncio.gather(
            bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
            bot.api.get_museum_round_users(round_info["round"], use_cache=True),
            bot.api.get_museum_round_wealth_rank(round_info["round"], use_cache=True),
        )
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢歷史博物館", exc), ephemeral=True)
        return

    embeds = _build_museum_top3_embeds(
        round_info,
        companies,
        sort_key="totalValue",
        user_map=user_map,
        wealth_data=wealth_data,
    )
    view = _museum_top3_view_cls(
        round_info,
        companies,
        active_tab="totalValue",
        user_map=user_map,
        wealth_data=wealth_data,
    )
    await interaction.followup.send(embeds=embeds, view=view)


async def cmd_museum_stock(
    interaction: discord.Interaction,
    company: str,
    round: str | None = None,
) -> None:
    bot = _get_bot()
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        query = company.strip()
        url_parsed = extract_museum_company_link(query)
        r_param = (round or "").strip().lower()
        if url_parsed:
            url_rkey, url_cid = url_parsed
            target_rkey = r_param if (r_param and r_param != "all") else url_rkey
            query = url_cid
        else:
            target_rkey = r_param if (r_param and r_param != "all") else None

        # 單一賽季查詢模式
        if target_rkey:
            round_info = _resolve_museum_round(rounds, target_rkey)
            if not round_info:
                await interaction.followup.send(f"找不到歷史賽季 `{target_rkey}`，請從下拉選單選取。")
                return
            companies, user_map = await asyncio.gather(
                bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                bot.api.get_museum_round_users(round_info["round"], use_cache=True),
            )
            exact_by_id = next((c for c in companies if str(c.get("_id") or "") == query), None)
            if exact_by_id:
                cid = str(exact_by_id.get("_id") or "")
                embed = build_museum_company_embed(round_info, exact_by_id, user_map=user_map)
                view = MuseumStockView(
                    round_info,
                    [exact_by_id],
                    user_map=user_map,
                    selected_cid=cid,
                    active_tab="overview",
                )
                await interaction.followup.send(embed=embed, view=view)
                return

            matches = search_museum_companies_fuzzy(companies, query, limit=25)
            if not matches:
                await interaction.followup.send(
                    f"在歷史博物館 **{round_info['title']}**（`{round_info['round']}`）中找不到符合「{query}」的公司。"
                )
                return

            target = matches[0]
            embed = build_museum_company_embed(round_info, target, user_map=user_map)
            view = MuseumStockView(
                round_info,
                matches,
                user_map=user_map,
                selected_cid=str(target.get("_id") or ""),
                active_tab="overview",
            )
            await interaction.followup.send(embed=embed, view=view)
            return

        # 跨全部歷史賽季模糊搜尋模式
        matches = await search_museum_companies_across_rounds(rounds, query, limit=None)
        if not matches:
            await interaction.followup.send(
                f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到符合「{query}」的公司。"
            )
            return

        target = matches[0]
        first_round = target["_roundInfo"]
        user_map = await bot.api.get_museum_round_users(first_round["round"], use_cache=True)
        embed = build_museum_company_embed(first_round, target, user_map=user_map)
        view = MuseumStockView(
            first_round,
            matches,
            user_map=user_map,
            selected_cid=str(target.get("_id") or ""),
            active_tab="overview",
            selected_round=first_round["round"],
        )
        matched_rounds_cnt = len({m["_roundInfo"]["round"] for m in matches})
        content = (
            f"跨賽季共找到 `{len(matches)}` 筆相似公司（涵蓋 `{matched_rounds_cnt}` 個歷史賽季），已顯示最新／最接近結果："
            if len(matches) > 1
            else None
        )
        await interaction.followup.send(content=content, embed=embed, view=view)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢歷史博物館公司", exc), ephemeral=True)
        return


async def cmd_museum_player(
    interaction: discord.Interaction,
    player: str | None = None,
    round: str | None = None,
) -> None:
    bot = _get_bot()
    raw_query = (player or "").strip()
    url_rkey: str | None = None
    bound_fallback_name: str | None = None
    is_bound_lookup = False
    from_link_uid = False
    if raw_query:
        parsed_links = extract_acgn_links(raw_query)
        for kind, val in parsed_links:
            if kind == "museum_player":
                url_rkey, raw_query = val.split(":", 1)
                from_link_uid = True
                break
            if kind == "player":
                raw_query = val
                from_link_uid = True
                break
    else:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請輸入歷史玩家名稱／User ID，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        raw_query = bound.acgn_user_id
        bound_fallback_name = bound.acgn_user_name
        is_bound_lookup = True

    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        r_param = (round or "").strip().lower()
        target_rkey = r_param if (r_param and r_param != "all") else url_rkey

        # 單一賽季查詢模式
        if target_rkey:
            round_info = _resolve_museum_round(rounds, target_rkey)
            if not round_info:
                await interaction.followup.send(f"找不到歷史賽季 `{target_rkey}`，請從下拉選單選取。")
                return
            async def _fetch_single_round_users(rk: str) -> dict[str, str]:
                if hasattr(bot.api, "get_museum_round_users_strict"):
                    return await bot.api.get_museum_round_users_strict(rk, use_cache=True)
                return await bot.api.get_museum_round_users(rk, use_cache=True)

            try:
                user_map = await _fetch_single_round_users(round_info["round"])
                if not isinstance(user_map, dict):
                    raise RuntimeError("invalid user_map")
            except Exception:
                await interaction.followup.send(
                    f"⚠️ 歷史博物館 **{round_info['title']}** 的玩家名冊讀取失敗，暫無法確認「`{raw_query}`」的紀錄，請稍後重試。"
                )
                return
            companies, (wealth_data, wealth_failed) = await asyncio.gather(
                bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                fetch_museum_wealth_rank_checked(bot.api, round_info["round"]),
            )
            wealth_rows = (wealth_data or {}).get("rows") or []
            is_proven_uid = is_bound_lookup or from_link_uid
            if raw_query in user_map:
                raw_matches = [(raw_query, user_map[raw_query])]
            elif is_proven_uid:
                raw_matches = []
            else:
                raw_matches = search_museum_players_fuzzy(user_map, raw_query, wealth_rows=wealth_rows, limit=25)
            if not raw_matches:
                if is_bound_lookup:
                    disp = bound_fallback_name or raw_query
                    await interaction.followup.send(
                        f"在歷史博物館 **{round_info['title']}** 中找不到你綁定的帳號「**{disp}**」（`{raw_query}`）的紀錄。"
                        "若想以名稱搜尋其他同名帳號，請手動輸入 `player` 參數查詢。"
                    )
                else:
                    await interaction.followup.send(
                        f"在歷史博物館 **{round_info['title']}** 中找不到符合「`{raw_query}`」的玩家。"
                    )
                return

            matches = [(round_info, uid, uname) for uid, uname in raw_matches]
            first_uid = matches[0][1]
            player_detail, detail_failed = await fetch_museum_player_detail_checked(
                bot.api, round_info["round"], first_uid
            )
            player_stocks = player_detail.get("stocks") or []
            player_wealth = player_detail.get("wealth") or {}
            embed, total_pages = build_museum_player_embed(
                round_info,
                first_uid,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                active_tab="overview",
                page=0,
                wealth_fetch_failed=wealth_failed,
                detail_fetch_failed=detail_failed,
            )
            view = MuseumPlayerView(
                round_info,
                matches,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                selected_uid=first_uid,
                selected_round=round_info["round"],
                active_tab="overview",
                page=0,
                total_pages=total_pages,
                wealth_fetch_failed=wealth_failed,
                detail_fetch_failed=detail_failed,
            )
            content = (
                f"共找到 `{len(matches)}` 位相近歷史玩家，已顯示最接近結果（可用下方選單切換）："
                if len(matches) > 1
                else None
            )
            await interaction.followup.send(content=content, embed=embed, view=view)
            return

        # 跨全部歷史賽季搜尋模式（已綁定帳號與玩家網址皆僅限精確 UID，並嚴格區分名冊讀取失敗與查無紀錄）
        is_proven_uid = is_bound_lookup or from_link_uid
        search_res = await search_museum_players_across_rounds_with_status(
            rounds,
            raw_query,
            limit=None,
            exact_id_only=is_proven_uid,
        )
        matches = search_res["matches"]
        failed_rounds = search_res["failed_rounds"]
        total_search_rounds = search_res["total_rounds"]
        succeeded_search_rounds = search_res["succeeded_rounds"]
        if not matches:
            if failed_rounds:
                preview = "、".join(failed_rounds[:5])
                if len(failed_rounds) > 5:
                    preview += f" 等 {len(failed_rounds)} 屆"
                if is_bound_lookup:
                    disp = bound_fallback_name or raw_query
                    await interaction.followup.send(
                        f"⚠️ 歷史博物館部分或全部賽季玩家名冊讀取失敗（成功 `{succeeded_search_rounds}/{total_search_rounds}` 屆；失敗：`{preview}`），"
                        f"暫無法確認你綁定的帳號「**{disp}**」（`{raw_query}`）是否存在紀錄，請稍後重試。"
                    )
                else:
                    await interaction.followup.send(
                        f"⚠️ 歷史博物館部分或全部賽季玩家名冊讀取失敗（成功 `{succeeded_search_rounds}/{total_search_rounds}` 屆；失敗：`{preview}`），"
                        f"暫無法確認是否包含「`{raw_query}`」，請稍後重試。"
                    )
            elif is_bound_lookup:
                disp = bound_fallback_name or raw_query
                await interaction.followup.send(
                    f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到你綁定的帳號「**{disp}**」（`{raw_query}`）的紀錄。"
                    "若想以名稱搜尋其他同名帳號，請手動輸入 `player` 參數查詢。"
                )
            else:
                await interaction.followup.send(
                    f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到符合「`{raw_query}`」的玩家。"
                )
            return

        first_round, first_uid, _ = matches[0]
        companies, user_map, (wealth_data, wealth_failed), (player_detail, detail_failed) = await asyncio.gather(
            bot.api.get_museum_round_companies(first_round["round"], use_cache=True),
            bot.api.get_museum_round_users(first_round["round"], use_cache=True),
            fetch_museum_wealth_rank_checked(bot.api, first_round["round"]),
            fetch_museum_player_detail_checked(bot.api, first_round["round"], first_uid),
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
            wealth_fetch_failed=wealth_failed,
            detail_fetch_failed=detail_failed,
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
            wealth_fetch_failed=wealth_failed,
            detail_fetch_failed=detail_failed,
        )
        content_parts: list[str] = []
        if len(matches) > 1:
            content_parts.append(
                f"跨賽季共找到 `{len(matches)}` 筆相近歷史玩家（涵蓋 `{matched_rounds_cnt}` 個歷史賽季），已顯示最新／最接近結果："
            )
        if failed_rounds:
            preview = "、".join(failed_rounds[:5])
            if len(failed_rounds) > 5:
                preview += f" 等 {len(failed_rounds)} 屆"
            content_parts.append(
                f"⚠️ 注意：另有 `{len(failed_rounds)}/{total_search_rounds}` 屆玩家名冊讀取失敗（`{preview}`），搜尋結果可能不完整。"
            )
        content = "\n".join(content_parts) if content_parts else None
        await interaction.followup.send(content=content, embed=embed, view=view)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢歷史博物館玩家", exc), ephemeral=True)
        return


async def cmd_museum_history(
    interaction: discord.Interaction,
    company: str,
) -> None:
    bot = _get_bot()
    raw_query = (company or "").strip()
    if not raw_query:
        await interaction.response.send_message("請輸入要查詢歷屆身價編年史的角色／公司名稱。", ephemeral=True)
        return

    url_link = extract_museum_company_link(raw_query)
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        canonical_name = raw_query
        if url_link:
            u_rkey, u_cid = url_link
            r_comps = await bot.api.get_museum_round_companies(u_rkey, use_cache=True)
            hit = next((c for c in (r_comps or []) if str(c.get("_id") or "") == u_cid), None)
            if hit and hit.get("companyName"):
                canonical_name = str(hit["companyName"]).strip()
        else:
            matches = await search_museum_companies_across_rounds(rounds, raw_query, limit=15)
            if matches:
                q_cf = raw_query.casefold()
                exact = next(
                    (c for c in matches if str(c.get("companyName") or "").strip().casefold() == q_cf),
                    None,
                )
                picked = exact or matches[0]
                if picked.get("companyName"):
                    canonical_name = str(picked["companyName"]).strip()

        embed, file, story_data = await build_museum_history_with_data(bot.api, rounds, canonical_name)
        await bot._ensure_storyteller_owners_synced(interaction.user.id)
        if getattr(bot, "storyteller", None) and bot.storyteller.can_use(interaction.user.id):
            story_view = MuseumStoryView(
                kind="history",
                subject=str(story_data.get("canonical_name") or canonical_name),
                payload=build_history_story_payload(story_data),
                storyteller=bot.storyteller,
            )
            await interaction.followup.send(embed=embed, file=file, view=story_view)
        else:
            await interaction.followup.send(embed=embed, file=file)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢角色歷屆身價編年史", exc), ephemeral=True)
        return


async def cmd_museum_career(
    interaction: discord.Interaction,
    player: str | None = None,
) -> None:
    bot = _get_bot()
    raw_query = (player or "").strip()
    bound_fallback_name: str | None = None
    is_bound_lookup = False
    from_link_uid = False
    if raw_query:
        for kind, val in extract_acgn_links(raw_query):
            if kind == "museum_player":
                _, raw_query = val.split(":", 1)
                from_link_uid = True
                break
            if kind == "player":
                raw_query = val
                from_link_uid = True
                break
    else:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請輸入歷史玩家名稱／User ID，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        raw_query = bound.acgn_user_id
        bound_fallback_name = bound.acgn_user_name
        is_bound_lookup = True

    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        target_uid = raw_query
        target_name = bound_fallback_name or ""
        # 僅將已綁定帳號或自玩家網址解析出的 ID 視為明確 UID，全程強制精確 UID 匹配
        is_proven_uid = is_bound_lookup or from_link_uid
        search_res = await search_museum_players_across_rounds_with_status(
            rounds,
            raw_query,
            limit=10,
            exact_id_only=is_proven_uid,
            dedupe_by_uid=True,
        )
        matches = search_res["matches"]
        search_failed_rounds = search_res["failed_rounds"]
        # 若為明確 UID 或跨賽季名冊搜尋有部分失敗，不可把非精確 UID 的單一候選自動視為目標身份
        resolved, candidates = resolve_museum_career_candidates(
            matches,
            raw_query,
            require_exact_uid=(is_proven_uid or bool(search_failed_rounds)),
        )
        needs_confirm = (
            resolved is None
            and (
                len(candidates) > 1
                or (len(candidates) == 1 and bool(search_failed_rounds) and not is_proven_uid)
            )
        )
        if needs_confirm:
            preview_lines = [
                f"• **{uname}**（`{uid}`）"
                for _, uid, uname in candidates[:10]
            ]
            partial_note = ""
            if search_failed_rounds:
                f_preview = "、".join(search_failed_rounds[:5])
                if len(search_failed_rounds) > 5:
                    f_preview += f" 等 {len(search_failed_rounds)} 屆"
                partial_note = (
                    f"\n\n⚠️ 另有 `{len(search_failed_rounds)}/{search_res['total_rounds']}` 屆名冊讀取失敗"
                    f"（`{f_preview}`），候選清單可能不完整（未讀取賽季中可能存在其他同名帳號）。"
                )
            if len(candidates) == 1:
                pick_title = "⚠️ 部分名冊讀取失敗，請確認目標玩家"
                pick_lead = (
                    f"關鍵字 `{raw_query}` 在成功讀取的賽季中僅命中以下 1 位帳號，"
                    "請從下方選單確認是否要查詢此 User ID："
                )
            else:
                pick_title = "🔎 找到多位符合的歷史玩家"
                pick_lead = f"關鍵字 `{raw_query}` 命中了多位不同帳號，請從下方選單確認要查詢的玩家："
            pick_embed = discord.Embed(
                title=pick_title,
                description=pick_lead + "\n\n" + "\n".join(preview_lines) + partial_note,
                color=discord.Color.orange() if len(candidates) == 1 else discord.Color.blurple(),
            )
            pick_view = MuseumCareerSelectView(
                owner_id=interaction.user.id,
                rounds=rounds,
                candidates=candidates,
            )
            await interaction.followup.send(embed=pick_embed, view=pick_view)
            return
        if resolved is None and not candidates and search_failed_rounds and not is_proven_uid:
            f_preview = "、".join(search_failed_rounds[:5])
            if len(search_failed_rounds) > 5:
                f_preview += f" 等 {len(search_failed_rounds)} 屆"
            await interaction.followup.send(
                f"⚠️ 歷史博物館部分或全部賽季玩家名冊讀取失敗（成功 `{search_res['succeeded_rounds']}/{search_res['total_rounds']}` 屆；失敗：`{f_preview}`），"
                f"且在成功讀取的賽季中未命中「`{raw_query}`」，暫無法確認是否有跨賽季參賽紀錄，請稍後重試或貼上玩家網址查詢。",
                ephemeral=True,
            )
            return
        if resolved is not None:
            target_uid, target_name = resolved
        elif not target_name:
            target_name = raw_query

        embed, file, career = await build_museum_career_with_data(
            bot.api,
            rounds,
            target_uid,
            player_name=target_name,
        )
        await bot._ensure_storyteller_owners_synced(interaction.user.id)
        story_view = (
            MuseumStoryView(
                kind="career",
                subject=str(career.get("display_name") or target_name),
                payload=build_career_story_payload(career),
                storyteller=bot.storyteller,
            )
            if (getattr(bot, "storyteller", None) and bot.storyteller.can_use(interaction.user.id))
            else None
        )
        if file is not None and story_view is not None:
            await interaction.followup.send(embed=embed, file=file, view=story_view)
        elif file is not None:
            await interaction.followup.send(embed=embed, file=file)
        elif story_view is not None:
            await interaction.followup.send(embed=embed, view=story_view)
        else:
            await interaction.followup.send(embed=embed)
    except ValueError as exc:
        msg = str(exc)
        if is_bound_lookup and "找不到" in msg:
            disp = bound_fallback_name or raw_query
            msg = (
                f"在歷史博物館中找不到你綁定的帳號「**{disp}**」（`{raw_query}`）的跨賽季參賽紀錄。"
                "若想以名稱搜尋其他同名帳號，請手動輸入 `player` 參數查詢。"
            )
        await interaction.followup.send(msg, ephemeral=True)
        return
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢玩家歷屆生涯戰績牆", exc), ephemeral=True)
        return


async def cmd_museum_gacha(
    interaction: discord.Interaction,
    mode: app_commands.Choice[str] | None = None,
) -> None:
    bot = _get_bot()
    chosen_mode = mode.value if mode is not None else GACHA_MODE_ALL
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        embed, meta = await draw_museum_gacha(bot.api, rounds, mode=chosen_mode)
        await bot._ensure_storyteller_owners_synced(interaction.user.id)
        view = MuseumGachaView(
            interaction.user.id,
            rounds,
            mode=chosen_mode,
            last_company_name=str(meta.get("company_name") or ""),
            last_meta=meta,
            storyteller=getattr(bot, "storyteller", None),
        )
        await interaction.followup.send(embed=embed, view=view)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("抽取歷史角色盲盒", exc), ephemeral=True)
        return
