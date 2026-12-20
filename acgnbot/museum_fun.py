"""歷史博物館趣味與跨賽季統計模組（編年史、生涯戰績牆、傳奇角色盲盒）。

遵循單向依賴規範（嚴禁執行期 import bot），透過顯式 install(bot=...) 注入執行期相依，
全部查詢皆建立在本地快取與 museum.acgn-stock.com 靜態資料上，零消耗主站 DDP 額度。
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import random
import time
from collections import Counter
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, cast

import discord

from acgnbot.charts import (
    collect_museum_player_history,
    render_museum_company_trend_chart,
    render_museum_player_trend_chart,
)
from acgnbot.formatting import (
    _format_safe_error,
    _moegirl_search_link,
    _set_timed_footer,
    fmt_num,
    truncate_label,
)
from acgnbot.ai_storyteller import (
    AIStorytellerError,
    build_career_story_payload,
    build_gacha_story_payload,
    build_history_story_payload,
    build_story_embed,
)
from acgnbot.museum import _extract_museum_picture_url, _format_museum_user
from ddp_client import MUSEUM_BASE_URL

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)

GACHA_MODE_ALL = "all"
GACHA_MODE_TOP3 = "top3"
_GACHA_COOLDOWN_SEC = 2.0


log = logging.getLogger("acgn-bot")


def install(*, bot: ACGNStockBot) -> None:
    """注入主 Bot 實例供互動視圖按鈕回呼使用。"""
    globals().update(bot=bot)


def _get_enabled_storyteller() -> Any | None:
    st = getattr(bot, "storyteller", None) if bot is not None else None
    if st is not None and getattr(st, "is_enabled", False):
        return st
    return None


def _fmt_compact_tw(val: float | int) -> str:
    """精簡金額格式化（供編年史與戰績牆欄位排版）。"""
    v = float(val or 0)
    av = abs(v)
    if av >= 1_000_000_000:
        return f"${v / 1_000_000_000:.2f}B"
    if av >= 1_000_000:
        return f"${v / 1_000_000:.2f}M"
    if av >= 10_000:
        return f"${v / 1_000:.1f}K"
    return f"${int(round(v)):,}"


def _rank_medal(rank: int | None) -> str:
    if rank == 1:
        return "🥇"
    if rank == 2:
        return "🥈"
    if rank == 3:
        return "🥉"
    return ""


def _round_label(rinfo: dict[str, Any]) -> str:
    rkey = str(rinfo.get("round") or "")
    num = int(rinfo.get("num") or 0)
    return f"R{num}" if num > 0 else rkey


def _is_valid_museum_company(item: Any) -> bool:
    """驗證博物館公司項目是否具備排行與編年史所需的完整欄位（識別、選填布林 isSeal、股價、有效市值／釋股與營利）。"""
    if not isinstance(item, dict):
        return False
    if not str(item.get("_id") or "").strip():
        return False
    if not str(item.get("companyName") or "").strip():
        return False
    # 真實 museum.acgn-stock.com 的 company-list-data.js 對未查封公司會省略 isSeal 欄位（僅查封時或部分版本帶布林值）
    raw_seal = item.get("isSeal")
    if raw_seal is not None and not isinstance(raw_seal, bool):
        return False
    parsed_nums: dict[str, float] = {}
    non_negative_fields = ("lastPrice", "listPrice", "totalRelease", "totalValue")
    for fk in ("lastPrice", "listPrice", "totalRelease", "totalValue", "profit", "capital"):
        raw_v = item.get(fk)
        if raw_v is None:
            continue
        if isinstance(raw_v, bool):
            return False
        try:
            fv = float(raw_v)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(fv):
            return False
        if fk in non_negative_fields and fv < 0:
            return False
        parsed_nums[fk] = fv
    has_price = "lastPrice" in parsed_nums or "listPrice" in parsed_nums
    tv = parsed_nums.get("totalValue")
    tr = parsed_nums.get("totalRelease")
    has_value_basis = (tv is not None and tv > 0) or (tr is not None and tr >= 0)
    has_profit = "profit" in parsed_nums
    return has_price and has_value_basis and has_profit


def _company_effective_price(company: dict[str, Any]) -> float:
    """一致計算歷史公司有效結算股價（優先 lastPrice，缺漏時回退 listPrice）。"""
    raw = company.get("lastPrice") if company.get("lastPrice") is not None else company.get("listPrice")
    return float(raw or 0)


def _company_effective_total_value(company: dict[str, Any]) -> float:
    """一致計算歷史公司有效總市值（優先 totalValue，缺漏或為 0 時回退股價 × 總釋股）。"""
    tv = float(company.get("totalValue") or 0)
    if tv > 0:
        return tv
    return _company_effective_price(company) * float(company.get("totalRelease") or 0)


def _format_failed_rounds_notice(failed_labels: list[str], total_rounds: int) -> str:
    if not failed_labels:
        return ""
    succeeded = max(0, total_rounds - len(failed_labels))
    preview = "、".join(failed_labels[:5])
    if len(failed_labels) > 5:
        preview += f" 等 {len(failed_labels)} 屆"
    return f"⚠️ 部分賽季資料請求失敗（成功 `{succeeded}/{total_rounds}` 屆；失敗：`{preview}`）"


class _TrackingPlayerHistoryAPI:
    """包覆 Museum API 以追蹤 collect_museum_player_history 期間失敗的賽季，優先呼叫嚴格版介面避免空哨兵掩蓋錯誤。"""

    def __init__(self, api: Any) -> None:
        self._api = api
        self.failed_rounds: set[str] = set()

    async def get_museum_round_wealth_rank(self, round_key: str, use_cache: bool = True) -> dict[str, Any]:
        try:
            if hasattr(self._api, "get_museum_round_wealth_rank_strict"):
                return await self._api.get_museum_round_wealth_rank_strict(round_key, use_cache=use_cache)
            return await self._api.get_museum_round_wealth_rank(round_key, use_cache=use_cache)
        except Exception:
            self.failed_rounds.add(round_key)
            raise

    async def get_museum_round_users(self, round_key: str, use_cache: bool = True) -> dict[str, str]:
        if not hasattr(self._api, "get_museum_round_users_strict") and not hasattr(self._api, "get_museum_round_users"):
            return {}
        try:
            if hasattr(self._api, "get_museum_round_users_strict"):
                return await self._api.get_museum_round_users_strict(round_key, use_cache=use_cache)
            return await self._api.get_museum_round_users(round_key, use_cache=use_cache)
        except Exception:
            self.failed_rounds.add(round_key)
            raise

    async def get_museum_player_detail(
        self,
        round_key: str,
        user_id: str,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        if not hasattr(self._api, "get_museum_player_detail_strict") and not hasattr(self._api, "get_museum_player_detail"):
            return {"stocks": [], "wealth": {}}
        try:
            if hasattr(self._api, "get_museum_player_detail_strict"):
                return await self._api.get_museum_player_detail_strict(round_key, user_id, use_cache=use_cache)
            return await self._api.get_museum_player_detail(round_key, user_id, use_cache=use_cache)
        except Exception:
            self.failed_rounds.add(round_key)
            raise

    async def get_museum_round_companies(self, round_key: str, use_cache: bool = True) -> list[dict[str, Any]]:
        if not hasattr(self._api, "get_museum_round_companies"):
            return []
        try:
            return await self._api.get_museum_round_companies(round_key, use_cache=use_cache)
        except Exception:
            self.failed_rounds.add(round_key)
            raise


def _company_chronicle_title(
    seasons: int,
    top1_cnt: int,
    top3_cnt: int,
    best_value_rank: int | None,
) -> str:
    if top1_cnt >= 2:
        return "👑 跨季傳奇霸主"
    if top1_cnt == 1:
        return "🥇 賽季王者"
    if top3_cnt >= 3:
        return "🔥 殿堂三強常客"
    if seasons >= 10 and (best_value_rank is not None and best_value_rank <= 10):
        return "🏛️ 殿堂級常青樹"
    if seasons >= 8:
        return "🌟 歷屆經典人氣股"
    if top3_cnt >= 1:
        return "✨ 閃耀三強名角"
    if best_value_rank is not None and best_value_rank <= 10:
        return "💎 頂尖藍籌角色"
    return "📜 歷史典藏角色"


def _player_career_title(
    seasons: int,
    top1_cnt: int,
    top3_cnt: int,
    top10_cnt: int,
    chairman_cnt: int,
    founder_cnt: int,
) -> str:
    if top1_cnt >= 2:
        return "👑 歷屆大富翁傳奇"
    if top1_cnt == 1:
        return "🥇 賽季首富"
    if top3_cnt >= 2:
        return "🏆 跨季資本巨頭"
    if chairman_cnt >= 5 or founder_cnt >= 5:
        return "🎩 企業經營教父"
    if top10_cnt >= 3:
        return "💎 頂尖十強常客"
    if top10_cnt >= 1 or seasons >= 8:
        return "⚔️ 歷屆百強老兵"
    if seasons >= 3:
        return "🌟 資深股市旅人"
    return "🌱 歷史見證者"


def _gacha_rarity_and_commentary(
    *,
    value_rank: int,
    price_rank: int,
    profit_rank: int,
    total_companies: int,
    price: float,
    total_release: float,
) -> tuple[str, discord.Color, str]:
    best_rank = min(value_rank, price_rank, profit_rank)
    pct = (value_rank / max(1, total_companies)) if total_companies > 0 else 1.0

    if best_rank == 1:
        rarity = "SSR ✦ 殿堂傳奇"
        color = discord.Color.gold()
    elif best_rank <= 3 or pct <= 0.05:
        rarity = "SR ★ 賽季豪強"
        color = discord.Color.purple()
    elif pct <= 0.25:
        rarity = "R ◆ 人氣中堅"
        color = discord.Color.blue()
    else:
        rarity = "N ◇ 歷史遺珠"
        color = discord.Color.teal()

    if value_rank == 1:
        comment = "稱霸該屆全服的總市值王者，當之無愧的看板傳奇！"
    elif price_rank == 1:
        comment = "該屆單股股價天花板，高不可攀的頂級神股！"
    elif profit_rank == 1:
        comment = "該屆最強印鈔機，分紅與營利表現傲視全場！"
    elif best_rank <= 3:
        comment = "挺進該屆三強殿堂的話題焦點，當年人人搶著卡位！"
    elif price >= 5000 and total_release > 0 and total_release <= 2000:
        comment = "高價低釋股的稀缺精品，籌碼極度集中的收藏標的。"
    elif pct <= 0.15:
        comment = "穩居該屆前段班的人氣藍籌，擁有紮實的市場共識。"
    elif pct <= 0.40:
        comment = "該屆中堅力量，是不少玩家默默布局的潛力名單。"
    else:
        comment = "深藏在歷史博物館角落的時代記憶，值得細細回味。"

    return rarity, color, comment


async def collect_museum_company_chronicle_with_status(
    api: Any,
    rounds: list[dict[str, Any]],
    company_name: str,
) -> dict[str, Any]:
    """跨歷史賽季彙整同名角色的股價、總市值、營利與該屆名次紀錄，並明確區分查詢失敗賽季與無資料賽季。"""
    target_norm = str(company_name or "").strip().casefold()
    valid_rounds = [r for r in (rounds or []) if isinstance(r, dict) and str(r.get("round") or "").strip()]
    if not target_norm or not valid_rounds:
        return {
            "history": [],
            "status": "complete",
            "total_rounds": len(valid_rounds),
            "succeeded_rounds": len(valid_rounds),
            "failed_rounds": [],
        }

    sem = asyncio.Semaphore(4)

    async def _fetch_round(
        rinfo: dict[str, Any],
    ) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
        rkey = str(rinfo.get("round") or "")
        num = int(rinfo.get("num") or 0)
        label = _round_label(rinfo)
        round_meta = {"round": rkey, "num": num, "label": label}
        async with sem:
            try:
                comps = await api.get_museum_round_companies(rkey, use_cache=True)
            except Exception:
                return ("failed", None, round_meta)

        if not isinstance(comps, list):
            return ("failed", None, round_meta)
        valid_comps = [c for c in comps if _is_valid_museum_company(c)]
        has_corrupted = len(valid_comps) < len(comps)
        degraded_meta = round_meta if has_corrupted else None
        matched = [
            c
            for c in valid_comps
            if str(c.get("companyName") or "").strip().casefold() == target_norm
        ]
        if not matched:
            return ("missing", None, degraded_meta)

        matched.sort(
            key=lambda c: (not bool(c.get("isSeal")), _company_effective_total_value(c)),
            reverse=True,
        )
        best = matched[0]
        cid = str(best.get("_id") or "")
        is_seal = bool(best.get("isSeal"))
        price = _company_effective_price(best)
        rel = float(best.get("totalRelease") or 0)
        total_val = _company_effective_total_value(best)
        profit = float(best.get("profit") or 0)
        capital = float(best.get("capital") or 0)

        unsealed = [c for c in valid_comps if not c.get("isSeal")]
        total_unsealed = len(unsealed)
        value_rank: int | None = None
        price_rank: int | None = None
        profit_rank: int | None = None
        if not is_seal and cid and unsealed:
            by_val = sorted(unsealed, key=_company_effective_total_value, reverse=True)
            by_price = sorted(unsealed, key=_company_effective_price, reverse=True)
            by_profit = sorted(unsealed, key=lambda c: float(c.get("profit") or 0), reverse=True)
            for idx, item in enumerate(by_val, start=1):
                if str(item.get("_id") or "") == cid:
                    value_rank = idx
                    break
            for idx, item in enumerate(by_price, start=1):
                if str(item.get("_id") or "") == cid:
                    price_rank = idx
                    break
            for idx, item in enumerate(by_profit, start=1):
                if str(item.get("_id") or "") == cid:
                    profit_rank = idx
                    break

        return (
            "ok",
            {
                "round": rkey,
                "num": num,
                "label": label,
                "title": str(rinfo.get("title") or rkey),
                "company_id": cid,
                "company_name": str(best.get("companyName") or company_name),
                "price": price,
                "total_value": total_val,
                "profit": profit,
                "capital": capital,
                "total_release": rel,
                "is_seal": is_seal,
                "value_rank": value_rank,
                "price_rank": price_rank,
                "profit_rank": profit_rank,
                "total_companies": total_unsealed,
                "chairman": best.get("chairman"),
                "manager": best.get("manager"),
                "founder": best.get("founder"),
                "pic_url": _extract_museum_picture_url(best),
            },
            degraded_meta,
        )

    results = await asyncio.gather(*(_fetch_round(r) for r in valid_rounds))
    history: list[dict[str, Any]] = []
    failed_items: list[dict[str, Any]] = []
    for state, payload, degraded in results:
        if state == "ok" and payload is not None:
            history.append(payload)
        if degraded is not None:
            failed_items.append(degraded)

    history.sort(key=lambda x: (int(x["num"]), str(x["round"])))
    failed_items.sort(key=lambda x: (int(x["num"]), str(x["round"])))
    failed_labels = [str(item["label"]) for item in failed_items]
    total_cnt = len(valid_rounds)
    return {
        "history": history,
        "status": "partial" if failed_labels else "complete",
        "total_rounds": total_cnt,
        "succeeded_rounds": max(0, total_cnt - len(failed_labels)),
        "failed_rounds": failed_labels,
    }


async def collect_museum_company_chronicle(
    api: Any,
    rounds: list[dict[str, Any]],
    company_name: str,
) -> list[dict[str, Any]]:
    """跨歷史賽季彙整同名角色的股價、總市值、營利與該屆名次紀錄（由舊到新排序）。"""
    result = await collect_museum_company_chronicle_with_status(api, rounds, company_name)
    return result["history"]


async def build_museum_history_with_data(
    api: Any,
    rounds: list[dict[str, Any]],
    company_name: str,
) -> tuple[discord.Embed, discord.File, dict[str, Any]]:
    """建立角色「歷屆身價編年史」跨賽季走勢圖、Embed 與純事實摘要資料。"""
    chronicle = await collect_museum_company_chronicle_with_status(api, rounds, company_name)
    history = chronicle["history"]
    failed_rounds: list[str] = chronicle["failed_rounds"]
    total_rounds: int = chronicle["total_rounds"]
    if not history:
        if failed_rounds:
            raise ValueError(
                f"歷史博物館賽季資料請求失敗（失敗 {len(failed_rounds)}/{total_rounds} 屆），"
                f"暫無法確認「{company_name}」的跨賽季紀錄，請稍後重試。"
            )
        raise ValueError(f"歷史博物館中找不到「{company_name}」的跨賽季紀錄。")

    canonical_name = str(history[-1].get("company_name") or company_name).strip()
    png_bytes = await asyncio.to_thread(
        render_museum_company_trend_chart,
        canonical_name,
        history,
    )
    filename = "museum_history.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)

    best_price_rec = max(history, key=lambda h: float(h.get("price") or 0))
    best_value_rec = max(history, key=lambda h: float(h.get("total_value") or 0))
    ranked_vals = [h for h in history if h.get("value_rank") is not None]
    best_rank_rec = min(ranked_vals, key=lambda h: int(h["value_rank"])) if ranked_vals else None
    top1_cnt = sum(1 for h in ranked_vals if int(h["value_rank"]) == 1)
    top3_cnt = sum(1 for h in ranked_vals if int(h["value_rank"]) <= 3)
    seal_cnt = sum(1 for h in history if h.get("is_seal"))

    badge = _company_chronicle_title(
        seasons=len(history),
        top1_cnt=top1_cnt,
        top3_cnt=top3_cnt,
        best_value_rank=int(best_rank_rec["value_rank"]) if best_rank_rec else None,
    )

    latest = history[-1]
    latest_url = (
        f"{MUSEUM_BASE_URL}/{latest['round']}/company/detail/{latest['company_id']}"
        if latest.get("company_id")
        else f"{MUSEUM_BASE_URL}/{latest['round']}/"
    )

    # 僅查詢最新一屆與巔峰市值屆的用戶名冊（多為快取命中）
    user_maps: dict[str, dict[str, str]] = {}
    if hasattr(api, "get_museum_round_users"):
        rkeys_to_lookup = list(dict.fromkeys([latest["round"], best_value_rec["round"]]))
        for rk in rkeys_to_lookup:
            try:
                umap = await api.get_museum_round_users(rk, use_cache=True)
                if isinstance(umap, dict):
                    user_maps[rk] = umap
            except Exception:
                user_maps[rk] = {}

    desc_lines = [
        f"**{badge}**｜橫跨 `{len(history)}` 屆歷史賽季"
        f"（`{history[0]['label']}` ～ `{history[-1]['label']}`）"
    ]
    if failed_rounds:
        desc_lines.append(_format_failed_rounds_notice(failed_rounds, total_rounds))

    embed = discord.Embed(
        title=f"📜 {canonical_name} — 歷屆身價編年史",
        url=latest_url,
        description="\n".join(desc_lines),
        color=discord.Color.gold() if top3_cnt > 0 else discord.Color.blue(),
        timestamp=datetime.now(timezone.utc),
    )

    # 找最新有頭像的賽季作縮圖
    thumb_url = next((h["pic_url"] for h in reversed(history) if h.get("pic_url")), None)
    if thumb_url:
        embed.set_thumbnail(url=thumb_url)

    overview_lines = [
        f"• 最高結算股價：**`${fmt_num(best_price_rec['price'])}`**（`{best_price_rec['label']}`）",
        f"• 最高結算市值：**`${fmt_num(best_value_rec['total_value'])}`**（`{best_value_rec['label']}`）",
    ]
    if best_rank_rec is not None:
        medal = _rank_medal(int(best_rank_rec["value_rank"]))
        overview_lines.append(
            f"• 最佳市值名次：**`#{best_rank_rec['value_rank']}`** {medal}（`{best_rank_rec['label']}`"
            f"／共 `{best_rank_rec['total_companies']}` 家）｜市值前 3 名：`{top3_cnt}` 次"
        )
    if seal_cnt > 0:
        overview_lines.append(f"• 歷史查封紀錄：`{seal_cnt}` 屆")

    peak_chair = _format_museum_user(
        best_value_rec.get("chairman"),
        best_value_rec["round"],
        user_maps.get(best_value_rec["round"]),
    )
    latest_chair = _format_museum_user(
        latest.get("chairman"),
        latest["round"],
        user_maps.get(latest["round"]),
    )
    overview_lines.append(f"• 巔峰屆董事長：{peak_chair}（`{best_value_rec['label']}`）｜最新屆：{latest_chair}")
    embed.add_field(name="🏆 歷屆生涯總覽", value="\n".join(overview_lines), inline=False)

    # 精選代表賽季時間軸（必含巔峰股價／市值屆 + 最近 5 屆，按賽季由舊到新）
    selected_rounds: dict[str, dict[str, Any]] = {}
    for rec in (best_price_rec, best_value_rec):
        selected_rounds[rec["round"]] = rec
    for rec in history[-5:]:
        selected_rounds[rec["round"]] = rec
    timeline = sorted(selected_rounds.values(), key=lambda h: (int(h["num"]), str(h["round"])))

    tl_lines: list[str] = []
    for rec in timeline:
        rk = rec["round"]
        cid = rec.get("company_id") or ""
        r_link = f"[{rec['label']}]({MUSEUM_BASE_URL}/{rk}/company/detail/{cid})" if cid else f"`{rec['label']}`"
        if rec.get("is_seal"):
            rank_txt = "🚫 已查封"
        elif rec.get("value_rank") is not None:
            m = _rank_medal(int(rec["value_rank"]))
            rank_txt = f"市值 `#{rec['value_rank']}`{(' ' + m) if m else ''}"
        else:
            rank_txt = "市值 `—`"
        tl_lines.append(
            f"• {r_link}：股價 `{_fmt_compact_tw(rec['price'])}`｜市值 `{_fmt_compact_tw(rec['total_value'])}`｜{rank_txt}"
        )
    embed.add_field(
        name=f"📈 代表與近期賽季（共 {len(history)} 屆）",
        value="\n".join(tl_lines),
        inline=False,
    )

    embed.set_image(url=f"attachment://{filename}")
    footer_note = (
        f"ACGN 歷史博物館編年史（部分資料不完整：成功 {chronicle['succeeded_rounds']}/{total_rounds} 屆）"
        if failed_rounds
        else "ACGN 歷史博物館編年史｜資料來源 museum.acgn-stock.com"
    )
    _set_timed_footer(embed, footer_note)
    story_data = {
        "canonical_name": canonical_name,
        "history": history,
        "peak_price": float(best_price_rec.get("price") or 0),
        "peak_price_label": str(best_price_rec.get("label") or ""),
        "peak_value": float(best_value_rec.get("total_value") or 0),
        "peak_value_label": str(best_value_rec.get("label") or ""),
        "best_value_rank": int(best_rank_rec["value_rank"]) if best_rank_rec is not None else None,
        "best_value_rank_label": str(best_rank_rec.get("label") or "") if best_rank_rec is not None else "",
        "top3_count": top3_cnt,
        "seal_count": seal_cnt,
        "status": chronicle.get("status", "complete"),
        "failed_rounds": failed_rounds,
    }
    return embed, file, story_data


async def build_museum_history_message(
    api: Any,
    rounds: list[dict[str, Any]],
    company_name: str,
) -> tuple[discord.Embed, discord.File]:
    """建立角色「歷屆身價編年史」跨賽季走勢圖與統計 Embed。"""
    embed, file, _ = await build_museum_history_with_data(api, rounds, company_name)
    return embed, file


async def collect_museum_player_career(
    api: Any,
    rounds: list[dict[str, Any]],
    user_id: str,
    player_name: str = "",
) -> dict[str, Any]:
    """跨歷史賽季彙整玩家財富排名、經營職位（董事長／經理／創辦人）與全賽季常駐愛股，並追蹤查詢失敗賽季。"""
    uid_target = str(user_id or "").strip()
    name_target = str(player_name or "").strip()
    display_name = name_target or uid_target or "未知玩家"
    valid_rounds = [r for r in (rounds or []) if isinstance(r, dict) and str(r.get("round") or "").strip()]
    round_meta_map: dict[str, tuple[int, str]] = {
        str(r["round"]): (int(r.get("num") or 0), _round_label(r)) for r in valid_rounds
    }

    tracking_api = _TrackingPlayerHistoryAPI(api)
    history = await collect_museum_player_history(tracking_api, valid_rounds, uid_target, player_name=name_target)

    # 掃描各屆公司名冊統計董事長／經理／創辦人紀錄（本地快取，零 DDP 消耗）
    sem = asyncio.Semaphore(4)
    chairman_counter: Counter[str] = Counter()
    manager_counter: Counter[str] = Counter()
    founder_counter: Counter[str] = Counter()
    officer_rounds: list[dict[str, Any]] = []
    failed_company_rkeys: set[str] = set()

    async def _scan_officers(rinfo: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str], list[str]]:
        rkey = str(rinfo.get("round") or "")
        if not rkey or not uid_target or not hasattr(api, "get_museum_round_companies"):
            return (rinfo, [], [], [])
        async with sem:
            try:
                comps = await api.get_museum_round_companies(rkey, use_cache=True)
            except Exception:
                failed_company_rkeys.add(rkey)
                return (rinfo, [], [], [])
        if not isinstance(comps, list):
            failed_company_rkeys.add(rkey)
            return (rinfo, [], [], [])
        ch_list: list[str] = []
        mg_list: list[str] = []
        fd_list: list[str] = []
        for c in comps:
            if not _is_valid_museum_company(c):
                failed_company_rkeys.add(rkey)
                continue
            cname = str(c.get("companyName") or c.get("_id") or "").strip()
            if not cname:
                continue
            if str(c.get("chairman") or "") == uid_target:
                ch_list.append(cname)
            if str(c.get("manager") or "") == uid_target:
                mg_list.append(cname)
            if str(c.get("founder") or "") == uid_target:
                fd_list.append(cname)
        return (rinfo, ch_list, mg_list, fd_list)

    chairman_seasons = 0
    manager_seasons = 0
    officer_results = await asyncio.gather(*(_scan_officers(r) for r in valid_rounds))
    for rinfo, ch_list, mg_list, fd_list in officer_results:
        if ch_list or mg_list or fd_list:
            officer_rounds.append(rinfo)
        if ch_list:
            chairman_seasons += 1
        if mg_list:
            manager_seasons += 1
        chairman_counter.update(ch_list)
        manager_counter.update(mg_list)
        founder_counter.update(fd_list)

    # 統計全部參賽賽季的歷屆常駐愛股（透過 Semaphore 控制併發與記憶體上限）
    participated_rkeys: list[tuple[int, str]] = []
    seen_rk: set[str] = set()
    for h in history:
        rk = str(h.get("round") or "")
        if rk and rk not in seen_rk:
            seen_rk.add(rk)
            participated_rkeys.append((int(h.get("num") or 0), rk))
    for rinfo in officer_rounds:
        rk = str(rinfo.get("round") or "")
        if rk and rk not in seen_rk:
            seen_rk.add(rk)
            participated_rkeys.append((int(rinfo.get("num") or 0), rk))
    participated_rkeys.sort(key=lambda x: (x[0], x[1]), reverse=True)
    all_participated_rkeys = [rk for _, rk in participated_rkeys]

    stock_round_counts: Counter[str] = Counter()
    stock_max_shares: dict[str, int] = {}
    failed_stock_rkeys: set[str] = set()
    if uid_target and all_participated_rkeys and (
        hasattr(api, "get_museum_player_detail_strict") or hasattr(api, "get_museum_player_detail")
    ):
        stock_sem = asyncio.Semaphore(3)

        async def _fetch_stocks(rkey: str) -> tuple[str, list[Any]]:
            async with stock_sem:
                try:
                    if hasattr(api, "get_museum_player_detail_strict"):
                        detail = await api.get_museum_player_detail_strict(rkey, uid_target, use_cache=True)
                    else:
                        detail = await api.get_museum_player_detail(rkey, uid_target, use_cache=True)
                except Exception:
                    failed_stock_rkeys.add(rkey)
                    return (rkey, [])
            if not isinstance(detail, dict) or not isinstance(detail.get("stocks"), list):
                failed_stock_rkeys.add(rkey)
                return (rkey, [])
            return (rkey, detail["stocks"])

        stock_lists = await asyncio.gather(*(_fetch_stocks(rk) for rk in all_participated_rkeys))
        for rk_item, slist in stock_lists:
            seen_in_round: set[str] = set()
            for s in slist:
                if not isinstance(s, dict):
                    failed_stock_rkeys.add(rk_item)
                    continue
                qty = int(s.get("stocks") or 0)
                cname = str(s.get("companyName") or "").strip()
                if qty <= 0 or not cname:
                    continue
                if cname not in seen_in_round:
                    seen_in_round.add(cname)
                    stock_round_counts[cname] += 1
                if qty > stock_max_shares.get(cname, 0):
                    stock_max_shares[cname] = qty

    failed_rkeys = tracking_api.failed_rounds | failed_company_rkeys | failed_stock_rkeys
    failed_sorted = sorted(
        failed_rkeys,
        key=lambda rk: (round_meta_map.get(rk, (0, rk))[0], rk),
    )
    failed_labels = [round_meta_map.get(rk, (0, rk))[1] for rk in failed_sorted]
    failed_stock_labels = [
        round_meta_map.get(rk, (0, rk))[1]
        for rk in sorted(failed_stock_rkeys, key=lambda rk: (round_meta_map.get(rk, (0, rk))[0], rk))
    ]
    total_rounds = len(valid_rounds)
    succeeded_rounds = max(0, total_rounds - len(failed_labels))

    ranked_entries = [h for h in history if h.get("rank") is not None]
    best_rank_entry = min(ranked_entries, key=lambda h: int(h["rank"])) if ranked_entries else None
    peak_wealth_entry = max(history, key=lambda h: float(h.get("total_wealth") or 0)) if history else None

    top1_cnt = sum(1 for h in ranked_entries if int(h["rank"]) == 1)
    top3_cnt = sum(1 for h in ranked_entries if int(h["rank"]) <= 3)
    top10_cnt = sum(1 for h in ranked_entries if int(h["rank"]) <= 10)
    total_acc_wealth = sum(float(h.get("total_wealth") or 0) for h in history)

    favorite_stocks = [
        (cname, cnt, stock_max_shares.get(cname, 0))
        for cname, cnt in sorted(
            stock_round_counts.items(),
            key=lambda kv: (kv[1], stock_max_shares.get(kv[0], 0)),
            reverse=True,
        )[:5]
    ]

    return {
        "user_id": uid_target,
        "display_name": display_name,
        "history": history,
        "status": "partial" if failed_labels else "complete",
        "total_rounds": total_rounds,
        "succeeded_rounds": succeeded_rounds,
        "failed_rounds": failed_labels,
        "failed_stock_rounds": failed_stock_labels,
        "seasons_count": len(seen_rk),
        "ranked_count": len(ranked_entries),
        "top1_count": top1_cnt,
        "top3_count": top3_cnt,
        "top10_count": top10_cnt,
        "best_rank": int(best_rank_entry["rank"]) if best_rank_entry else None,
        "best_rank_label": str(best_rank_entry["label"]) if best_rank_entry else "",
        "peak_wealth": float(peak_wealth_entry["total_wealth"]) if peak_wealth_entry else 0.0,
        "peak_wealth_label": str(peak_wealth_entry["label"]) if peak_wealth_entry else "",
        "total_accumulated_wealth": total_acc_wealth,
        "chairman_seasons": chairman_seasons,
        "chairman_count": sum(chairman_counter.values()),
        "chairman_top": chairman_counter.most_common(3),
        "manager_seasons": manager_seasons,
        "manager_count": sum(manager_counter.values()),
        "founder_count": sum(founder_counter.values()),
        "favorite_stocks": favorite_stocks,
        "sampled_stock_rounds": len(all_participated_rkeys),
        "latest_round": participated_rkeys[0][1] if participated_rkeys else "",
    }


async def build_museum_career_with_data(
    api: Any,
    rounds: list[dict[str, Any]],
    user_id: str,
    player_name: str = "",
) -> tuple[discord.Embed, discord.File | None, dict[str, Any]]:
    """建立玩家「歷屆生涯戰績牆」Embed、跨賽季財富／排名圖表與生涯統計資料。"""
    career = await collect_museum_player_career(api, rounds, user_id, player_name=player_name)
    history = career["history"]
    failed_rounds: list[str] = career["failed_rounds"]
    total_rounds: int = career["total_rounds"]
    if not history and career["chairman_count"] == 0 and career["manager_count"] == 0 and career["founder_count"] == 0:
        if failed_rounds:
            raise ValueError(
                f"歷史博物館賽季資料請求失敗（失敗 {len(failed_rounds)}/{total_rounds} 屆），"
                f"暫無法確認「{career['display_name']}」的跨賽季參賽紀錄，請稍後重試。"
            )
        raise ValueError(f"歷史博物館中找不到「{career['display_name']}」的跨賽季參賽紀錄。")

    display_name = career["display_name"]
    badge = _player_career_title(
        seasons=career["seasons_count"],
        top1_cnt=career["top1_count"],
        top3_cnt=career["top3_count"],
        top10_cnt=career["top10_count"],
        chairman_cnt=career["chairman_seasons"],
        founder_cnt=career["founder_count"],
    )

    latest_rk = career["latest_round"]
    uid = career["user_id"]
    profile_url = (
        f"{MUSEUM_BASE_URL}/{latest_rk}/accountInfo/{uid}"
        if (latest_rk and uid)
        else f"{MUSEUM_BASE_URL}/"
    )

    span_txt = (
        f"（`{history[0]['label']}` ～ `{history[-1]['label']}`）"
        if history
        else ""
    )
    desc_lines = [f"**{badge}**｜累計活躍 `{career['seasons_count']}` 屆歷史賽季{span_txt}"]
    if failed_rounds:
        desc_lines.append(_format_failed_rounds_notice(failed_rounds, total_rounds))

    embed = discord.Embed(
        title=f"🎖️ {display_name} — 歷屆生涯戰績牆",
        url=profile_url,
        description="\n".join(desc_lines),
        color=discord.Color.gold() if career["top3_count"] > 0 else discord.Color.teal(),
        timestamp=datetime.now(timezone.utc),
    )

    # 1. 財富榜里程碑
    milestone_lines = [
        f"• 參賽／入榜：`{career['seasons_count']}` 屆（大富翁前 100 名入榜 **`{career['ranked_count']}`** 屆）",
    ]
    if career["best_rank"] is not None:
        medal = _rank_medal(career["best_rank"])
        milestone_lines.append(
            f"• 最佳大富翁名次：**`#{career['best_rank']}`** {medal}（`{career['best_rank_label']}`）"
            f"｜Top 3：`{career['top3_count']}` 次｜Top 10：`{career['top10_count']}` 次"
        )
    else:
        milestone_lines.append("• 最佳大富翁名次：尚未進入最終季報前 100 名")
    if history:
        milestone_lines.append(
            f"• 歷史巔峰總財富：**`${fmt_num(career['peak_wealth'])}`**（`{career['peak_wealth_label']}`）"
        )
        milestone_lines.append(
            f"• 跨季結算財富總計：`${fmt_num(career['total_accumulated_wealth'])}`"
        )
    embed.add_field(name="🏅 財富榜里程碑", value="\n".join(milestone_lines), inline=False)

    # 2. 經營與創辦履歷（區分任職賽季數與任職公司家次）
    ch_seasons = career["chairman_seasons"]
    ch_companies = career["chairman_count"]
    mg_seasons = career["manager_seasons"]
    mg_companies = career["manager_count"]
    ch_txt = (
        f"**`{ch_seasons}`** 屆（`{ch_companies}` 家次）"
        if ch_companies != ch_seasons
        else f"**`{ch_seasons}`** 屆"
    )
    mg_txt = (
        f"**`{mg_seasons}`** 屆（`{mg_companies}` 家次）"
        if mg_companies != mg_seasons
        else f"**`{mg_seasons}`** 屆"
    )
    officer_lines = [
        f"• 董事長：{ch_txt}｜經理：{mg_txt}｜創辦公司：**`{career['founder_count']}`** 家",
    ]
    if career["chairman_top"]:
        top_ch = "、".join(
            f"{truncate_label(name, 16)}（{cnt} 屆）" if cnt > 1 else truncate_label(name, 16)
            for name, cnt in career["chairman_top"]
        )
        officer_lines.append(f"• 代表執掌公司：{top_ch}")
    embed.add_field(name="👔 經營與創辦履歷", value="\n".join(officer_lines), inline=False)

    # 3. 歷屆常駐愛股
    if career["favorite_stocks"]:
        fav_lines = [
            f"• **{truncate_label(cname, 22)}** — 持有 `{cnt}` 屆（最高 `{fmt_num(max_sh)}` 股）"
            for cname, cnt, max_sh in career["favorite_stocks"]
        ]
        failed_st = career.get("failed_stock_rounds") or []
        st_note = (
            f"全 {career['sampled_stock_rounds']} 屆持股統計，{len(failed_st)} 屆讀取失敗"
            if failed_st
            else f"全 {career['sampled_stock_rounds']} 屆持股統計"
        )
        embed.add_field(
            name=f"❤️ 歷屆常駐愛股（{st_note}）",
            value="\n".join(fav_lines),
            inline=False,
        )

    file: discord.File | None = None
    if history:
        png_bytes = await asyncio.to_thread(
            render_museum_player_trend_chart,
            display_name,
            history,
        )
        filename = "museum_career.png"
        file = discord.File(io.BytesIO(png_bytes), filename=filename)
        embed.set_image(url=f"attachment://{filename}")

    footer_note = (
        f"ACGN 歷史博物館生涯戰績牆（部分資料不完整：成功 {career['succeeded_rounds']}/{total_rounds} 屆）"
        if failed_rounds
        else "ACGN 歷史博物館生涯戰績牆｜資料來源 museum.acgn-stock.com"
    )
    _set_timed_footer(embed, footer_note)
    return embed, file, career


async def build_museum_career_message(
    api: Any,
    rounds: list[dict[str, Any]],
    user_id: str,
    player_name: str = "",
) -> tuple[discord.Embed, discord.File | None]:
    """建立玩家「歷屆生涯戰績牆」Embed 與跨賽季財富／排名圖表。"""
    embed, file, _ = await build_museum_career_with_data(
        api,
        rounds,
        user_id,
        player_name=player_name,
    )
    return embed, file


async def draw_museum_gacha(
    api: Any,
    rounds: list[dict[str, Any]],
    mode: str = GACHA_MODE_ALL,
    *,
    rng: Any | None = None,
) -> tuple[discord.Embed, dict[str, Any]]:
    """從歷史博物館隨機抽取一隻角色盲盒，回傳 (Embed, drawn_meta)。"""
    if not rounds:
        raise ValueError("無法取得歷史博物館賽季清單。")

    norm_mode = GACHA_MODE_TOP3 if mode == GACHA_MODE_TOP3 else GACHA_MODE_ALL
    picker = rng if rng is not None else random.SystemRandom()

    candidate_rounds = list(rounds)
    picker.shuffle(candidate_rounds)

    chosen_round: dict[str, Any] | None = None
    unsealed: list[dict[str, Any]] = []
    chosen_malformed_count = 0
    total_malformed_entries = 0
    malformed_skipped_rounds = 0
    failed_attempts = 0
    checked_attempts = 0
    for rinfo in candidate_rounds:
        rkey = str(rinfo.get("round") or "")
        if not rkey:
            continue
        checked_attempts += 1
        try:
            comps = await api.get_museum_round_companies(rkey, use_cache=True)
        except Exception:
            failed_attempts += 1
            continue
        if not isinstance(comps, list):
            failed_attempts += 1
            continue
        valid_all = [c for c in comps if _is_valid_museum_company(c)]
        malformed_count = len(comps) - len(valid_all)
        total_malformed_entries += malformed_count
        valid = [c for c in valid_all if not c.get("isSeal")]
        if valid:
            chosen_round = rinfo
            unsealed = valid
            chosen_malformed_count = malformed_count
            break
        if malformed_count > 0:
            malformed_skipped_rounds += 1

    if chosen_round is None or not unsealed:
        if failed_attempts > 0:
            raise ValueError(
                f"歷史博物館賽季資料請求失敗（共嘗試 {checked_attempts} 屆，其中 {failed_attempts} 屆請求失敗），請稍後重試。"
            )
        raise ValueError("歷史博物館目前沒有可抽取的未查封角色資料。")

    rkey = str(chosen_round["round"])
    rtitle = str(chosen_round.get("title") or rkey)
    rnum = int(chosen_round.get("num") or 0)
    rlabel = f"R{rnum}" if rnum > 0 else rkey

    # 計算該屆三榜排名（總市值／結算股價／營利，與編年史及季報回退邏輯一致）
    by_val = sorted(unsealed, key=_company_effective_total_value, reverse=True)
    by_price = sorted(unsealed, key=_company_effective_price, reverse=True)
    by_profit = sorted(unsealed, key=lambda c: float(c.get("profit") or 0), reverse=True)

    val_rank_map = {str(c.get("_id") or ""): i for i, c in enumerate(by_val, start=1)}
    price_rank_map = {str(c.get("_id") or ""): i for i, c in enumerate(by_price, start=1)}
    profit_rank_map = {str(c.get("_id") or ""): i for i, c in enumerate(by_profit, start=1)}

    if norm_mode == GACHA_MODE_TOP3:
        pool = [
            c
            for c in unsealed
            if min(
                val_rank_map.get(str(c.get("_id") or ""), 9999),
                price_rank_map.get(str(c.get("_id") or ""), 9999),
                profit_rank_map.get(str(c.get("_id") or ""), 9999),
            )
            <= 3
        ]
        if not pool:
            pool = by_val[:3]
    else:
        pool = unsealed

    company = picker.choice(pool)
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid or "未知角色").strip()
    price = _company_effective_price(company)
    rel = float(company.get("totalRelease") or 0)
    total_val = _company_effective_total_value(company)
    profit = float(company.get("profit") or 0)
    capital = float(company.get("capital") or 0)

    v_rank = val_rank_map.get(cid, len(unsealed))
    p_rank = price_rank_map.get(cid, len(unsealed))
    pr_rank = profit_rank_map.get(cid, len(unsealed))

    rarity, color, commentary = _gacha_rarity_and_commentary(
        value_rank=v_rank,
        price_rank=p_rank,
        profit_rank=pr_rank,
        total_companies=len(unsealed),
        price=price,
        total_release=rel,
    )

    user_map: dict[str, str] = {}
    if hasattr(api, "get_museum_round_users"):
        try:
            um = await api.get_museum_round_users(rkey, use_cache=True)
            if isinstance(um, dict):
                user_map = um
        except Exception:
            user_map = {}

    chairman_txt = _format_museum_user(company.get("chairman"), rkey, user_map)
    manager_txt = _format_museum_user(company.get("manager"), rkey, user_map)
    comp_url = f"{MUSEUM_BASE_URL}/{rkey}/company/detail/{cid}" if cid else f"{MUSEUM_BASE_URL}/{rkey}/"
    mode_label = (
        "🏆 隨機賽季三強池（先抽賽季再抽三強）"
        if norm_mode == GACHA_MODE_TOP3
        else "🎲 隨機賽季角色池（先抽賽季再抽角色）"
    )

    desc_parts = [
        f"出場賽季：**{rtitle}**（`{rlabel}`）｜卡池：{mode_label}",
        f"💬 *{commentary}*",
    ]
    is_partial_pool = total_malformed_entries > 0 or failed_attempts > 0 or malformed_skipped_rounds > 0
    if is_partial_pool:
        partial_reasons: list[str] = []
        if failed_attempts > 0:
            partial_reasons.append(f"抽取前有 `{failed_attempts}` 屆賽季請求失敗已略過")
        if malformed_skipped_rounds > 0:
            partial_reasons.append(f"抽取前有 `{malformed_skipped_rounds}` 屆因公司資料全數異常已略過")
        if chosen_malformed_count > 0:
            partial_reasons.append(f"該屆公司清單含 `{chosen_malformed_count}` 筆異常項目已略過")
        desc_parts.append(f"⚠️ 部分資料池：{'；'.join(partial_reasons)}，抽樣與排名範圍可能不完整")
    embed = discord.Embed(
        title=f"🎁 【{rarity}】{cname}",
        url=comp_url,
        description="\n".join(desc_parts),
        color=color,
        timestamp=datetime.now(timezone.utc),
    )

    pic_url = _extract_museum_picture_url(company)
    if pic_url:
        embed.set_thumbnail(url=pic_url)

    embed.add_field(
        name="📊 賽季結算身價",
        value=(
            f"• 結算股價：**`${fmt_num(price)}`**（股價 `#{p_rank}`{_rank_medal(p_rank)}）\n"
            f"• 總市值：**`${fmt_num(total_val)}`**（市值 `#{v_rank}`{_rank_medal(v_rank)}／共 `{len(unsealed)}` 家）\n"
            f"• 季營利：`${fmt_num(profit)}`（營利 `#{pr_rank}`{_rank_medal(pr_rank)}）｜資本額：`${fmt_num(capital)}`｜釋股：`{fmt_num(rel)}`"
        ),
        inline=False,
    )
    moegirl_txt = _moegirl_search_link(cname)
    link_line = f"• [開啟博物館詳情頁]({comp_url})" + (f"｜{moegirl_txt}" if moegirl_txt else "")
    embed.add_field(
        name="🏛️ 經營團隊與典藏連結",
        value=(
            f"• 董事長：{chairman_txt}｜經理：{manager_txt}\n"
            f"{link_line}"
        ),
        inline=False,
    )

    if is_partial_pool:
        footer_tags: list[str] = []
        if failed_attempts > 0:
            footer_tags.append(f"略過 {failed_attempts} 屆失敗賽季")
        if malformed_skipped_rounds > 0:
            footer_tags.append(f"略過 {malformed_skipped_rounds} 屆異常賽季")
        if total_malformed_entries > 0:
            footer_tags.append(f"累計 {total_malformed_entries} 筆異常項目")
        footer_text = f"部分資料池（{'、'.join(footer_tags)}）｜抽樣規則：先隨機選賽季、再從該屆抽出"
    else:
        footer_text = "抽樣規則：先隨機選賽季、再從該屆抽出｜點擊按鈕可再抽、切換三強池或看歷屆走勢"
    _set_timed_footer(embed, footer_text)
    meta = {
        "company_name": cname,
        "company_id": cid,
        "round": rkey,
        "round_label": rlabel,
        "round_title": rtitle,
        "rarity": rarity,
        "status": "partial" if is_partial_pool else "complete",
        "malformed_entries": total_malformed_entries,
        "malformed_skipped_rounds": malformed_skipped_rounds,
        "failed_rounds": failed_attempts,
        "mode": norm_mode,
        "price": price,
        "total_value": total_val,
        "profit": profit,
        "capital": capital,
        "total_release": rel,
        "total_companies": len(unsealed),
        "value_rank": v_rank,
        "price_rank": p_rank,
        "profit_rank": pr_rank,
    }
    return embed, meta


def _storyteller_allows_user(st: Any, user_id: int) -> bool:
    if st is None or not getattr(st, "is_enabled", False):
        return False
    if hasattr(st, "can_use"):
        return bool(st.can_use(user_id))
    return True


async def _sync_storyteller_owners(user_id: int) -> None:
    """於按鈕互動前執行受 TTL 與 fail-closed 保護的 Discord Team 擁有者白名單刷新。"""
    if not hasattr(bot, "_ensure_storyteller_owners_synced"):
        return
    try:
        await bot._ensure_storyteller_owners_synced(int(user_id))
    except Exception as exc:
        log.warning("刷新 AI 說書人擁有者名單失敗: %s", exc)


class MuseumStoryView(discord.ui.View):
    """附掛於 /museum_history 與 /museum_career 卡片的 AI 說書人講評按鈕視圖。"""

    def __init__(
        self,
        *,
        kind: str,
        subject: str,
        payload: dict[str, Any],
        ephemeral_reply: bool = False,
        storyteller: Any | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.kind = str(kind)
        self.subject = str(subject)
        self.payload = dict(payload)
        self.ephemeral_reply = bool(ephemeral_reply)
        self._storyteller_override = storyteller
        self._last_click_ts: float = 0.0
        self._generating: bool = False
        self._completed: bool = False

        self.story_btn: discord.ui.Button[MuseumStoryView] = discord.ui.Button(
            label="🎙️ AI 說書人講評",
            style=discord.ButtonStyle.primary,
        )
        self.story_btn.callback = self._on_story  # type: ignore[method-assign]
        self.add_item(self.story_btn)

    async def _on_story(self, interaction: discord.Interaction) -> None:
        if self._completed and not self.ephemeral_reply:
            await interaction.response.send_message("此卡片已生成 AI 說書人講評。", ephemeral=True)
            return
        if self._generating:
            await interaction.response.send_message("AI 說書人正在為此卡片生成講評中，請稍候片刻！", ephemeral=True)
            return
        now = time.monotonic()
        if now - self._last_click_ts < _GACHA_COOLDOWN_SEC:
            await interaction.response.send_message("說書人準備中，請稍候 2 秒再點擊！", ephemeral=True)
            return
        self._last_click_ts = now

        st = self._storyteller_override if self._storyteller_override is not None else _get_enabled_storyteller()
        if st is None or not getattr(st, "is_enabled", False):
            await interaction.response.send_message(
                "目前尚未啟用 AI 說書人功能（未設定 `GEMINI_API_KEY`）。",
                ephemeral=True,
            )
            return

        owner_only = bool(getattr(st, "owner_only", False))
        reply_ephemeral = self.ephemeral_reply or owner_only
        deferred = False
        if owner_only:
            await interaction.response.defer(ephemeral=reply_ephemeral, thinking=True)
            deferred = True
            await _sync_storyteller_owners(interaction.user.id)
        if not _storyteller_allows_user(st, interaction.user.id):
            msg = "AI 說書人目前僅限 Bot 擁有者使用或暫時停用中。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
            return

        self._generating = True
        try:
            if not deferred:
                await interaction.response.defer(ephemeral=reply_ephemeral, thinking=True)
            result = await st.generate_story(
                kind=self.kind,
                subject=self.subject,
                payload=self.payload,
                user_id=interaction.user.id,
            )
            story_embed = build_story_embed(result)
            await interaction.followup.send(embed=story_embed, ephemeral=reply_ephemeral)
            if not reply_ephemeral:
                self._completed = True
                self.story_btn.disabled = True
                self.story_btn.label = "🎙️ 已生成 AI 講評"
                if interaction.message is not None:
                    try:
                        await interaction.message.edit(view=self)
                    except Exception as exc:
                        log.debug("更新博物館 AI 說書按鈕狀態略過: %s", exc)
        except AIStorytellerError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("生成 AI 博物館說書講評", exc), ephemeral=True)
        finally:
            self._generating = False


class MuseumGachaView(discord.ui.View):
    """歷史博物館「傳奇角色盲盒」互動按鈕視圖（僅呼叫者可操作）。"""

    def __init__(
        self,
        owner_id: int,
        rounds: list[dict[str, Any]],
        *,
        mode: str = GACHA_MODE_ALL,
        last_company_name: str = "",
        last_meta: dict[str, Any] | None = None,
        story_enabled: bool | None = None,
        storyteller: Any | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.owner_id = int(owner_id)
        self.rounds = list(rounds)
        self.mode = GACHA_MODE_TOP3 if mode == GACHA_MODE_TOP3 else GACHA_MODE_ALL
        self.last_company_name = last_company_name
        self.last_meta: dict[str, Any] = dict(last_meta) if isinstance(last_meta, dict) else {}
        self._storyteller_override = storyteller
        self._last_click_ts: float = 0.0
        self._draw_seq: int = 0
        self._story_generating_seq: int | None = None

        self.redraw_btn: discord.ui.Button[MuseumGachaView] = discord.ui.Button(
            label="🎲 再抽一隻",
            style=discord.ButtonStyle.primary,
        )
        self.redraw_btn.callback = self._on_redraw  # type: ignore[method-assign]
        self.add_item(self.redraw_btn)

        self.toggle_mode_btn: discord.ui.Button[MuseumGachaView] = discord.ui.Button(
            label=self._toggle_label(),
            style=discord.ButtonStyle.secondary,
        )
        self.toggle_mode_btn.callback = self._on_toggle_mode  # type: ignore[method-assign]
        self.add_item(self.toggle_mode_btn)

        self.history_btn: discord.ui.Button[MuseumGachaView] = discord.ui.Button(
            label="📜 歷屆身價走勢",
            style=discord.ButtonStyle.success,
        )
        self.history_btn.callback = self._on_history  # type: ignore[method-assign]
        self.add_item(self.history_btn)

        effective_st = storyteller if storyteller is not None else _get_enabled_storyteller()
        enable_story = (
            bool(story_enabled)
            if story_enabled is not None
            else _storyteller_allows_user(effective_st, self.owner_id)
        )
        self.story_btn: discord.ui.Button[MuseumGachaView] | None = None
        if enable_story:
            self.story_btn = discord.ui.Button(
                label="🎙️ AI 說書人講評",
                style=discord.ButtonStyle.secondary,
            )
            self.story_btn.callback = self._on_story  # type: ignore[method-assign]
            self.add_item(self.story_btn)

    def _reset_story_button(self) -> None:
        self._draw_seq += 1
        if self.story_btn is not None:
            self.story_btn.disabled = False
            self.story_btn.label = "🎙️ AI 說書人講評"

    def _toggle_label(self) -> str:
        return "🎲 切換：全角色池" if self.mode == GACHA_MODE_TOP3 else "🏆 切換：僅抽三強"

    def _sync_toggle_button_label(self) -> None:
        self.toggle_mode_btn.label = self._toggle_label()

    async def _guard_interaction(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "僅限發起抽卡的使用者操作此盲盒按鈕（你也可以自行輸入 `/museum_gacha` 開抽！）。",
                ephemeral=True,
            )
            return False
        now = time.monotonic()
        if now - self._last_click_ts < _GACHA_COOLDOWN_SEC:
            await interaction.response.send_message("抽卡太快囉，請稍候 2 秒再試！", ephemeral=True)
            return False
        self._last_click_ts = now
        return True

    async def _on_redraw(self, interaction: discord.Interaction) -> None:
        if not await self._guard_interaction(interaction):
            return
        await interaction.response.defer()
        try:
            embed, meta = await draw_museum_gacha(bot.api, self.rounds, mode=self.mode)
            self.last_company_name = str(meta.get("company_name") or "")
            self.last_meta = dict(meta)
            self._reset_story_button()
            await interaction.edit_original_response(embed=embed, view=self)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("抽取歷史角色盲盒", exc), ephemeral=True)

    async def _on_toggle_mode(self, interaction: discord.Interaction) -> None:
        if not await self._guard_interaction(interaction):
            return
        await interaction.response.defer()
        prev_mode = self.mode
        prev_company = self.last_company_name
        prev_meta = dict(self.last_meta)
        next_mode = GACHA_MODE_ALL if prev_mode == GACHA_MODE_TOP3 else GACHA_MODE_TOP3
        try:
            embed, meta = await draw_museum_gacha(bot.api, self.rounds, mode=next_mode)
            self.mode = next_mode
            self._sync_toggle_button_label()
            self.last_company_name = str(meta.get("company_name") or "")
            self.last_meta = dict(meta)
            self._reset_story_button()
            await interaction.edit_original_response(embed=embed, view=self)
        except Exception as exc:
            self.mode = prev_mode
            self._sync_toggle_button_label()
            self.last_company_name = prev_company
            self.last_meta = prev_meta
            await interaction.followup.send(_format_safe_error("切換歷史角色盲盒卡池", exc), ephemeral=True)

    async def _on_history(self, interaction: discord.Interaction) -> None:
        if not await self._guard_interaction(interaction):
            return
        if not self.last_company_name:
            await interaction.response.send_message("尚無可查詢的角色名稱。", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            embed, file, story_data = await build_museum_history_with_data(
                bot.api,
                self.rounds,
                self.last_company_name,
            )
            await _sync_storyteller_owners(interaction.user.id)
            st = self._storyteller_override if self._storyteller_override is not None else _get_enabled_storyteller()
            if _storyteller_allows_user(st, interaction.user.id):
                h_view = MuseumStoryView(
                    kind="history",
                    subject=str(story_data.get("canonical_name") or self.last_company_name),
                    payload=build_history_story_payload(story_data),
                    ephemeral_reply=True,
                    storyteller=st,
                )
                await interaction.followup.send(embed=embed, file=file, view=h_view, ephemeral=True)
            else:
                await interaction.followup.send(embed=embed, file=file, ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢角色歷屆身價編年史", exc), ephemeral=True)

    async def _on_story(self, interaction: discord.Interaction) -> None:
        if not await self._guard_interaction(interaction):
            return
        if not self.last_meta and not self.last_company_name:
            await interaction.response.send_message("尚無可講評的盲盒角色資料。", ephemeral=True)
            return
        st = self._storyteller_override if self._storyteller_override is not None else _get_enabled_storyteller()
        if st is None or not getattr(st, "is_enabled", False):
            await interaction.response.send_message(
                "目前尚未啟用 AI 說書人功能（未設定 `GEMINI_API_KEY`）。",
                ephemeral=True,
            )
            return
        seq = self._draw_seq
        if self._story_generating_seq == seq:
            await interaction.response.send_message("AI 說書人正在為此角色生成講評中，請稍候片刻！", ephemeral=True)
            return
        owner_only = bool(getattr(st, "owner_only", False))
        reply_ephemeral = owner_only
        deferred = False
        if owner_only:
            await interaction.response.defer(ephemeral=reply_ephemeral, thinking=True)
            deferred = True
            await _sync_storyteller_owners(interaction.user.id)
        if not _storyteller_allows_user(st, interaction.user.id):
            msg = "AI 說書人目前僅限 Bot 擁有者使用或暫時停用中。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
            return
        meta = dict(self.last_meta) if self.last_meta else {"company_name": self.last_company_name}
        subject = str(meta.get("company_name") or self.last_company_name or "未知角色")
        self._story_generating_seq = seq
        try:
            if not deferred:
                await interaction.response.defer(ephemeral=reply_ephemeral, thinking=True)
            result = await st.generate_story(
                kind="gacha",
                subject=subject,
                payload=build_gacha_story_payload(meta),
                user_id=interaction.user.id,
            )
            story_embed = build_story_embed(result)
            await interaction.followup.send(embed=story_embed, ephemeral=reply_ephemeral)
            if self.story_btn is not None and self._draw_seq == seq:
                self.story_btn.disabled = True
                self.story_btn.label = "🎙️ 已生成 AI 講評"
                if interaction.message is not None:
                    try:
                        await interaction.message.edit(view=self)
                    except Exception as exc:
                        log.debug("更新博物館 AI 說書按鈕狀態略過: %s", exc)
        except AIStorytellerError as exc:
            await interaction.followup.send(f"⚠️ {exc}", ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("生成 AI 博物館說書講評", exc), ephemeral=True)
        finally:
            if self._story_generating_seq == seq:
                self._story_generating_seq = None


def resolve_museum_career_candidates(
    matches: list[tuple[dict[str, Any], str, str]],
    raw_query: str,
    *,
    require_exact_uid: bool = False,
) -> tuple[tuple[str, str] | None, list[tuple[dict[str, Any], str, str]]]:
    """整理跨賽季玩家搜尋結果並判斷是否存在多筆同名／模糊歧義。

    回傳 (resolved_pair, unique_candidates)：
    - 若能唯一確定玩家（精確 User ID 命中；在非 require_exact_uid 模式下亦允許單一候選或唯一精確名稱命中），
      resolved_pair 為 (uid, name)。
    - 當 require_exact_uid=True（例如已綁定帳號查詢）時，絕不自動改採不同 UID，即使只有單一候選亦回傳 None。
    - 若有多位不同 User ID 的候選玩家，resolved_pair 為 None，並回傳去重後最多 10 筆候選清單供使用者確認。
    """
    unique: list[tuple[dict[str, Any], str, str]] = []
    seen_uids: set[str] = set()
    for rinfo, uid, uname in matches or []:
        uid_s = str(uid or "").strip()
        if not uid_s or uid_s in seen_uids:
            continue
        seen_uids.add(uid_s)
        unique.append((rinfo, uid_s, str(uname or uid_s).strip()))

    if not unique:
        return (None, [])

    kw = str(raw_query or "").strip()
    kw_cf = kw.casefold()
    for rinfo, uid_s, uname in unique:
        if kw and uid_s == kw:
            return ((uid_s, uname), [(rinfo, uid_s, uname)])

    if require_exact_uid:
        return (None, unique[:10])

    if len(unique) == 1:
        return ((unique[0][1], unique[0][2]), unique)

    exact_name_hits = [item for item in unique if item[2].casefold() == kw_cf]
    if len(exact_name_hits) == 1:
        _, uid_s, uname = exact_name_hits[0]
        return ((uid_s, uname), exact_name_hits)

    return (None, unique[:10])


class MuseumCareerSelectView(discord.ui.View):
    """當 /museum_career 名稱搜尋命中多位不同玩家時，提供下拉選單讓使用者確認目標 User ID。"""

    def __init__(
        self,
        *,
        owner_id: int,
        rounds: list[dict[str, Any]],
        candidates: list[tuple[dict[str, Any], str, str]],
    ) -> None:
        super().__init__(timeout=120)
        self.owner_id = int(owner_id)
        self.rounds = list(rounds)
        self._candidate_map: dict[str, str] = {}
        options: list[discord.SelectOption] = []
        for rinfo, uid, uname in candidates[:10]:
            self._candidate_map[uid] = uname
            rlabel = _round_label(rinfo) if isinstance(rinfo, dict) else ""
            desc = f"ID: {uid[:17]}" + (f"｜最近出現：{rlabel}" if rlabel else "")
            options.append(
                discord.SelectOption(
                    label=truncate_label(uname, 80),
                    value=uid,
                    description=truncate_label(desc, 100),
                )
            )

        self.select: discord.ui.Select[MuseumCareerSelectView] = discord.ui.Select(
            placeholder="請選擇要查詢歷屆生涯戰績的玩家...",
            options=options,
            min_values=1,
            max_values=1,
        )
        self.select.callback = self._on_select  # type: ignore[method-assign]
        self.add_item(self.select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "僅限發起查詢的使用者選擇玩家。",
                ephemeral=True,
            )
            return
        selected_uid = str(self.select.values[0]) if self.select.values else ""
        selected_name = self._candidate_map.get(selected_uid, selected_uid)
        await interaction.response.defer()
        try:
            embed, file, career = await build_museum_career_with_data(
                bot.api,
                self.rounds,
                selected_uid,
                player_name=selected_name,
            )
            await _sync_storyteller_owners(interaction.user.id)
            st = _get_enabled_storyteller()
            story_view = (
                MuseumStoryView(
                    kind="career",
                    subject=str(career.get("display_name") or selected_name),
                    payload=build_career_story_payload(career),
                    storyteller=st,
                )
                if _storyteller_allows_user(st, interaction.user.id)
                else None
            )
            if file is not None:
                await interaction.edit_original_response(content=None, embed=embed, attachments=[file], view=story_view)
            else:
                await interaction.edit_original_response(content=None, embed=embed, attachments=[], view=story_view)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢玩家歷屆生涯戰績牆", exc), ephemeral=True)
