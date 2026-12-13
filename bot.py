"""
ACGN Stock Discord Bot 主程式。

提供 ACGN 股票交易市場（acgn-stock.com）與歷史博物館（museum.acgn-stock.com）的即時查詢、
VIP 加權分紅試算、VIP 產品消費規劃與本季購買明細（含超額／缺額與 10% 額度追蹤）、商業季度排行、連結即時預覽（免特權意圖）、系統／金管會帳號徽章標示、
單一 Meteor DDP WebSocket 長連線即時推播，以及依據官方賽季起訖時間與新創 12 小時規則運作的
零輪詢自動排程（支援公會安裝＋使用者安裝分流，所有時間戳皆精確至秒）。

支援指令：
[市場、帳號與持股查詢（支援公會／使用者安裝，皆支援直接貼網址查詢）]
- /stock <company> [vip_level]        : 五頁互動儀表板（總覽與本益比／即時買賣單／股東持股排行分頁／Markdown 角色簡介＋百科搜尋／經理人競選）
- /bind <user> / /unbind              : 透過個人簡介驗證碼先驗證後綁定（1 對 1 唯一），或解除自己的 ACGN 帳號
- /me                                 : 快速查看自己已綁定帳號的財富、餘額、消費券與持股
- /dividends [user]                   : 一次統計所有持股公司的本季預估總分紅（含個人 VIP 加權）
- /vip_plan [user] [company] [mode]   : 四頁互動規劃（保級／升下一級／逐階升級試算 Lv.0→Lv.5／本季購買明細），合併 VIP 與 Lv.0 持股並支援指定單一公司試算
- /player [user]                      : 查詢指定玩家（或自己）的財富、稅務、餘額、消費券與持股（含董事長／經理標註）
- /foundations [foundation]           : 查看進行中新創清單，或點選／指定查詢單一新創詳情（簡介、大圖、前 10 大投資人）
- /market_events                      : 查看股價更新／高價釋股／低量釋股區間倒數與高低價門檻
- 右鍵「解析 ACGN 連結」 / @Bot + 網址  : 免 Message Content Intent 解析主站與博物館連結並即時回覆預覽卡片（@Bot 未附連結時回覆使用說明）

[商業季報與歷史博物館（支援公會／使用者安裝）]
- /season_report                      : 最新商業季度五大排行榜（營利／熱門／市值／資本額／大富翁）與分頁瀏覽
- /museum_top3 [round]                : 歷史博物館各賽季五榜前三名多卡片（公司四榜＋最終季報玩家財富前 3）
- /museum_stock <company> [round]     : 歷史博物館公司跨賽季模糊查詢（留空自動跨全賽季搜尋；名稱／別名標籤／跳字／錯字容錯、總覽＋Markdown 角色簡介雙頁、跨賽季多筆切換與貼網址）
- /museum_player [player] [round]     : 歷史博物館玩家跨賽季模糊查詢（留空自動跨全賽季搜尋；總覽職位＋歷史持股明細雙頁分頁瀏覽，支援跨賽季切換與貼網址）

[即時推播與訂閱管理（僅限公會安裝，皆自動 @訂閱者）]
- /sub_schedule / /unsub_schedule     : 公司定時推播通知（1～1440 分鐘，於 /subscriptions 顯示下次推播時間）
- /sub_price / /unsub_price           : 公司股價更新精簡即時通知
- /sub_target / /unsub_target         : 指定價位達標通知（支援高於／低於、單次／重複）
- /sub_orders / /unsub_orders         : 新掛出買單／賣單雙軌即時追蹤（companyOrders＋companyLog 去重互補）
- /sub_trades / /unsub_trades         : 實際成交紀錄即時追蹤（支援最低成交額門檻）
- /sub_foundation / /unsub_foundation : 新創發起與 12 小時到期結算結果通知（成功上市自動補查新股快取）
- /sub_market_events / /unsub_market_events : 股價更新／高價釋股／低量釋股通知（支援剛觸發＋提早 0～60 分鐘進區間預警）
- /subscriptions / /unsubscribe       : 查看本頻道所有訂閱並透過互動多選選單一鍵取消

[玩家名冊與系統維運]
- /user_add / /user_remove            : 每位 Discord 使用者獨立管理個人玩家釘選置頂與自訂別稱（跨伺服器與私訊共用、互不影響）
- /sync_rank_users                    : 批次匯入最新大富翁排行至選單（全域 10 分鐘冷卻，Bot 擁有者豁免）
- /set_intervals / /status / /db_optimize / /blacklist / 右鍵「管理 Bot 黑名單」 / /force_bind / /force_unbind / 右鍵「強制解除 ACGN 綁定」 : 排程週期、運行狀態與賽季實時倒數（含博物館快取統計與一鍵清除）、資料庫壓縮優化、全域黑名單管理與強制綁定／解綁帳號（限團隊 Owner／Admin）
"""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import gc
import io
import json
import logging
import math
import os
import signal
import re
import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote as url_quote

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

from ddp_client import (
    ACGNStockClient,
    BASE_URL,
    DDPRealtimeWatcher,
    MUSEUM_BASE_URL,
    VIP_MAX_SCORE_FACTOR,
    VIP_PREVIOUS_SEASON_SCORE_WEIGHT,
    calculate_pe_ratios,
    estimate_next_season_capital,
    extract_acgn_company_id,
    extract_acgn_links,
    extract_acgn_user_id,
    extract_museum_company_link,
    get_vip_thresholds,
    normalize_museum_round_title,
    round_vip_score,
)
from storage import SavedUser, SubscriptionStore

load_dotenv()
_LOG_TZ_UTC8 = timezone(timedelta(hours=8))


class _UTC8LogFormatter(logging.Formatter):
    """將日誌時間統一格式化為 UTC+8，避免雲端主機 UTC 與狀態面板時區不一致。"""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=_LOG_TZ_UTC8)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S")


logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
for _root_handler in logging.getLogger().handlers:
    _root_handler.setFormatter(_UTC8LogFormatter("%(asctime)s [%(levelname)s] %(message)s"))


class _MemoryLogHandler(logging.Handler):
    """常駐於記憶體的環形日誌緩衝區，供 /status 面板即時檢視與下載（不寫磁碟）。"""

    def __init__(self, maxlen: int = 500) -> None:
        super().__init__()
        self.records: deque[tuple[int, str]] = deque(maxlen=maxlen)
        self.setFormatter(_UTC8LogFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%m/%d %H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.records.append((record.levelno, msg))
        except Exception:
            pass

    def get_lines(self, *, warnings_only: bool = False) -> list[str]:
        min_lvl = logging.WARNING if warnings_only else logging.NOTSET
        return [line for lvl, line in list(self.records) if lvl >= min_lvl]


MEMORY_LOG_HANDLER = _MemoryLogHandler(maxlen=500)
logging.getLogger().addHandler(MEMORY_LOG_HANDLER)
log = logging.getLogger("acgn-stock-bot")

SCHEDULE_CHECK_SECONDS = max(15, int(os.getenv("SCHEDULE_CHECK_SECONDS", "30")))
CATALOG_REFRESH_MINUTES = max(5, int(os.getenv("CATALOG_REFRESH_MINUTES", "15")))
RANK_SYNC_HOURS = max(1, int(os.getenv("RANK_SYNC_HOURS", "6")))
MUSEUM_PREFETCH_ENABLED = os.getenv("MUSEUM_PREFETCH_ENABLED", "true").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
try:
    MUSEUM_PREFETCH_DELAY_SEC = max(0.5, float(os.getenv("MUSEUM_PREFETCH_DELAY_SEC", "2.0")))
except ValueError:
    MUSEUM_PREFETCH_DELAY_SEC = 2.0
FOUNDATION_EXPIRE_SECONDS = 43200  # 官方 config.js foundExpireTime = 43,200,000 ms（12 小時）

PRICE_FIELD_LABEL = {
    "lastPrice": "最後價格",
    "listPrice": "參考價格",
}
MARKET_EVENT_META: dict[str, dict[str, str | None]] = {
    "price_update": {
        "label": "📈 股價更新",
        "short": "股價更新",
        "begin_key": "recordListPriceBegin",
        "end_key": "recordListPriceEnd",
        "threshold_key": None,
        "threshold_label": None,
    },
    "high_release": {
        "label": "⬆️ 高價釋股",
        "short": "高價釋股",
        "begin_key": "releaseStocksForHighPriceBegin",
        "end_key": "releaseStocksForHighPriceEnd",
        "threshold_key": "highPriceThreshold",
        "threshold_label": "高價公司價格下限",
    },
    "low_release": {
        "label": "⬇️ 低量釋股",
        "short": "低量釋股",
        "begin_key": "releaseStocksForNoDealBegin",
        "end_key": "releaseStocksForNoDealEnd",
        "threshold_key": "lowPriceThreshold",
        "threshold_label": "低價公司價格上限",
    },
}
MARKET_EVENT_ORDER = ("price_update", "high_release", "low_release")
MARKET_BEGIN_KEY_TO_EVENT = {
    str(meta["begin_key"]): ev_key for ev_key, meta in MARKET_EVENT_META.items()
}
MARKET_NOTIFY_MODE_LABEL = {
    "both": "觸發＋進區間",
    "triggered": "僅剛觸發",
    "window_start": "僅進區間提醒",
}


TZ_HKT = timezone(timedelta(hours=8))


def _now_sec_str() -> str:
    """回傳 UTC+8（台灣／香港時間）精確到秒的字串，供 Embed 底部 Footer 顯示。"""
    return datetime.now(TZ_HKT).strftime("%Y/%m/%d %H:%M:%S")


def _format_utc8_ts(ts: float | int) -> str:
    """將 Unix 時間戳格式化為可讀的 UTC+8 時間字串（YYYY-MM-DD HH:MM:SS (UTC+8)）。"""
    return datetime.fromtimestamp(float(ts), tz=TZ_HKT).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")


def _set_timed_footer(embed: discord.Embed, text: str = "") -> None:
    """在 Embed 底部 Footer 統一附上精確到秒的時間（取代 Discord 僅顯示到分鐘的原生 timestamp）。"""
    ts = _now_sec_str()
    embed.set_footer(text=f"{text}｜{ts}" if text else ts)


def _moegirl_search_link(name: str) -> str:
    """產生萌娘百科與維基百科繁體搜尋連結（若有同名條目會自動跳轉）。"""
    clean = str(name or "").strip()
    if not clean:
        return ""
    q = url_quote(clean, safe="")
    label = truncate_label(clean, 30)
    moegirl_url = f"https://zh.moegirl.org.cn/index.php?search={q}&variant=zh-hant"
    wiki_url = f"https://zh.wikipedia.org/w/index.php?search={q}&variant=zh-hant"
    return f"[🔍 萌娘百科]({moegirl_url})｜[🌐 維基百科]({wiki_url})（搜尋「{label}」）"


def _format_discord_markdown(raw: str, max_len: int = 3800, empty_text: str = "") -> str:
    """整理角色／新創簡介的原始 Markdown，讓 Discord Embed 完整正確渲染。"""
    text = str(raw or "").replace("\r\n", "\n").strip()
    if not text:
        return empty_text
    # 將 Discord 不渲染的四級以上標題轉為三級標題
    text = re.sub(r"(?m)^#{4,6}\s+", "### ", text)
    # 將 Markdown 水平分隔線轉為清晰視覺分隔線
    text = re.sub(r"(?m)^\s*(?:[-*_]\s*){3,}$", "──────────", text)
    # 將 Discord Embed 不支援的行內圖片語法轉為可點擊連結
    text = re.sub(
        r"!\[([^\]]*)\]\((https?://[^)\s]+)\)",
        lambda m: f"[🖼️ {m.group(1).strip() or '圖片'}]({m.group(2)})",
        text,
    )
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 1].rstrip() + "…"
    return text


def _var_unix_sec(val: object) -> int | None:
    """將 dbVariables 時間值（EJSON $date、毫秒或秒數）統一轉為 Unix 秒數。"""
    sec = _ejson_unix_sec(val)
    if sec:
        return sec
    if isinstance(val, (int, float)) and val > 0:
        return int(val / 1000) if val > 1e12 else int(val)
    return None


DIRECTION_LABEL = {
    "above": "高於等於 (≥)",
    "below": "低於等於 (≤)",
}
SPECIAL_ACCOUNT_LABELS = {
    "!system": "⚙️ [系統]",
    "!FSC": "🏛️ [金管會]",
    "!none": "無",
    "!all": "📢 [全體]",
}
USER_ROLE_BADGES = {
    "superAdmin": "👑超級管理員",
    "generalManager": "📋營運總管",
    "fscMember": "🛡️金管會",
    "developer": "💻工程部",
    "planner": "📝企劃部",
}


def is_special_account_id(uid: str | None) -> bool:
    return bool(uid and str(uid).startswith("!"))


def format_user_display(
    uid: str | None,
    raw_name: str | None = None,
    roles: list[str] | None = None,
    fsc_member_ids: set[str] | None = None,
    user_roles_map: dict[str, list[str]] | None = None,
) -> str:
    """
    統一格式化帳號顯示名稱：
    - !system → ⚙️ [系統]
    - !FSC    → 🏛️ [金管會]
    - 金管會成員或系統權限組帳號會自動加上對應徽章標示
    """
    uid_str = str(uid or "").strip()
    if uid_str in SPECIAL_ACCOUNT_LABELS:
        return SPECIAL_ACCOUNT_LABELS[uid_str]
    if uid_str.startswith("!"):
        return f"⚙️ [系統:{uid_str[1:]}]"

    base = (raw_name or "").strip() or (uid_str[:8] if uid_str else "未知")
    badges: list[str] = []
    role_set = set(roles or [])
    if user_roles_map and uid_str in user_roles_map:
        role_set.update(user_roles_map[uid_str])
    if fsc_member_ids and uid_str in fsc_member_ids:
        role_set.add("fscMember")

    for rkey in ("superAdmin", "generalManager", "fscMember", "developer", "planner"):
        if rkey in role_set:
            badges.append(USER_ROLE_BADGES[rkey])

    if badges:
        return f"{base} [{'・'.join(badges)}]"
    return base


ORDER_WATCH_LABEL = {
    "both": "買單與賣單",
    "buy": "僅買單",
    "sell": "僅賣單",
}


def fmt_num(val: int | float | None, decimals: int = 0) -> str:
    if val is None:
        return "N/A"
    if decimals == 0:
        return f"{int(round(val)):,}"
    return f"{val:,.{decimals}f}"


def truncate_label(text: str, max_len: int = 100) -> str:
    return text if len(text) <= max_len else text[: max_len - 1] + "…"


def format_mentions(user_ids: list[int]) -> str | None:
    """將有效的 Discord User IDs 轉為去重後的 @提及 字串。"""
    unique = []
    seen = set()
    for uid in user_ids:
        if uid and uid > 0 and uid not in seen:
            unique.append(f"<@{uid}>")
            seen.add(uid)
    return " ".join(unique) if unique else None


def _build_push_content(embed: discord.Embed, mentions: str | None) -> str | None:
    """組合推播訊息本文（摘要標題置前＋@mention），讓手機端彈出通知時直接辨識通知類型與對象。"""
    title = str(embed.title or "").strip()
    if title and mentions:
        text = f"{title} {mentions}"
    elif title:
        text = title
    else:
        text = mentions or ""
    return text[:2000] if text else None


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
        )
        return f"[{disp}]({BASE_URL}/accountInfo/{uid})"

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
        )
        return f"[{disp}]({BASE_URL}/accountInfo/{uid})"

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


def _format_safe_error(action: str, exc: Exception, context: str = "") -> str:
    """記錄完整例外堆疊並回傳不含內部細節的錯誤代碼訊息給使用者。"""
    err_id = f"ERR-{secrets.token_hex(3).upper()}"
    ctx = f", {context}" if context else ""
    log.exception("%s 失敗 (%s%s): %s", action, err_id, ctx, exc)
    return f"{action}失敗，請稍後再試（錯誤代碼：`{err_id}`）。"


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
            uname = format_user_display(uid, user_map.get(uid), fsc_member_ids=bot.fsc_member_ids, user_roles_map=bot.user_roles_map)
            lines.append(f"`${fmt_num(o.get('unitPrice'))}` × `{fmt_num(remain)}` 股（{uname}）")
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
        )
        officer_tags = []
        if uid and uid == chair_uid:
            officer_tags.append("👑董事長")
        if uid and uid == mgr_uid:
            officer_tags.append("📋經理")
        tag_txt = f"（{'／'.join(officer_tags)}）" if officer_tags else ""
        lines.append(f"{idx}. **{uname}**{tag_txt} — `{fmt_num(stocks)}` 股（`{ratio:.2f}%`）")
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

        btn_overview = discord.ui.Button(
            label="總覽與本益比",
            style=discord.ButtonStyle.primary if active_tab == "overview" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_overview.callback = self._on_overview
        self.add_item(btn_overview)

        btn_orders = discord.ui.Button(
            label="即時買賣單",
            style=discord.ButtonStyle.primary if active_tab == "orders" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_orders.callback = self._on_orders
        self.add_item(btn_orders)

        btn_directors = discord.ui.Button(
            label="股東持股排行",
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

        btn_election = discord.ui.Button(
            label="經理人競選",
            style=discord.ButtonStyle.primary if active_tab == "election" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_election.callback = self._on_election
        self.add_item(btn_election)

        if active_tab == "directors":
            if director_options:
                select = discord.ui.Select(
                    placeholder="點此選取本頁股東直接查看其資產與持股…",
                    min_values=1,
                    max_values=1,
                    options=director_options[:25],
                    row=1,
                )
                select.callback = self._on_select_director
                self.add_item(select)

            prev_btn = discord.ui.Button(
                label="◀️ 上一頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.directors_page <= 0),
                row=2,
            )
            prev_btn.callback = self._on_directors_prev
            self.add_item(prev_btn)

            page_btn = discord.ui.Button(
                label=f"第 {self.directors_page + 1} 頁",
                style=discord.ButtonStyle.secondary,
                disabled=True,
                row=2,
            )
            self.add_item(page_btn)

            next_btn = discord.ui.Button(
                label="下一頁 ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(not self.directors_has_next),
                row=2,
            )
            next_btn.callback = self._on_directors_next
            self.add_item(next_btn)

        if len(self.fuzzy_candidates) > 1:
            seen_cids: set[str] = set()
            f_opts: list[discord.SelectOption] = []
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
            if len(f_opts) > 1:
                fuzzy_select = discord.ui.Select(
                    placeholder="切換其他模糊搜尋符合的公司…",
                    min_values=1,
                    max_values=1,
                    options=f_opts,
                    row=3,
                )
                fuzzy_select.callback = self._on_select_fuzzy_company
                self.add_item(fuzzy_select)

        btn_my_holding = discord.ui.Button(
            label="🔒 我的持股",
            style=discord.ButtonStyle.success,
            row=4,
        )
        btn_my_holding.callback = self._on_my_holding
        self.add_item(btn_my_holding)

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



def resolve_lv5_competition(
    top_vips: list[dict] | None,
    base_lv5_threshold: float,
    user_id: str | None = None,
) -> dict:
    """
    依該公司前 10 名 VIP（companyVips，按分數高到低、建立時間早到晚）計算實際 Lv.5 門檻：
    - 若玩家已在前 7 名：安全線為 max(基礎門檻, 第 8 名分數)
    - 若玩家未在前 7 名且第 7 名分數 >= 基礎門檻：須超越第 7 名（rank7 + 0.001）
    - 否則無額外競爭，維持基礎門檻
    """
    vips = sorted(
        top_vips or [],
        key=lambda v: (-float(v.get("score") or 0.0), _ejson_unix_sec(v.get("createdAt")) or 0),
    )
    user_rank: int | None = None
    if user_id:
        for idx, v in enumerate(vips, start=1):
            if str(v.get("userId") or "") == user_id:
                user_rank = idx
                break

    rank7_score = round_vip_score(float(vips[6].get("score") or 0.0)) if len(vips) >= 7 else None
    rank8_score = round_vip_score(float(vips[7].get("score") or 0.0)) if len(vips) >= 8 else None
    in_top7 = user_rank is not None and user_rank <= 7

    if in_top7:
        if rank8_score is not None and rank8_score > base_lv5_threshold:
            effective = rank8_score
            is_comp = True
        else:
            effective = base_lv5_threshold
            is_comp = False
    else:
        if rank7_score is not None and rank7_score >= base_lv5_threshold:
            effective = round_vip_score(rank7_score + 0.001)
            is_comp = True
        else:
            effective = base_lv5_threshold
            is_comp = False

    return {
        "baseThreshold": base_lv5_threshold,
        "effectiveThreshold": effective,
        "rank7Score": rank7_score,
        "rank8Score": rank8_score,
        "userRank": user_rank,
        "inTop7": in_top7,
        "isCompetitive": is_comp,
    }


def compute_vip_plan_rows(
    vip_entries: list[dict],
    mode: str = "maintain",
) -> dict:
    """
    依 ACGN Stock 官方規則（dbVips.js / buyProduct.js / adjustPreviousSeasonVipScores.js /
    dbUserOwnedProducts.js / summarizeAndDistributeProfits.js）計算玩家各 VIP 公司：
    - 本季已購金額與單季 10% 購買額度剩餘值
    - VIP 分數超額（溢位）或缺額（需補購金額區間 1.2×～1.0×）
    - 比對剩餘可用額度之額度缺口
    - 下季預估需購金額（×0.80 衰減＋增資後新資本額）
    """
    rows: list[dict] = []
    total_cur_min = 0
    total_cur_max = 0
    total_next_min = 0
    total_next_max = 0
    total_vip_spent = 0
    met_count = 0
    deficit_count = 0
    cur_over_rem_quota_count = 0
    next_over_quota_count = 0
    has_lv5 = False

    for entry in vip_entries:
        level = int(entry.get("level") or 0)
        score = float(entry.get("score") or 0.0)
        capital = int(entry.get("capital") or 0)
        next_capital = int(entry.get("nextCapital") or capital)
        if capital <= 0:
            continue

        if mode == "upgrade":
            target_level = min(5, level + 1)
        else:
            target_level = max(1, level)

        if target_level == 5:
            has_lv5 = True

        cur_thresholds = get_vip_thresholds(capital)
        next_thresholds = get_vip_thresholds(next_capital)

        lv5_info = entry.get("lv5Info")
        if target_level == 5 and isinstance(lv5_info, dict):
            cur_target = float(lv5_info.get("effectiveThreshold") or cur_thresholds[5])
        else:
            cur_target = cur_thresholds[target_level]
        cur_diff_score = round_vip_score(score - cur_target)
        if cur_diff_score >= 0:
            cur_surplus_score = cur_diff_score
            cur_need_score = 0.0
            cur_cost_min = 0
            cur_cost_max = 0
            met_count += 1
        else:
            cur_surplus_score = 0.0
            cur_need_score = abs(cur_diff_score)
            cur_cost_min = math.ceil(cur_need_score / VIP_MAX_SCORE_FACTOR)
            cur_cost_max = math.ceil(cur_need_score)
            deficit_count += 1

        cur_quota = math.ceil(capital * 0.1)
        cur_spent = int(entry.get("spentThisSeason") or 0)
        cur_rem_quota = max(0, cur_quota - cur_spent)
        cur_over_rem_quota = cur_cost_min > cur_rem_quota
        cur_quota_shortfall = max(0, cur_cost_min - cur_rem_quota)
        cur_tight_rem_quota = (not cur_over_rem_quota) and (cur_cost_max > cur_rem_quota)

        # 下季預測：假設本季達成目標門檻（若目前分數已高於目標則保留現有分數），換季乘以 0.80
        end_of_cur_score = max(score, cur_target)
        next_start_score = round_vip_score(end_of_cur_score * VIP_PREVIOUS_SEASON_SCORE_WEIGHT)
        next_target = next_thresholds[target_level]
        next_diff_score = round_vip_score(next_start_score - next_target)
        if next_diff_score >= 0:
            next_surplus_score = next_diff_score
            next_need_score = 0.0
            next_cost_min = 0
            next_cost_max = 0
        else:
            next_surplus_score = 0.0
            next_need_score = abs(next_diff_score)
            next_cost_min = math.ceil(next_need_score / VIP_MAX_SCORE_FACTOR)
            next_cost_max = math.ceil(next_need_score)

        next_quota = math.ceil(next_capital * 0.1)
        next_over_quota = next_cost_min > next_quota

        total_cur_min += cur_cost_min
        total_cur_max += cur_cost_max
        total_next_min += next_cost_min
        total_next_max += next_cost_max
        total_vip_spent += cur_spent
        if cur_over_rem_quota:
            cur_over_rem_quota_count += 1
        if next_over_quota:
            next_over_quota_count += 1

        rows.append(
            {
                "companyId": entry["companyId"],
                "companyName": entry["companyName"],
                "level": level,
                "targetLevel": target_level,
                "score": score,
                "capital": capital,
                "nextCapital": next_capital,
                "curTarget": cur_target,
                "curDiffScore": cur_diff_score,
                "curSurplusScore": cur_surplus_score,
                "curNeedScore": cur_need_score,
                "curCostMin": cur_cost_min,
                "curCostMax": cur_cost_max,
                "curQuota": cur_quota,
                "curSpent": cur_spent,
                "curRemQuota": cur_rem_quota,
                "curOverRemQuota": cur_over_rem_quota,
                "curQuotaShortfall": cur_quota_shortfall,
                "curTightRemQuota": cur_tight_rem_quota,
                "voucherSpent": int(entry.get("voucherSpent") or 0),
                "moneySpent": int(entry.get("moneySpent") or 0),
                "amountThisSeason": int(entry.get("amountThisSeason") or 0),
                "nextStartScore": next_start_score,
                "nextTarget": next_target,
                "nextDiffScore": next_diff_score,
                "nextSurplusScore": next_surplus_score,
                "nextNeedScore": next_need_score,
                "nextCostMin": next_cost_min,
                "nextCostMax": next_cost_max,
                "nextQuota": next_quota,
                "nextOverQuota": next_over_quota,
                "lv5Info": lv5_info,
            }
        )

    return {
        "rows": rows,
        "totalCurMin": total_cur_min,
        "totalCurMax": total_cur_max,
        "totalNextMin": total_next_min,
        "totalNextMax": total_next_max,
        "totalVipSpent": total_vip_spent,
        "metCount": met_count,
        "deficitCount": deficit_count,
        "curOverRemQuotaCount": cur_over_rem_quota_count,
        "nextOverQuotaCount": next_over_quota_count,
        "hasLv5": has_lv5,
    }


def _fmt_cost_range(c_min: int, c_max: int) -> str:
    if c_max <= 0:
        return "已達標 (`$0`)"
    if c_min == c_max:
        return f"`${fmt_num(c_min)}`"
    return f"`${fmt_num(c_min)}`～`${fmt_num(c_max)}`"


def build_vip_purchases_embed(
    plan_context: dict,
    page: int = 0,
    per_page: int = 8,
) -> tuple[discord.Embed, int]:
    """組裝 /vip_plan 的「本季購買明細」分頁 Embed，回傳 (embed, total_pages)。"""
    player_name = plan_context["playerName"]
    user_id = plan_context["userId"]
    season_summary = plan_context.get("seasonPurchases") or {}
    company_rows: list[dict] = season_summary.get("companies") or []
    recent_logs: list[dict] = season_summary.get("recentLogs") or []

    total_pages = max(1, math.ceil(len(company_rows) / per_page))
    page = max(0, min(page, total_pages - 1))

    embed = discord.Embed(
        title=f"🧾 {player_name} — 本季產品購買明細",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        color=discord.Color.blue(),
    )

    total_spent = int(season_summary.get("totalSpent") or 0)
    total_amount = int(season_summary.get("totalAmount") or 0)
    total_voucher = int(season_summary.get("totalVoucherCost") or 0)
    total_money = int(season_summary.get("totalMoneyCost") or 0)
    purchase_count = int(season_summary.get("purchaseCount") or 0)

    embed.add_field(
        name="本季已購總額",
        value=f"**`${fmt_num(total_spent)}`**（`{len(company_rows)}` 家）",
        inline=True,
    )
    embed.add_field(
        name="付款分拆（券／現）",
        value=f"消費券 `${fmt_num(total_voucher)}`\n現金 `${fmt_num(total_money)}`",
        inline=True,
    )
    embed.add_field(
        name="購買件數／筆數",
        value=f"`{fmt_num(total_amount)}` 件（`{fmt_num(purchase_count)}` 筆）",
        inline=True,
    )

    if not company_rows:
        embed.description = "本商業季度尚未查到任何產品購買紀錄。"
    else:
        start = page * per_page
        page_rows = company_rows[start : start + per_page]
        lines: list[str] = []
        for idx, c in enumerate(page_rows, start=start + 1):
            c_url = f"{BASE_URL}/company/detail/{c['companyId']}"
            vip_lv = c.get("vipLevel")
            vip_tag = f"`VIP Lv.{vip_lv}`" if vip_lv is not None else "`非VIP`"
            quota = c.get("quota")
            rem = c.get("remQuota")
            quota_str = (
                f"｜上限 `${fmt_num(quota)}`（剩 `${fmt_num(rem)}`）"
                if quota is not None and rem is not None
                else ""
            )
            pay_parts: list[str] = []
            if c.get("voucherSpent"):
                pay_parts.append(f"券`${fmt_num(c['voucherSpent'])}`")
            if c.get("moneySpent"):
                pay_parts.append(f"現`${fmt_num(c['moneySpent'])}`")
            pay_str = f"（{' / '.join(pay_parts)}）" if pay_parts else ""
            lines.append(
                f"{idx}. **[{c['companyName']}]({c_url})** {vip_tag}\n"
                f"　已購 `${fmt_num(c['spent'])}`（`{fmt_num(c['totalAmount'])}` 件）{pay_str}{quota_str}"
            )
        note = ""
        if season_summary.get("truncated"):
            note = "註：本季購買紀錄筆數過多，僅統計最新頁數範圍。\n\n"
        desc = note + "\n".join(lines)
        embed.description = desc if len(desc) <= 4090 else desc[:4085] + "\n…"

    if page == 0 and recent_logs:
        log_lines: list[str] = []
        for lg in recent_logs[:5]:
            ts_sec = int(lg["createdAtMs"]) // 1000 if lg.get("createdAtMs") else 0
            ts_str = f"<t:{ts_sec}:f>" if ts_sec > 0 else "時間未知"
            cname = lg.get("companyName") or lg.get("companyId") or "未知公司"
            pay_bits: list[str] = []
            if lg.get("voucherCost"):
                pay_bits.append(f"券`${fmt_num(lg['voucherCost'])}`")
            if lg.get("moneyCost"):
                pay_bits.append(f"現`${fmt_num(lg['moneyCost'])}`")
            pay_txt = " + ".join(pay_bits) if pay_bits else f"`${fmt_num(lg.get('totalCost', 0))}`"
            log_lines.append(f"• {ts_str}｜**{cname}** ×`{lg.get('amount', 0)}`（{pay_txt}）")
        embed.add_field(
            name="🕒 最近 5 筆購買紀錄",
            value="\n".join(log_lines)[:1020],
            inline=False,
        )

    embed.set_footer(
        text=f"第 {page + 1}/{total_pages} 頁｜資料來源：userOwnedProducts＋accountInfoLog（本商業季度）"
    )
    return embed, total_pages


def compute_vip_ladder_rows(vip_entries: list[dict]) -> dict:
    """
    計算清單內每家公司從目前分數出發，逐階升級至 Lv.1～Lv.5 的本季需購金額（1.2×～1.0×）、
    下季保級預估、Lv.1～4 固定單階增量，以及 Lv.5 實時前 7 名競爭門檻。
    """
    rows: list[dict] = []
    totals_by_level: dict[int, dict[str, int]] = {
        lv: {"costMin": 0, "costMax": 0, "metCount": 0, "deficitCount": 0, "overRemQuotaCount": 0}
        for lv in range(1, 6)
    }

    for entry in vip_entries:
        capital = int(entry.get("capital") or 0)
        if capital <= 0:
            continue
        next_capital = int(entry.get("nextCapital") or capital)
        level = int(entry.get("level") or 0)
        score = float(entry.get("score") or 0.0)
        cur_quota = math.ceil(capital * 0.1)
        cur_spent = int(entry.get("spentThisSeason") or 0)
        cur_rem_quota = max(0, cur_quota - cur_spent)
        thresholds = get_vip_thresholds(capital)
        next_thresholds = get_vip_thresholds(next_capital)
        lv5_info = entry.get("lv5Info") if isinstance(entry.get("lv5Info"), dict) else None

        # Lv.1～4 等距線性單階增量（0.2 × base）
        unit_step_score = thresholds[1]
        unit_step_min = math.ceil(unit_step_score / VIP_MAX_SCORE_FACTOR) if unit_step_score > 0 else 0
        unit_step_max = math.ceil(unit_step_score) if unit_step_score > 0 else 0

        steps: list[dict] = []
        for lv in range(1, 6):
            base_th = thresholds[lv]
            is_lv5_comp = False
            if lv == 5 and lv5_info:
                th = float(lv5_info.get("effectiveThreshold") or base_th)
                is_lv5_comp = bool(lv5_info.get("isCompetitive"))
            else:
                th = base_th

            # Lv.4→Lv.5 實際增量（競爭時會高於前幾階）
            prev_th = thresholds[lv - 1]
            step_delta_score = max(0.0, round_vip_score(th - prev_th))
            step_delta_min = math.ceil(step_delta_score / VIP_MAX_SCORE_FACTOR) if step_delta_score > 0 else 0
            step_delta_max = math.ceil(step_delta_score) if step_delta_score > 0 else 0

            diff = round_vip_score(score - th)
            if diff >= 0:
                surplus = diff
                need_score = 0.0
                cost_min = 0
                cost_max = 0
                over_rem = False
                tight_rem = False
                totals_by_level[lv]["metCount"] += 1
            else:
                surplus = 0.0
                need_score = abs(diff)
                cost_min = math.ceil(need_score / VIP_MAX_SCORE_FACTOR)
                cost_max = math.ceil(need_score)
                over_rem = cost_min > cur_rem_quota
                tight_rem = (not over_rem) and (cost_max > cur_rem_quota)
                totals_by_level[lv]["deficitCount"] += 1
                totals_by_level[lv]["costMin"] += cost_min
                totals_by_level[lv]["costMax"] += cost_max
                if over_rem:
                    totals_by_level[lv]["overRemQuotaCount"] += 1

            # 假設本季達成該階門檻後，下季 ×0.80 衰減之基礎保級預估
            end_score = max(score, th)
            next_start = round_vip_score(end_score * VIP_PREVIOUS_SEASON_SCORE_WEIGHT)
            next_th = next_thresholds[lv]
            n_need = max(0.0, round_vip_score(next_th - next_start))
            n_min = math.ceil(n_need / VIP_MAX_SCORE_FACTOR) if n_need > 0 else 0
            n_max = math.ceil(n_need) if n_need > 0 else 0

            steps.append(
                {
                    "targetLevel": lv,
                    "baseThreshold": base_th,
                    "threshold": th,
                    "isLv5Competitive": is_lv5_comp,
                    "surplusScore": surplus,
                    "needScore": need_score,
                    "costMin": cost_min,
                    "costMax": cost_max,
                    "stepDeltaMin": step_delta_min,
                    "stepDeltaMax": step_delta_max,
                    "nextCostMin": n_min,
                    "nextCostMax": n_max,
                    "overRemQuota": over_rem,
                    "tightRemQuota": tight_rem,
                }
            )

        rows.append(
            {
                "companyId": entry["companyId"],
                "companyName": entry["companyName"],
                "level": level,
                "score": score,
                "capital": capital,
                "curQuota": cur_quota,
                "curSpent": cur_spent,
                "curRemQuota": cur_rem_quota,
                "unitStepMin": unit_step_min,
                "unitStepMax": unit_step_max,
                "lv5Info": lv5_info,
                "steps": steps,
            }
        )

    return {
        "rows": rows,
        "totalsByLevel": totals_by_level,
    }


def build_vip_ladder_embed(
    plan_context: dict,
    page: int = 0,
    per_page: int = 3,
) -> tuple[discord.Embed, int]:
    """組裝 /vip_plan 的「逐階升級試算（Lv.1～Lv.5）」分頁 Embed（含 Lv.5 實時前 7 名門檻）。"""
    calc = compute_vip_ladder_rows(plan_context["entries"])
    rows = calc["rows"]
    totals = calc["totalsByLevel"]
    total_pages = max(1, math.ceil(len(rows) / per_page))
    page = max(0, min(page, total_pages - 1))

    player_name = plan_context["playerName"]
    user_id = plan_context["userId"]
    embed = discord.Embed(
        title=f"📈 {player_name} — VIP 逐階升級試算（Lv.1～Lv.5）",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        color=discord.Color.orange(),
    )

    lv1_3_lines = []
    for lv in (1, 2, 3):
        t = totals[lv]
        warn = f" ⚠️{t['overRemQuotaCount']}家超額度" if t["overRemQuotaCount"] else ""
        lv1_3_lines.append(f"**Lv.{lv}**：{_fmt_cost_range(t['costMin'], t['costMax'])}{warn}")
    lv4_5_lines = []
    for lv in (4, 5):
        t = totals[lv]
        warn = f" ⚠️{t['overRemQuotaCount']}家超額度" if t["overRemQuotaCount"] else ""
        tag = "（含前7競爭）" if lv == 5 else ""
        lv4_5_lines.append(f"**Lv.{lv}**{tag}：{_fmt_cost_range(t['costMin'], t['costMax'])}{warn}")

    embed.add_field(name=f"全清單合計（共 {len(rows)} 家）", value="\n".join(lv1_3_lines), inline=True)
    embed.add_field(name="高階目標合計", value="\n".join(lv4_5_lines), inline=True)

    vouchers = plan_context.get("vouchers")
    money = plan_context.get("money")
    if vouchers is not None or money is not None:
        w_lines = []
        if vouchers is not None:
            w_lines.append(f"消費券 `${fmt_num(vouchers)}`")
        if money is not None:
            w_lines.append(f"現金 `${fmt_num(money)}`")
        embed.add_field(name="帳號餘額參考", value="\n".join(w_lines), inline=True)

    if not rows:
        embed.description = "目前查無可試算的 VIP 或持股公司。"
    else:
        start = page * per_page
        page_rows = rows[start : start + per_page]
        blocks: list[str] = []
        for idx, r in enumerate(page_rows, start=start + 1):
            c_url = f"{BASE_URL}/company/detail/{r['companyId']}"
            lv5_info = r.get("lv5Info") or {}
            rank_tag = f"｜前7第 `{lv5_info['userRank']}` 名" if lv5_info.get("inTop7") else ""
            header = (
                f"{idx}. **[{r['companyName']}]({c_url})** `Lv.{r['level']}`{rank_tag}\n"
                f"　分數 `{r['score']:,.1f}`｜已購 `${fmt_num(r['curSpent'])}` / 剩餘額度 `${fmt_num(r['curRemQuota'])}`"
                f"｜Lv.1～4 每階 `+{fmt_num(r['unitStepMin'])}`～`{fmt_num(r['unitStepMax'])}`"
            )
            step_lines = [header]
            for s in r["steps"]:
                lv = s["targetLevel"]
                if lv == 5 and s["isLv5Competitive"]:
                    th_label = (
                        f"前7線 `{s['threshold']:,.1f}`(基礎`{s['baseThreshold']:,.1f}`)"
                        if not lv5_info.get("inTop7")
                        else f"守前7線 `{s['threshold']:,.1f}`"
                    )
                elif lv == 5:
                    th_label = f"門檻 `{s['threshold']:,.1f}`(前7未滿)"
                else:
                    th_label = f"門檻 `{s['threshold']:,.1f}`"

                if s["needScore"] <= 0:
                    st = f"✅ 已達標(`+{s['surplusScore']:,.1f}`分)"
                else:
                    st = f"尚需 {_fmt_cost_range(s['costMin'], s['costMax'])}"
                    if s["overRemQuota"]:
                        st += " ⚠️超額度"
                    elif s["tightRemQuota"]:
                        st += " ⚡需買1.2×"

                if lv == 5 and s["isLv5Competitive"]:
                    tail = f"Lv.4→5 增量 `${fmt_num(s['stepDeltaMin'])}`～`${fmt_num(s['stepDeltaMax'])}`"
                else:
                    tail = f"下季保級 {_fmt_cost_range(s['nextCostMin'], s['nextCostMax'])}"
                step_lines.append(f"　• `Lv.{lv}`（{th_label}）：{st}｜{tail}")
            blocks.append("\n".join(step_lines))

        desc = (
            "以下列出每家公司升至各階所需補購金額（1.2×～1.0×）；`Lv.5` 已即時納入前 7 名競爭分數線：\n\n"
            + "\n\n".join(blocks)
        )
        embed.description = desc if len(desc) <= 4090 else desc[:4085] + "\n…"

    embed.set_footer(
        text=f"第 {page + 1}/{total_pages} 頁｜Lv.1～4 為等距線性門檻；Lv.5 取 max(基礎門檻, 第7名競爭線)"
    )
    return embed, total_pages


def build_vip_plan_embed(
    plan_context: dict,
    mode: str = "maintain",
    page: int = 0,
    per_page: int = 6,
) -> tuple[discord.Embed, int]:
    """組裝 /vip_plan 互動 Embed（保級／升下一級／本季購買明細），回傳 (embed, total_pages)。"""
    if mode == "purchases":
        return build_vip_purchases_embed(plan_context, page=page, per_page=8)
    if mode == "ladder":
        return build_vip_ladder_embed(plan_context, page=page, per_page=3)

    calc = compute_vip_plan_rows(plan_context["entries"], mode=mode)
    rows = calc["rows"]
    total_pages = max(1, math.ceil(len(rows) / per_page))
    page = max(0, min(page, total_pages - 1))

    mode_label = "升下一級模式" if mode == "upgrade" else "保級模式"
    player_name = plan_context["playerName"]
    user_id = plan_context["userId"]
    vouchers = plan_context.get("vouchers")
    money = plan_context.get("money")
    total_vip_count = plan_context.get("totalVipCount", len(rows))
    sealed_skipped = plan_context.get("sealedSkipped", 0)
    season_summary = plan_context.get("seasonPurchases") or {}

    embed = discord.Embed(
        title=f"🛍️ {player_name} — VIP 產品消費規劃（{mode_label}）",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        color=discord.Color.purple() if mode == "upgrade" else discord.Color.teal(),
    )

    # Field 1: 本季已購狀態
    season_spent = int(season_summary.get("totalSpent") or 0)
    season_v = int(season_summary.get("totalVoucherCost") or 0)
    season_m = int(season_summary.get("totalMoneyCost") or 0)
    season_co_cnt = len(season_summary.get("companies") or [])
    bought_lines = [f"合計 **`${fmt_num(season_spent)}`**（`{season_co_cnt}` 家）"]
    if season_v or season_m:
        bought_lines.append(f"券 `${fmt_num(season_v)}`｜現 `${fmt_num(season_m)}`")
    else:
        bought_lines.append("本季尚無購買紀錄")
    embed.add_field(name="本季已購狀態", value="\n".join(bought_lines), inline=True)

    # Field 2: 超額 / 缺額與下季預估
    cur_total_str = _fmt_cost_range(calc["totalCurMin"], calc["totalCurMax"])
    next_total_str = _fmt_cost_range(calc["totalNextMin"], calc["totalNextMax"])
    status_lines = [
        f"✅超額 `{calc['metCount']}` 家｜❌缺額 `{calc['deficitCount']}` 家",
        f"本季尚缺：{cur_total_str}",
        f"下季預估：{next_total_str}",
    ]
    if calc["curOverRemQuotaCount"] > 0:
        status_lines.append(f"⚠️ `{calc['curOverRemQuotaCount']}` 家剩餘額度不足")
    embed.add_field(name="超額／缺額總計", value="\n".join(status_lines), inline=True)

    # Field 3: 帳號餘額參考
    wallet_lines: list[str] = []
    if vouchers is not None:
        wallet_lines.append(f"消費券 `${fmt_num(vouchers)}`")
        if calc["totalCurMax"] > 0:
            if vouchers >= calc["totalCurMax"]:
                wallet_lines.append("✅ 券可全額覆蓋本季缺額")
            elif vouchers >= calc["totalCurMin"]:
                cash_hi = calc["totalCurMax"] - vouchers
                wallet_lines.append(f"扣券最多補 `${fmt_num(cash_hi)}`")
            else:
                cash_lo = calc["totalCurMin"] - vouchers
                cash_hi = calc["totalCurMax"] - vouchers
                wallet_lines.append(f"扣券補 `${fmt_num(cash_lo)}`～`${fmt_num(cash_hi)}`")
    if money is not None:
        wallet_lines.append(f"現金 `${fmt_num(money)}`")
    if wallet_lines:
        embed.add_field(name="帳號餘額參考", value="\n".join(wallet_lines), inline=True)

    start = page * per_page
    page_rows = rows[start : start + per_page]
    lines: list[str] = []
    for idx, r in enumerate(page_rows, start=start + 1):
        c_url = f"{BASE_URL}/company/detail/{r['companyId']}"
        lv_str = (
            f"Lv.{r['level']}→Lv.{r['targetLevel']}"
            if r["targetLevel"] != r["level"]
            else f"Lv.{r['level']}"
        )
        if r["curNeedScore"] <= 0:
            state_str = f"✅ 超額 `+{r['curSurplusScore']:,.1f}` 分"
        else:
            state_str = (
                f"❌ 缺額 `-{r['curNeedScore']:,.1f}` 分（需補 {_fmt_cost_range(r['curCostMin'], r['curCostMax'])}）"
            )
            if r["curOverRemQuota"]:
                state_str += f" ⚠️剩餘額度不足(缺口 `${fmt_num(r['curQuotaShortfall'])}`)"
            elif r["curTightRemQuota"]:
                state_str += " ⚡需買1.2×高價品"

        if r["nextNeedScore"] <= 0:
            next_part = f"已達標(`+{r['nextSurplusScore']:,.1f}`分)"
        else:
            next_part = _fmt_cost_range(r["nextCostMin"], r["nextCostMax"])
            if r["nextOverQuota"]:
                next_part += f"⚠️超上限"

        lines.append(
            f"{idx}. **[{r['companyName']}]({c_url})** `{lv_str}`"
            f"（`{r['score']:,.1f}` / `{r['curTarget']:,.1f}`）\n"
            f"　狀態：{state_str}\n"
            f"　本季已購：`${fmt_num(r['curSpent'])}` / 上限 `${fmt_num(r['curQuota'])}`（剩 `${fmt_num(r['curRemQuota'])}`）｜下季：{next_part}"
        )

    holding_added = int(plan_context.get("holdingAddedCount") or 0)
    vip_included = max(0, len(rows) - holding_added)
    if plan_context.get("fallbackFromHoldings"):
        header_notes: list[str] = [
            f"查無現有 VIP，已自動載入 `{len(rows)}` 家持股公司以 `Lv.0→Lv.1` 試算"
            + (f"（略過 `{sealed_skipped}` 家查封）" if sealed_skipped else "")
            + "；補購金額為 1.2×(高價品)～1.0×(低價品)"
        ]
    elif holding_added > 0:
        header_notes = [
            f"統計 `{len(rows)}` 家公司（含 `{vip_included}` 家 VIP 紀錄＋`{holding_added}` 家 `Lv.0` 持股"
            + (f"，略過 `{sealed_skipped}` 家查封" if sealed_skipped else "")
            + "）；補購金額為 1.2×(高價品)～1.0×(低價品)"
        ]
    else:
        header_notes = [
            f"統計 `{len(rows)}` 家有效 VIP 公司（共查得 `{total_vip_count}` 筆"
            + (f"，略過 `{sealed_skipped}` 家查封" if sealed_skipped else "")
            + "）；補購金額為 1.2×(高價品)～1.0×(低價品)"
        ]
    if calc["hasLv5"]:
        header_notes.append("註：Lv.5 除達分數門檻外，實際仍須名列該公司前 7 名。")

    desc_text = "\n".join(header_notes) + "\n\n" + "\n".join(lines)
    if len(desc_text) > 4090:
        desc_text = desc_text[:4085] + "\n…"
    embed.description = desc_text

    footer_parts = [
        f"第 {page + 1}/{total_pages} 頁",
        "下季預測＝本季達標後 ×0.80 衰減，依本季營利與增資率預估下季資本額",
    ]
    embed.set_footer(text="｜".join(footer_parts))
    return embed, total_pages


class VipPlanView(discord.ui.View):
    """互動切換保級／升下一級／本季購買明細與翻頁瀏覽。"""

    def __init__(self, plan_context: dict, mode: str = "maintain") -> None:
        super().__init__(timeout=300)
        self.plan_context = plan_context
        self.mode = mode
        self.page = 0
        self.total_pages = self._calc_total_pages()
        self._sync_buttons()

    def _calc_total_pages(self) -> int:
        if self.mode == "purchases":
            cnt = len((self.plan_context.get("seasonPurchases") or {}).get("companies") or [])
            return max(1, math.ceil(cnt / 8))
        if self.mode == "ladder":
            return max(1, math.ceil(len(self.plan_context["entries"]) / 3))
        return max(1, math.ceil(len(self.plan_context["entries"]) / 6))

    def _sync_buttons(self) -> None:
        self.btn_maintain.style = (
            discord.ButtonStyle.primary if self.mode == "maintain" else discord.ButtonStyle.secondary
        )
        self.btn_upgrade.style = (
            discord.ButtonStyle.primary if self.mode == "upgrade" else discord.ButtonStyle.secondary
        )
        self.btn_ladder.style = (
            discord.ButtonStyle.primary if self.mode == "ladder" else discord.ButtonStyle.secondary
        )
        self.btn_purchases.style = (
            discord.ButtonStyle.primary if self.mode == "purchases" else discord.ButtonStyle.secondary
        )
        self.btn_prev.disabled = self.page <= 0
        self.btn_next.disabled = self.page >= self.total_pages - 1

    async def _render(self, interaction: discord.Interaction) -> None:
        embed, self.total_pages = build_vip_plan_embed(
            self.plan_context,
            mode=self.mode,
            page=self.page,
        )
        self.page = max(0, min(self.page, self.total_pages - 1))
        self._sync_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="🛡️ 保級模式", style=discord.ButtonStyle.primary, row=0)
    async def btn_maintain(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "maintain"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="⬆️ 升下一級", style=discord.ButtonStyle.secondary, row=0)
    async def btn_upgrade(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "upgrade"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="📈 逐階升級試算", style=discord.ButtonStyle.secondary, row=0)
    async def btn_ladder(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "ladder"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="🧾 本季購買明細", style=discord.ButtonStyle.secondary, row=0)
    async def btn_purchases(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "purchases"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="◀️ 上一頁", style=discord.ButtonStyle.secondary, row=1)
    async def btn_prev(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.page > 0:
            self.page -= 1
        await self._render(interaction)

    @discord.ui.button(label="下一頁 ▶️", style=discord.ButtonStyle.secondary, row=1)
    async def btn_next(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.page < self.total_pages - 1:
            self.page += 1
        await self._render(interaction)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True


async def fetch_vip_plan_context(
    api: ACGNStockClient,
    store: SubscriptionStore,
    user_id: str,
    max_companies: int = 15,
) -> tuple[dict | None, str]:
    """抓取玩家 VIP 清單、本季已購產品與消費明細、帳號餘額與各公司詳細資料。"""
    max_pages = max(1, math.ceil(max_companies / 10))
    seasons, account_doc, user_http, vip_rows, holdings = await asyncio.gather(
        api.get_recent_seasons(),
        api.get_account_info(user_id),
        api.get_user_info_http(user_id),
        api.get_user_vip_titles(user_id, max_pages=max_pages),
        api.get_account_own_stocks(user_id, offset=0, limit=max_companies, include_seal=False),
    )

    profile = (account_doc or {}).get("profile") or {}
    player_name = profile.get("name") or (user_http or {}).get("name") or user_id
    if profile.get("name") or (user_http or {}).get("name"):
        await asyncio.to_thread(store.upsert_user, user_id=user_id, name=player_name)

    cur_season = seasons[0] if seasons else {}
    season_id = str(cur_season.get("_id") or "")
    begin_sec = _ejson_unix_sec(cur_season.get("beginDate"))
    season_begin_ms = (begin_sec * 1000) if begin_sec else 0

    owned_res: dict = {"byCompany": {}, "totalSpent": 0, "totalAmount": 0, "truncated": False}
    logs_res: dict = {
        "logs": [],
        "byCompany": {},
        "totalVoucherCost": 0,
        "totalMoneyCost": 0,
        "totalCost": 0,
        "purchaseCount": 0,
        "truncated": False,
    }
    if season_id:
        owned_res, logs_res = await asyncio.gather(
            api.get_user_current_season_owned_products(user_id, season_id),
            api.get_user_current_season_product_logs(user_id, season_begin_ms),
        )

    owned_by_co: dict[str, dict] = owned_res.get("byCompany") or {}
    logs_by_co: dict[str, dict] = logs_res.get("byCompany") or {}

    # 合併現有 VIP 紀錄與其他尚未建立 VIP 的持股公司（一律補入以 Lv.0→Lv.1 計算）
    fallback_from_holdings = (not vip_rows) and bool(holdings)
    target_vips: list[dict] = []
    seen_target_cids: set[str] = set()
    for v in vip_rows:
        cid = str(v.get("companyId") or "")
        if not cid or cid in seen_target_cids:
            continue
        seen_target_cids.add(cid)
        target_vips.append(v)
        if len(target_vips) >= max_companies:
            break

    holding_cids_added: set[str] = set()
    if len(target_vips) < max_companies:
        for h in holdings or []:
            cid = str(h.get("companyId") or "")
            if not cid or cid in seen_target_cids:
                continue
            seen_target_cids.add(cid)
            holding_cids_added.add(cid)
            target_vips.append({"companyId": cid, "level": 0, "score": 0.0})
            if len(target_vips) >= max_companies:
                break

    if not target_vips and not owned_by_co and not logs_by_co:
        return (
            None,
            f"玩家 **{player_name}** 目前查無 VIP 資格、持股或本季產品購買紀錄（可搭配 `company` 參數直接試算指定公司 Lv.1～5 門檻）。",
        )

    vip_level_map = {str(v.get("companyId") or ""): int(v.get("level") or 0) for v in vip_rows if v.get("companyId")}

    # 收集需要查詢公司詳情的 companyId（VIP 公司 + 本季有消費的非 VIP 公司，總計最多 30 家）
    vip_cids = [str(v.get("companyId") or "") for v in target_vips if v.get("companyId")]
    extra_bought_cids = [
        cid for cid in set(owned_by_co.keys()) | set(logs_by_co.keys())
        if cid and cid not in vip_cids
    ][:15]
    all_cids_to_load = vip_cids + extra_bought_cids

    sem = asyncio.Semaphore(4)

    vip_cid_set = set(vip_cids)

    async def _load_company(cid: str) -> tuple[str, dict | None, list[dict] | None]:
        async with sem:
            try:
                comp = await api.get_company_detail(cid)
            except Exception:
                comp = None
            top_vips = None
            if comp and not comp.get("isSeal") and cid in vip_cid_set:
                try:
                    top_vips = await api.get_company_vips(cid, level=None, offset=0)
                except Exception:
                    top_vips = None
        return cid, comp, top_vips

    comp_triples = await asyncio.gather(*(_load_company(cid) for cid in all_cids_to_load))
    comp_map: dict[str, dict] = {cid: comp for cid, comp, _ in comp_triples if comp}
    top_vips_map: dict[str, list[dict]] = {cid: tv for cid, _, tv in comp_triples if tv is not None}

    entries = []
    sealed_skipped = 0
    holding_added_count = 0
    for v in target_vips:
        cid = str(v.get("companyId") or "")
        comp = comp_map.get(cid)
        if not comp:
            continue
        if comp.get("isSeal"):
            sealed_skipped += 1
            continue
        if cid in holding_cids_added:
            holding_added_count += 1
        o_info = owned_by_co.get(cid) or {}
        l_info = logs_by_co.get(cid) or {}
        spent = int(o_info.get("spent") or l_info.get("totalCost") or 0)
        cap_val = int(comp.get("capital") or 0)
        base_lv5 = get_vip_thresholds(cap_val)[5] if cap_val > 0 else 0.0
        lv5_info = resolve_lv5_competition(top_vips_map.get(cid), base_lv5, user_id=user_id)
        entries.append(
            {
                "companyId": cid,
                "companyName": comp.get("companyName") or cid,
                "level": int(v.get("level") or 0),
                "score": float(v.get("score") or 0.0),
                "capital": cap_val,
                "nextCapital": estimate_next_season_capital(comp),
                "spentThisSeason": spent,
                "voucherSpent": int(l_info.get("voucherCost") or 0),
                "moneySpent": int(l_info.get("moneyCost") or 0),
                "amountThisSeason": int(o_info.get("totalAmount") or l_info.get("totalAmount") or 0),
                "lv5Info": lv5_info,
            }
        )

    # 組裝本季所有已購買公司清單（供「🧾 本季購買明細」分頁使用）
    bought_companies: list[dict] = []
    for cid in set(owned_by_co.keys()) | set(logs_by_co.keys()):
        if not cid:
            continue
        o_info = owned_by_co.get(cid) or {}
        l_info = logs_by_co.get(cid) or {}
        spent = int(o_info.get("spent") or l_info.get("totalCost") or 0)
        if spent <= 0:
            continue
        comp = comp_map.get(cid)
        cname = (comp or {}).get("companyName") or cid
        cap = int((comp or {}).get("capital") or 0)
        quota = math.ceil(cap * 0.1) if cap > 0 else None
        rem_quota = max(0, quota - spent) if quota is not None else None
        bought_companies.append(
            {
                "companyId": cid,
                "companyName": cname,
                "spent": spent,
                "totalAmount": int(o_info.get("totalAmount") or l_info.get("totalAmount") or 0),
                "voucherSpent": int(l_info.get("voucherCost") or 0),
                "moneySpent": int(l_info.get("moneyCost") or 0),
                "vipLevel": vip_level_map.get(cid),
                "quota": quota,
                "remQuota": rem_quota,
            }
        )
    bought_companies.sort(key=lambda x: x["spent"], reverse=True)

    recent_logs_named = []
    for lg in (logs_res.get("logs") or [])[:10]:
        cid = lg.get("companyId") or ""
        comp = comp_map.get(cid)
        recent_logs_named.append(
            {
                **lg,
                "companyName": (comp or {}).get("companyName") or cid,
            }
        )

    total_season_spent = int(owned_res.get("totalSpent") or logs_res.get("totalCost") or 0)
    total_season_amount = int(owned_res.get("totalAmount") or sum(x["totalAmount"] for x in bought_companies))

    return (
        {
            "userId": user_id,
            "playerName": player_name,
            "vouchers": profile.get("vouchers"),
            "money": profile.get("money"),
            "totalVipCount": len(vip_rows),
            "fallbackFromHoldings": fallback_from_holdings,
            "holdingAddedCount": holding_added_count,
            "sealedSkipped": sealed_skipped,
            "entries": entries,
            "seasonPurchases": {
                "seasonId": season_id,
                "totalSpent": total_season_spent,
                "totalAmount": total_season_amount,
                "totalVoucherCost": int(logs_res.get("totalVoucherCost") or 0),
                "totalMoneyCost": int(logs_res.get("totalMoneyCost") or 0),
                "purchaseCount": int(logs_res.get("purchaseCount") or 0),
                "truncated": bool(owned_res.get("truncated") or logs_res.get("truncated")),
                "companies": bought_companies,
                "recentLogs": recent_logs_named,
            },
        },
        "",
    )


async def build_single_company_vip_embed(
    api: ACGNStockClient,
    store: SubscriptionStore,
    company_query: str,
    user_id: str | None = None,
) -> tuple[discord.Embed | None, str]:
    """針對單一公司建立 Lv.1～Lv.5 完整 VIP 門檻、本季已購／剩餘額度、超額／缺額與下季預估 Embed。"""
    comp = await api.resolve_company(company_query)
    if not comp:
        return None, f"找不到符合「{company_query}」的公司。"

    cid = str(comp.get("_id") or "")
    cname = comp.get("companyName") or cid
    capital = int(comp.get("capital") or 0)
    next_capital = estimate_next_season_capital(comp)
    cur_quota = math.ceil(capital * 0.1) if capital > 0 else 0
    next_quota = math.ceil(next_capital * 0.1) if next_capital > 0 else 0

    cur_level = 0
    cur_score = 0.0
    spent = 0
    voucher_spent = 0
    money_spent = 0
    amount_bought = 0
    vouchers = None
    money = None
    player_name = None

    if user_id:
        seasons, account_doc, user_http, vip_rows = await asyncio.gather(
            api.get_recent_seasons(),
            api.get_account_info(user_id),
            api.get_user_info_http(user_id),
            api.get_user_vip_titles(user_id, max_pages=5),
        )
        profile = (account_doc or {}).get("profile") or {}
        player_name = profile.get("name") or (user_http or {}).get("name") or user_id
        vouchers = profile.get("vouchers")
        money = profile.get("money")
        if profile.get("name") or (user_http or {}).get("name"):
            await asyncio.to_thread(store.upsert_user, user_id=user_id, name=player_name)

        for v in vip_rows:
            if str(v.get("companyId") or "") == cid:
                cur_level = int(v.get("level") or 0)
                cur_score = float(v.get("score") or 0.0)
                break

        cur_season = seasons[0] if seasons else {}
        season_id = str(cur_season.get("_id") or "")
        begin_sec = _ejson_unix_sec(cur_season.get("beginDate"))
        season_begin_ms = (begin_sec * 1000) if begin_sec else 0
        if season_id:
            owned_res, logs_res = await asyncio.gather(
                api.get_user_current_season_owned_products(user_id, season_id),
                api.get_user_current_season_product_logs(user_id, season_begin_ms),
            )
            o_info = (owned_res.get("byCompany") or {}).get(cid) or {}
            l_info = (logs_res.get("byCompany") or {}).get(cid) or {}
            spent = int(o_info.get("spent") or l_info.get("totalCost") or 0)
            voucher_spent = int(l_info.get("voucherCost") or 0)
            money_spent = int(l_info.get("moneyCost") or 0)
            amount_bought = int(o_info.get("totalAmount") or l_info.get("totalAmount") or 0)

    try:
        top_vips = await api.get_company_vips(cid, level=None, offset=0)
    except Exception:
        top_vips = None

    rem_quota = max(0, cur_quota - spent)
    cur_thresholds = get_vip_thresholds(capital)
    next_thresholds = get_vip_thresholds(next_capital)
    lv5_info = resolve_lv5_competition(top_vips, cur_thresholds[5], user_id=user_id)

    title_who = f"{player_name} × {cname}" if player_name else cname
    embed = discord.Embed(
        title=f"🛍️ {title_who} — VIP Lv.1～5 消費門檻試算",
        url=f"{BASE_URL}/company/detail/{cid}",
        color=discord.Color.teal(),
    )

    cap_note = f"資本額 `${fmt_num(capital)}`"
    if next_capital != capital:
        cap_note += f"\n預估下季 `${fmt_num(next_capital)}`"
    vip_field_val = (
        f"目前：`Lv.{cur_level}`（分數 `{cur_score:,.1f}`）\n{cap_note}"
        if player_name
        else f"未綁定／未指定玩家（以 `Lv.0` 試算）\n{cap_note}"
    )
    embed.add_field(name="目前 VIP 與資本額", value=vip_field_val, inline=True)

    quota_lines = [
        f"單季 10% 上限 `${fmt_num(cur_quota)}`",
        f"本季已購 `${fmt_num(spent)}`" + (f"（`{fmt_num(amount_bought)}` 件）" if amount_bought else ""),
        f"剩餘額度 `${fmt_num(rem_quota)}`",
    ]
    if voucher_spent or money_spent:
        quota_lines.append(f"券 `${fmt_num(voucher_spent)}`｜現 `${fmt_num(money_spent)}`")
    embed.add_field(name="本季購買與額度", value="\n".join(quota_lines), inline=True)

    if vouchers is not None or money is not None:
        w_lines = []
        if vouchers is not None:
            w_lines.append(f"消費券 `${fmt_num(vouchers)}`")
        if money is not None:
            w_lines.append(f"現金 `${fmt_num(money)}`")
        embed.add_field(name="帳號餘額參考", value="\n".join(w_lines), inline=True)

    lines: list[str] = []
    if comp.get("isSeal"):
        lines.append("⚠️ **此公司目前處於查封狀態**，以下數值僅供參考。\n")

    for lv in range(1, 6):
        c_th = lv5_info["effectiveThreshold"] if lv == 5 else cur_thresholds[lv]
        n_th = next_thresholds[lv]
        diff = round_vip_score(cur_score - c_th)
        if diff >= 0:
            cur_str = f"✅ 超額 `+{diff:,.1f}` 分"
            need_min = 0
            need_max = 0
        else:
            need = abs(diff)
            need_min = math.ceil(need / VIP_MAX_SCORE_FACTOR)
            need_max = math.ceil(need)
            cur_str = f"❌ 缺額 `-{need:,.1f}` 分｜需補 {_fmt_cost_range(need_min, need_max)}"
            if need_min > rem_quota:
                cur_str += f" ⚠️超剩餘額度(缺口 `${fmt_num(need_min - rem_quota)}`)"
            elif need_max > rem_quota:
                cur_str += " ⚡需買1.2×高價品"

        end_score = max(cur_score, c_th)
        next_start = round_vip_score(end_score * VIP_PREVIOUS_SEASON_SCORE_WEIGHT)
        n_diff = round_vip_score(next_start - n_th)
        if n_diff >= 0:
            next_str = f"已達標(`+{n_diff:,.1f}`分)"
        else:
            n_need = abs(n_diff)
            n_min = math.ceil(n_need / VIP_MAX_SCORE_FACTOR)
            n_max = math.ceil(n_need)
            next_str = _fmt_cost_range(n_min, n_max)
            if n_min > next_quota:
                next_str += " ⚠️超下季上限"

        if lv == 5 and lv5_info["isCompetitive"]:
            lv5_desc = (
                f"前7競爭線 `{c_th:,.1f}` 分（基礎 `{cur_thresholds[5]:,.1f}`）"
                if not lv5_info["inTop7"]
                else f"守前7線 `{c_th:,.1f}` 分（目前第 `{lv5_info['userRank']}`/7 名）"
            )
            lv_tag = f"**Lv.5**"
            th_txt = lv5_desc
        elif lv == 5:
            rank_note = f"目前第 `{lv5_info['userRank']}`/7 名" if lv5_info["inTop7"] else "前7名尚有空位"
            lv_tag = f"**Lv.5**（{rank_note}）"
            th_txt = f"門檻 `{c_th:,.1f}` 分"
        else:
            lv_tag = f"**Lv.{lv}**"
            th_txt = f"門檻 `{c_th:,.1f}` 分"
        if player_name and lv == cur_level:
            lv_tag += " ◀ 目前"
        lines.append(
            f"{lv_tag}｜{th_txt}\n"
            f"　本季：{cur_str}\n"
            f"　下季預估（門檻 `{n_th:,.1f}`）：{next_str}"
        )

    embed.description = "\n".join(lines)
    embed.set_footer(
        text="補購金額區間＝1.2×(最高價產品)～1.0×(最低價產品)｜下季預測＝本季達標後 ×0.80 衰減並依本季營利增資預估"
    )
    return embed, ""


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


def _fmt_interval_label(minutes: int) -> str:
    mins = max(1, int(minutes))
    if mins % 60 == 0:
        return f"{mins // 60} 小時"
    if mins > 60:
        h, m = divmod(mins, 60)
        return f"{h} 小時 {m} 分"
    return f"{mins} 分鐘"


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
    market_subs = sorted(
        store.list_channel_market_event_alerts(channel_id),
        key=lambda m: (
            MARKET_EVENT_ORDER.index(m.event_type) if m.event_type in MARKET_EVENT_ORDER else 99,
            m.user_id,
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

    total_count = len(alerts) + len(targets) + len(order_subs) + len(trade_subs) + len(sched) + len(market_subs) + len(found_subs)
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

    sections: list[tuple[str, list[str]]] = [
        (f"📈 股價更新通知（{len(alerts)}）", alert_lines),
        (f"🎯 指定價位通知（{len(targets)}）", target_lines),
        (f"📋 新買賣單追蹤（{len(order_subs)}）", order_lines),
        (f"🤝 即時成交追蹤（{len(trade_subs)}）", trade_lines),
        (f"⏰ 定時推播通知（{len(sched)}）", sched_lines),
        (f"⚡ 系統市場事件（{len(market_subs)}）", market_lines),
        (f"🌱 新創計畫通知（{len(found_subs)}）", found_lines),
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

    return options[:25]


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
    ) -> None:
        super().__init__(timeout=180)
        self.channel_id = channel_id
        self.owner_id = owner_id
        self.target_user_id = target_user_id if target_user_id is not None else owner_id
        self.target_label = target_label
        self.category = category
        self.refresh_channel_embed = refresh_channel_embed
        self.mod_member_options = list(mod_member_options or [])

        if options:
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
                }
                placeholder = placeholder_map.get(category, "選取要取消的訂閱（可多選）…")
            select = discord.ui.Select(
                placeholder=truncate_label(placeholder, 150),
                min_values=1,
                max_values=len(options),
                options=options,
                row=0,
            )
            select.callback = self._on_select
            self.add_item(select)

        if self.mod_member_options:
            mod_select = discord.ui.Select(
                placeholder="🛡️ 管理人員：選取要管理訂閱的非管理成員…",
                min_values=1,
                max_values=1,
                options=self.mod_member_options,
                row=1 if options else 0,
            )
            mod_select.callback = self._on_mod_select_member
            self.add_item(mod_select)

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
            )
            if (remaining_options or refreshed_mod_opts)
            else None
        )

        if self.refresh_channel_embed:
            embed = await asyncio.to_thread(build_subscriptions_embed, bot.store, self.channel_id)
            await interaction.response.edit_message(
                content=f"已為 {interaction.user.mention} 取消 **{removed_count}** 筆訂閱。",
                embed=embed,
                view=new_view,
            )
        elif is_mod_action:
            msg = (
                f"🛡️ 管理人員已取消 <@{self.target_user_id}> 的 **{removed_count}** 筆訂閱。"
                + ("（該成員在本頻道已無其他訂閱）" if not remaining_options else "（可繼續勾選取消該成員其他項目）")
            )
            await interaction.response.edit_message(content=msg, view=new_view)
        else:
            msg = (
                f"已取消 **{removed_count}** 筆訂閱。"
                + ("（你在此分類已無其他訂閱）" if not remaining_options else "（可繼續勾選取消其他項目）")
            )
            await interaction.response.edit_message(content=msg, view=new_view)


class HoldingsActionView(discord.ui.View):
    def __init__(
        self,
        user_id: str,
        limit: int = 10,
        fuzzy_candidates: list[SavedUser] | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.user_id = user_id
        self.limit = limit
        self.fuzzy_candidates: list[SavedUser] = list(fuzzy_candidates or [])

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
                    row=1,
                )
                sel.callback = self._on_select_fuzzy_player
                self.add_item(sel)

    @discord.ui.button(label="統計本季預估總分紅", style=discord.ButtonStyle.primary, row=0)
    async def btn_dividends(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(thinking=True)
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
        await interaction.followup.send(embed=embed)

    @discord.ui.button(label="🏛️ 查詢歷史博物館", style=discord.ButtonStyle.secondary, row=0)
    async def btn_museum_player(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await interaction.response.defer(thinking=True)
        try:
            rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
            bot.museum_rounds = rounds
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
            )
            content = (
                f"跨賽季共找到 `{len(matches)}` 筆歷史紀錄（涵蓋 `{matched_rounds_cnt}` 個歷史賽季），已顯示最新／最接近結果："
                if len(matches) > 1
                else None
            )
            await interaction.followup.send(content=content, embed=embed, view=view)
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
        )
        await interaction.edit_original_response(embed=embed, view=new_view)


def _ejson_unix_sec(val: object) -> int | None:
    if isinstance(val, dict) and "$date" in val:
        return int(val["$date"]) // 1000
    if isinstance(val, (int, float)) and val > 0:
        return int(val) // 1000
    return None


def _ejson_unix_ms(val: object) -> int:
    if isinstance(val, dict) and "$date" in val:
        return int(val["$date"])
    if isinstance(val, (int, float)) and val > 0:
        return int(val)
    return 0


CATCHUP_MAX_AGE_SEC = 6 * 3600
CATCHUP_MAX_ITEMS_PER_COMPANY = 8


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
    display_name = format_user_display(
        user_id,
        player_name,
        roles=roles,
        fsc_member_ids=bot.fsc_member_ids,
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


def _normalize_user_id_input(raw: str) -> str:
    """若輸入為 acgn-stock.com 玩家網址則擷取 User ID，否則回傳去除空白的字串。"""
    text = raw.strip()
    if not text:
        return ""
    uid = extract_acgn_user_id(text)
    return uid if uid else text


def _extract_links_from_message(message: discord.Message) -> list[tuple[str, str]]:
    """從 Discord 訊息本文與 Embed 中擷取去重後的 acgn-stock.com 連結。"""
    chunks: list[str] = []
    if message.content:
        chunks.append(message.content)
    for emb in message.embeds:
        if emb.url:
            chunks.append(str(emb.url))
        if emb.description:
            chunks.append(str(emb.description))
        for fld in emb.fields:
            if fld.value:
                chunks.append(str(fld.value))
    return extract_acgn_links("\n".join(chunks))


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
                rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
                bot.museum_rounds = rounds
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
                rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
                bot.museum_rounds = rounds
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
                rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
                bot.museum_rounds = rounds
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


def build_bot_help_embed(bot_user: discord.ClientUser | None = None) -> discord.Embed:
    """建立 @Bot 提及（未附 ACGN／博物館連結）時回覆的精簡使用說明 Embed。"""
    bot_name = bot_user.display_name if bot_user else "ACGN Bot"
    embed = discord.Embed(
        title=f"📘 {bot_name} 使用說明",
        description=(
            "提供 **ACGN 股票交易市場**（`acgn-stock.com`）與**歷史博物館**（`museum.acgn-stock.com`）"
            "的即時查詢、VIP 產品規劃、連結預覽與即時推播。\n"
            "輸入 `/` 即可瀏覽指令清單與自動補全。"
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="📊 市場、帳號與 VIP 查詢（伺服器／個人安裝皆可用）",
        value=(
            "• `/stock`：公司五頁儀表板（總覽／買賣單／股東／簡介／競選）\n"
            "• `/bind` `/unbind` `/me`：綁定帳號與個人資產／持股總覽\n"
            "• `/dividends` `/vip_plan`：本季分紅估算、VIP 保級／逐階試算與本季購買明細\n"
            "• `/player` `/foundations` `/market_events`：玩家查詢、新創詳情與市場事件倒數"
        ),
        inline=False,
    )
    embed.add_field(
        name="🏛️ 商業季報與歷史博物館（支援跨賽季模糊搜尋）",
        value=(
            "• `/season_report`：最新商業季報五大排行榜\n"
            "• `/museum_top3`：各歷史賽季五榜前三名多卡片\n"
            "• `/museum_stock` `/museum_player`：跨賽季模糊搜尋歷史公司與玩家"
        ),
        inline=False,
    )
    embed.add_field(
        name="🔗 連結即時預覽",
        value=(
            "• 直接 `@Bot + 網址` 或對訊息右鍵「**解析 ACGN 連結**」\n"
            "• 支援主站（公司／玩家／新創）與博物館（歷史公司／歷史玩家／賽季季報）"
        ),
        inline=False,
    )
    embed.add_field(
        name="🔔 頻道即時推播訂閱（僅限伺服器）",
        value=(
            "• `/sub_schedule` `/sub_price` `/sub_target` `/sub_orders` `/sub_trades`\n"
            "• `/sub_foundation` `/sub_market_events`｜管理：`/subscriptions` `/unsubscribe`"
        ),
        inline=False,
    )
    embed.set_footer(text="提示：查詢指令多數可直接貼上 ACGN／博物館網址｜@Bot 內含網址將自動解析預覽")
    return embed


BLACKLIST_DENY_MESSAGE = "⛔ 你已被列入 Bot 黑名單，無法使用此機器人的任何功能。"


class ACGNCommandTree(app_commands.CommandTree):
    """全域指令樹：在所有斜線指令與右鍵選單執行前進行跨伺服器黑名單檢查。"""

    async def interaction_check(self, interaction: discord.Interaction, /) -> bool:
        client = self.client
        if isinstance(client, ACGNStockBot) and interaction.user is not None:
            if client.is_blacklisted(interaction.user.id) and not await client.is_bot_owner(interaction.user.id):
                if not interaction.response.is_done():
                    try:
                        await interaction.response.send_message(
                            BLACKLIST_DENY_MESSAGE,
                            ephemeral=True,
                        )
                    except discord.HTTPException:
                        pass
                return False
        return True


class ACGNStockBot(discord.Client):
    def __init__(self) -> None:
        super().__init__(intents=discord.Intents.default())
        self.tree = ACGNCommandTree(self)
        db_path = os.getenv("DB_PATH", "acgn_bot.db")
        museum_cache_dir = os.getenv(
            "MUSEUM_CACHE_DIR",
            os.path.join(os.path.dirname(os.path.abspath(db_path)), "museum_cache"),
        )
        self.api = ACGNStockClient(
            cache_ttl=45.0,
            timeout=12.0,
            museum_cache_dir=museum_cache_dir,
            on_rate_limited=self._on_rate_limited,
        )
        self.store = SubscriptionStore(db_path)
        self.blacklisted_user_ids: set[int] = self.store.list_blacklisted_user_ids()
        self.company_catalog: list[dict] = self._load_json_meta("cache_company_catalog")
        self._persisted_company_catalog: list[dict] | None = [dict(c) for c in self.company_catalog]
        self.api.register_company_thumbnails(self.company_catalog)
        self.museum_rounds: list[dict] = self._load_json_meta("cache_museum_rounds")
        for _r in self.museum_rounds:
            if isinstance(_r, dict) and _r.get("title"):
                _r["title"] = normalize_museum_round_title(str(_r["title"]), _r.get("num"))
        self.fsc_member_ids: set[str] = set()
        self.user_roles_map: dict[str, list[str]] = self.store.get_all_user_roles()
        self.started_at: float = time.time()
        self._owner_ids: set[int] | None = None
        self._owner_ids_fetched_at: float = 0.0
        self._owner_ids_next_retry_at: float = 0.0
        self._owner_refresh_lock: asyncio.Lock | None = None
        self._last_manual_rank_sync_ts: float = 0.0
        self._rank_sync_lock: asyncio.Lock = asyncio.Lock()
        self._round_scheduler_task: asyncio.Task | None = None
        self._round_next_wake_ts: float | None = None
        self._round_next_event_label: str = "啟動同步中"
        self._museum_prefetch_task: asyncio.Task | None = None
        self._museum_prefetch_state: str = "排程待啟動" if MUSEUM_PREFETCH_ENABLED else "已停用"
        self._foundation_end_tasks: dict[str, asyncio.Task] = {}
        # 跨來源新單指紋配對去重（容許下單瞬間部分成交導致 orders 剩餘股數小於 companyLog 原始股數）
        self._recent_order_fingerprints: list[dict[str, Any]] = []
        self._in_flight_events: set[str] = set()
        # 依公司 ID 串行化股價／指定價位回呼，防止多 worker 並行覆寫舊價格快照
        self._company_price_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        # 統一即時推播與背景補發的 (event_key, channel_id) 鎖定，避免兩邊同時發送同一通知
        self._delivery_lock_stripes: tuple[asyncio.Lock, ...] = tuple(asyncio.Lock() for _ in range(256))
        self._user_delivery_lock_stripes: tuple[asyncio.Lock, ...] = tuple(asyncio.Lock() for _ in range(64))
        self._health_file: str = os.getenv("HEALTH_FILE", "bot_health.json")
        self._discord_ready: bool = False
        self._market_window_tasks: dict[tuple[str, int], asyncio.Task] = {}
        self._last_notified_market_begin: dict[str, int] = {}
        self._mention_link_cooldowns: dict[int, float] = {}
        self._pending_binds: dict[int, dict[str, object]] = {}
        self._last_ddp_disconnect_notice_ts: float = 0.0
        self._last_ddp_partial_failure_notice_ts: float = 0.0
        self._ddp_sync_pending_since_mono: float = 0.0
        self._ddp_sync_stalled_alerted: bool = False
        self._last_ddp_sync_stalled_notice_ts: float = 0.0
        self._last_ddp_sync_stalled_log_ts: float = 0.0
        self._meta_json_lock = threading.Lock()
        self._last_delivery_prune_ts: float = 0.0
        self._last_rate_limit_notice_ts: dict[str, float] = {}
        self._shutdown_notified: bool = False
        self._sigterm_triggered: bool = False
        self._prev_alive_ts_raw: str | None = None
        self.realtime = DDPRealtimeWatcher(
            on_company_changed=self._on_realtime_company_changed,
            on_order_added=self._on_realtime_order_added,
            on_foundation_added=self._on_realtime_foundation_added,
            on_trade_added=self._on_realtime_trade_added,
            on_variable_changed=self._on_realtime_variable_changed,
            on_log_ready=self._on_realtime_log_ready,
            on_connection_state=self._on_realtime_connection_state,
            on_rate_limited=self._on_rate_limited,
        )

    OWNER_CACHE_TTL_SEC: float = 600.0
    OWNER_CACHE_MAX_STALE_SEC: float = 1800.0
    OWNER_CACHE_RETRY_BACKOFF_SEC: float = 60.0

    @staticmethod
    def _get_env_owner_ids() -> set[int]:
        """讀取環境變數 BOT_OWNER_ID／BOT_OWNER_IDS 指定的獨立可信任擁有者 ID（不受 Discord API 故障影響）。"""
        owners: set[int] = set()
        raw_env = os.getenv("BOT_OWNER_ID", "") or os.getenv("BOT_OWNER_IDS", "")
        for part in raw_env.split(","):
            part = part.strip()
            if part.isdigit():
                owners.add(int(part))
        return owners

    def _get_owner_refresh_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_owner_refresh_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._owner_refresh_lock = lock
        return lock

    USER_INSTALL_COUNT_CACHE_TTL_SEC: float = 300.0
    USER_INSTALL_COUNT_RETRY_BACKOFF_SEC: float = 60.0

    def _get_user_install_refresh_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_user_install_refresh_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._user_install_refresh_lock = lock
        return lock

    def _cache_user_install_count_from_app_info(self, app_info: object, now_mono: float | None = None) -> int | None:
        """從 Discord AppInfo 萃取並快取 approximate_user_install_count（欄位缺漏時亦快取 None 並套用 TTL）。"""
        raw_cnt = getattr(app_info, "approximate_user_install_count", None)
        ts = time.monotonic() if now_mono is None else now_mono
        self._user_install_count_has_cache = True
        self._user_install_count_fetched_at = ts
        self._user_install_count_next_retry_at = 0.0
        if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and raw_cnt >= 0:
            self._user_install_count_cache = raw_cnt
            return raw_cnt
        self._user_install_count_cache = None
        return None

    async def get_approximate_user_install_count(self, *, force_refresh: bool = False) -> int | None:
        """取得 Discord Bot 個人應用程式安裝（User Install）估計人數，含短期快取、空值快取、並行合併、失敗退避與逾時降級。"""
        ttl = float(getattr(self, "USER_INSTALL_COUNT_CACHE_TTL_SEC", 300.0))
        retry_backoff = max(0.0, float(getattr(self, "USER_INSTALL_COUNT_RETRY_BACKOFF_SEC", 60.0)))
        now_mono = time.monotonic()
        has_cache = bool(getattr(self, "_user_install_count_has_cache", False))
        cached = getattr(self, "_user_install_count_cache", None)
        fetched_at = float(getattr(self, "_user_install_count_fetched_at", 0.0))
        next_retry_at = float(getattr(self, "_user_install_count_next_retry_at", 0.0))
        cache_fresh = has_cache and not force_refresh and (now_mono - fetched_at) < ttl
        if cache_fresh or (not force_refresh and now_mono < next_retry_at):
            return cached

        async with self._get_user_install_refresh_lock():
            now_mono = time.monotonic()
            has_cache = bool(getattr(self, "_user_install_count_has_cache", False))
            cached = getattr(self, "_user_install_count_cache", None)
            fetched_at = float(getattr(self, "_user_install_count_fetched_at", 0.0))
            next_retry_at = float(getattr(self, "_user_install_count_next_retry_at", 0.0))
            cache_fresh = has_cache and not force_refresh and (now_mono - fetched_at) < ttl
            if cache_fresh or (not force_refresh and now_mono < next_retry_at):
                return cached
            try:
                app_info = await asyncio.wait_for(self.application_info(), timeout=2.0)
                return self._cache_user_install_count_from_app_info(app_info, time.monotonic())
            except Exception as exc:
                self._user_install_count_next_retry_at = time.monotonic() + min(retry_backoff, ttl)
                log.debug("取得 Discord 使用者安裝估計人數失敗，沿用快取或顯示未知: %s", exc)
                return cached

    async def is_bot_owner(self, user_id: int, *, force_refresh: bool = False) -> bool:
        """檢查使用者是否為 Bot 擁有者／Developer Team 管理員。
        環境變數指定的擁有者獨立常駐有效；Discord Team 名單依 TTL 刷新並設最長寬限期（超時未刷新則 fail-closed）。
        """
        uid = int(user_id)
        if uid in self._get_env_owner_ids():
            return True

        ttl = float(getattr(self, "OWNER_CACHE_TTL_SEC", 600.0))
        max_stale = max(ttl, float(getattr(self, "OWNER_CACHE_MAX_STALE_SEC", 1800.0)))
        retry_backoff = max(0.0, float(getattr(self, "OWNER_CACHE_RETRY_BACKOFF_SEC", 60.0)))
        now_mono = time.monotonic()
        fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
        next_retry_at = float(getattr(self, "_owner_ids_next_retry_at", 0.0))
        cache_fresh = self._owner_ids is not None and not force_refresh and (now_mono - fetched_at) < ttl

        if force_refresh or (not cache_fresh and now_mono >= next_retry_at):
            async with self._get_owner_refresh_lock():
                now_mono = time.monotonic()
                fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
                next_retry_at = float(getattr(self, "_owner_ids_next_retry_at", 0.0))
                cache_fresh = self._owner_ids is not None and not force_refresh and (now_mono - fetched_at) < ttl
                need_fetch = force_refresh or (not cache_fresh and now_mono >= next_retry_at)
                if need_fetch:
                    team_owners: set[int] = set()
                    app_info_ok = False
                    try:
                        app_info = await self.application_info()
                        self._cache_user_install_count_from_app_info(app_info, now_mono)
                        team = getattr(app_info, "team", None)
                        if team:
                            team_owner_id = getattr(team, "owner_id", None)
                            if team_owner_id:
                                team_owners.add(int(team_owner_id))
                            for member in getattr(team, "members", None) or []:
                                state = getattr(member, "membership_state", None)
                                state_name = getattr(state, "name", str(state or "")).lower()
                                if state is not None and state_name not in ("accepted", "2"):
                                    continue
                                role = getattr(member, "role", None)
                                role_val = str(
                                    getattr(role, "value", getattr(role, "name", role or ""))
                                ).lower()
                                if role_val in ("owner", "admin") or (
                                    team_owner_id and int(member.id) == int(team_owner_id)
                                ):
                                    team_owners.add(int(member.id))
                        elif getattr(app_info, "owner", None):
                            team_owners.add(int(app_info.owner.id))
                        app_info_ok = True
                    except Exception as exc:
                        log.warning("取得 Bot 擁有者資訊失敗（稍後呼叫將自動重試）: %s", exc)

                    if app_info_ok:
                        self._owner_ids = team_owners
                        self._owner_ids_fetched_at = now_mono
                        self._owner_ids_next_retry_at = 0.0
                    else:
                        # 無論首次失敗或過期刷新失敗一律設定退避時間，防止 Discord API 故障時反覆呼叫
                        self._owner_ids_next_retry_at = now_mono + min(retry_backoff, ttl)
                        if self._owner_ids is not None and (now_mono - fetched_at) >= max_stale:
                            # 超過最長寬限期仍無法向 Discord 驗證：fail-closed 失效過期 Team 管理員快取並保留退避
                            self._owner_ids = None

        if self._owner_ids is None:
            return False
        fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
        if fetched_at > 0.0 and (time.monotonic() - fetched_at) >= max_stale:
            return False
        return uid in self._owner_ids

    def is_blacklisted(self, user_id: int) -> bool:
        """O(1) 檢查使用者是否在全域黑名單內（環境變數擁有者與有效期限內之 Team 管理員豁免）。"""
        uid = int(user_id)
        if uid in self._get_env_owner_ids():
            return False
        if self._owner_ids is not None:
            ttl = float(getattr(self, "OWNER_CACHE_TTL_SEC", 600.0))
            max_stale = max(ttl, float(getattr(self, "OWNER_CACHE_MAX_STALE_SEC", 1800.0)))
            fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
            if (fetched_at <= 0.0 or (time.monotonic() - fetched_at) < max_stale) and uid in self._owner_ids:
                return False
        return uid in self.blacklisted_user_ids

    def _load_json_meta(self, key: str) -> list[dict]:
        raw = self.store.get_meta(key)
        if not raw:
            return []
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_json_meta(self, key: str, items: list[dict]) -> bool:
        try:
            self.store.set_meta(key, json.dumps(items, ensure_ascii=False))
            return True
        except Exception as exc:
            log.warning("寫入快取 %s 失敗: %s", key, exc)
            return False

    def is_round_scheduler_running(self) -> bool:
        return bool(self._round_scheduler_task and not self._round_scheduler_task.done())

    def get_current_intervals(self) -> dict[str, int]:
        def _read_int(key: str, default: int, lo: int, hi: int) -> int:
            raw = self.store.get_meta(key)
            if raw is None:
                return default
            try:
                return max(lo, min(hi, int(raw)))
            except ValueError:
                return default

        return {
            "schedule_check_sec": _read_int("interval_schedule_check_sec", SCHEDULE_CHECK_SECONDS, 15, 300),
            "catalog_refresh_min": _read_int("interval_catalog_refresh_min", CATALOG_REFRESH_MINUTES, 5, 120),
            "rank_sync_hours": _read_int("interval_rank_sync_hours", RANK_SYNC_HOURS, 1, 48),
        }

    def apply_intervals(
        self,
        schedule_check_sec: int | None = None,
        catalog_refresh_min: int | None = None,
        rank_sync_hours: int | None = None,
    ) -> dict[str, int]:
        if schedule_check_sec is not None:
            self.store.set_meta("interval_schedule_check_sec", str(schedule_check_sec))
        if catalog_refresh_min is not None:
            self.store.set_meta("interval_catalog_refresh_min", str(catalog_refresh_min))
        if rank_sync_hours is not None:
            self.store.set_meta("interval_rank_sync_hours", str(rank_sync_hours))

        cfg = self.get_current_intervals()
        self.scheduled_push_loop.change_interval(seconds=cfg["schedule_check_sec"])
        self.refresh_company_catalog_loop.change_interval(minutes=cfg["catalog_refresh_min"])
        self.refresh_rank_users_loop.change_interval(hours=cfg["rank_sync_hours"])
        return cfg

    async def sync_realtime_watchers(self) -> None:
        """從 SQLite 彙整所有訂閱項目並同步到單一常駐 DDP 長連線。"""
        company_ids: set[str] = set()
        for a in await self._run_db(self.store.list_all_price_alerts):
            company_ids.add(a.company_id)
        for t in await self._run_db(self.store.list_all_target_price_alerts):
            company_ids.add(t.company_id)
        for s in await self._run_db(self.store.list_due_scheduled_subs, now_ts=time.time() + 86400 * 365):
            company_ids.add(s.company_id)

        order_watches: dict[str, set[str]] = defaultdict(set)
        for o in await self._run_db(self.store.list_all_order_alerts):
            if o.watch_type in ("both", "buy"):
                order_watches[o.company_id].add("buy")
            if o.watch_type in ("both", "sell"):
                order_watches[o.company_id].add("sell")

        watch_foundations = True  # 常駐監聽新創計畫以自動排定 12 小時結算與新股快取補查（單一長連線，0 次/分）
        trade_company_ids = {t.company_id for t in await self._run_db(self.store.list_all_trade_alerts)}
        await self.realtime.sync_subscriptions(
            company_ids=company_ids,
            order_watches=order_watches,
            watch_foundations=watch_foundations,
            trade_company_ids=trade_company_ids,
        )

    async def setup_hook(self) -> None:
        # 先快照上一個進程留下的最後存活時間，避免 scheduled_push_loop 啟動後搶先覆寫 last_alive_ts
        self._prev_alive_ts_raw = await self._run_db(self.store.get_meta, "last_alive_ts")
        await self.tree.sync()
        cfg = await self._run_db(self.apply_intervals)
        await self.sync_realtime_watchers()
        self.realtime.start()
        self.refresh_company_catalog_loop.start()
        self.refresh_rank_users_loop.start()
        self._round_scheduler_task = asyncio.create_task(self._run_round_scheduler())
        self.scheduled_push_loop.start()
        self.ddp_sync_watchdog_loop.start()
        asyncio.create_task(self._preload_museum_rounds())
        asyncio.create_task(self._preload_fsc_members())
        asyncio.create_task(self._bootstrap_foundation_schedules())
        if MUSEUM_PREFETCH_ENABLED:
            self.start_museum_prefetch(initial_delay=20.0)
        try:
            loop = asyncio.get_running_loop()
            def _on_sigterm() -> None:
                if self._sigterm_triggered:
                    return
                self._sigterm_triggered = True
                log.info("收到 SIGTERM 訊號，開始執行優雅關機並發送系統關閉通知...")
                asyncio.create_task(self.close())
            loop.add_signal_handler(signal.SIGTERM, _on_sigterm)
        except (NotImplementedError, RuntimeError):
            pass
        asyncio.create_task(self._notify_startup_ready())
        log.info("Slash commands synced, realtime DDP watcher & background tasks started. intervals=%s", cfg)

    async def _preload_fsc_members(self, force: bool = False) -> set[str]:
        try:
            ids = await self.api.get_fsc_member_ids(use_cache=not force)
            self.fsc_member_ids = ids
            log.info("已載入金管會成員標示名單，共 %d 位。", len(self.fsc_member_ids))
        except Exception as exc:
            log.warning("預載金管會成員名單失敗: %s", exc)
        return self.fsc_member_ids

    async def _preload_museum_rounds(self) -> None:
        try:
            self.museum_rounds = await self.api.get_museum_rounds(use_cache=True)
            await self._run_db(self._save_json_meta, "cache_museum_rounds", self.museum_rounds)
            log.info("已載入歷史博物館賽季清單，共 %d 期。", len(self.museum_rounds))
        except Exception as exc:
            log.warning("預載歷史博物館賽季清單失敗: %s", exc)

    def is_museum_prefetch_running(self) -> bool:
        return bool(self._museum_prefetch_task and not self._museum_prefetch_task.done())

    def start_museum_prefetch(self, initial_delay: float = 20.0) -> bool:
        """啟動博物館本地磁碟快取背景預熱任務（若已在執行中則回傳 False）。"""
        if self.is_museum_prefetch_running():
            return False
        self._museum_prefetch_state = f"準備中（{int(initial_delay)} 秒後開始）"
        self._museum_prefetch_task = asyncio.create_task(
            self._run_museum_disk_prefetch(initial_delay=initial_delay)
        )
        return True

    async def _run_museum_disk_prefetch(self, initial_delay: float = 20.0) -> None:
        """
        背景低速預熱所有歷史賽季的本地壓縮快取（companies / users / wealth）：
        - 由最新賽季往舊賽季逐期檢查，已存於本地磁碟的檔案直接跳過（重啟自動續傳）
        - 單執行緒限流＋寫入磁碟後即時釋放 RAM，確保 1GB RAM VM 零卡頓
        """
        try:
            if initial_delay > 0:
                await asyncio.sleep(initial_delay)
            rounds = self.museum_rounds or await self.api.get_museum_rounds(use_cache=True)
            if not rounds:
                self._museum_prefetch_state = "查無賽季清單"
                return
            self.museum_rounds = rounds
            total = len(rounds)
            done_rounds = 0
            fetched_files = 0
            failed_files = 0

            for r in rounds:
                rkey = str(r.get("round") or "")
                if not rkey:
                    continue
                all_cached = (
                    self.api.has_museum_disk_cache(f"museum:companies:{rkey}")
                    and self.api.has_museum_disk_cache(f"museum:users:{rkey}")
                    and self.api.has_museum_disk_cache(f"museum:wealth:{rkey}")
                )
                if all_cached:
                    done_rounds += 1
                    continue

                self._museum_prefetch_state = f"進行中（已完成 {done_rounds}/{total} 期｜目前 {rkey}）"
                res = await self.api.prefetch_museum_round(
                    rkey, delay_sec=MUSEUM_PREFETCH_DELAY_SEC
                )
                for st in res.values():
                    if st == "fetched":
                        fetched_files += 1
                    elif st == "failed":
                        failed_files += 1
                done_rounds += 1

            suffix = f"｜略過失敗 {failed_files} 檔" if failed_files else ""
            self._museum_prefetch_state = f"已完成（{done_rounds}/{total} 期已本地快取{suffix}）"
            log.info(
                "博物館本地快取背景預熱結束：共 %d/%d 期（本次新下載 %d 檔，失敗 %d 檔）。",
                done_rounds,
                total,
                fetched_files,
                failed_files,
            )
        except asyncio.CancelledError:
            self._museum_prefetch_state = "已停止"
            raise
        except Exception as exc:
            self._museum_prefetch_state = f"異常中止：{exc}"
            log.warning("博物館本地快取背景預熱發生例外: %s", exc)

    async def on_message(self, message: discord.Message) -> None:
        """收到 @Bot 提及或私訊時，內含 ACGN／博物館連結則回覆預覽卡片，否則回覆 Bot 使用說明（免 Message Content Intent）。"""
        if message.author.bot or self.user is None or message.author.id == self.user.id:
            return
        is_dm = isinstance(message.channel, discord.DMChannel)
        is_mentioned = self.user in message.mentions
        if not (is_mentioned or is_dm):
            return
        if self.is_blacklisted(message.author.id) and not await self.is_bot_owner(message.author.id):
            return

        now = time.time()
        last_ts = self._mention_link_cooldowns.get(message.author.id, 0.0)
        if now - last_ts < 5.0:
            return
        self._mention_link_cooldowns[message.author.id] = now
        if len(self._mention_link_cooldowns) > 500:
            cutoff = now - 30.0
            self._mention_link_cooldowns = {
                uid: ts for uid, ts in self._mention_link_cooldowns.items() if ts >= cutoff
            }

        links = extract_acgn_links(message.content or "")
        if not links:
            try:
                await message.reply(embed=build_bot_help_embed(self.user), mention_author=False)
            except (discord.Forbidden, discord.HTTPException) as exc:
                log.debug("回覆 @Bot 使用說明失敗: %s", exc)
            return

        try:
            async with message.channel.typing():
                embeds, view, notes = await build_acgn_link_previews(
                    links,
                    requester_id=message.author.id,
                    max_items=3,
                )
        except discord.Forbidden:
            embeds, view, notes = await build_acgn_link_previews(
                links,
                requester_id=message.author.id,
                max_items=3,
            )
        except Exception as exc:
            log.warning("處理 @Bot 連結預覽失敗: %s", exc)
            return

        note_text = "\n".join(f"ℹ️ {n}" for n in notes) if notes else None
        try:
            if embeds:
                kwargs: dict = {"embeds": embeds, "mention_author": False}
                if note_text:
                    kwargs["content"] = note_text
                if view is not None:
                    kwargs["view"] = view
                await message.reply(**kwargs)
            elif note_text:
                await message.reply(content=note_text, mention_author=False)
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.debug("回覆 @Bot 連結預覽失敗: %s", exc)

    # ---------- 系統斷線／重啟通知（可於 /status 一鍵開關） ----------
    def get_system_notify_config(self) -> dict | None:
        raw = self.store.get_meta("system_status_notify")
        if raw:
            try:
                cfg = json.loads(raw)
                if isinstance(cfg, dict):
                    if cfg.get("disabled"):
                        return None
                    if int(cfg.get("channel_id") or 0) > 0:
                        return {
                            "channel_id": int(cfg["channel_id"]),
                            "user_id": int(cfg.get("user_id") or 0),
                        }
            except Exception:
                pass
        env_ch = (os.getenv("SYSTEM_NOTIFY_CHANNEL_ID") or "").strip()
        if env_ch.isdigit():
            return {"channel_id": int(env_ch), "user_id": 0}
        return None

    def set_system_notify_config(self, channel_id: int | None, user_id: int | None = None) -> None:
        if not channel_id:
            # 明確寫入 disabled 標記，避免關閉後又退回 .env 的 SYSTEM_NOTIFY_CHANNEL_ID
            self.store.set_meta(
                "system_status_notify",
                json.dumps({"disabled": True}, separators=(",", ":")),
            )
        else:
            self.store.set_meta(
                "system_status_notify",
                json.dumps(
                    {"channel_id": int(channel_id), "user_id": int(user_id or 0)},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            )

    async def _send_system_status_notice(self, embed: discord.Embed, timeout: float = 8.0) -> bool:
        """發送系統監控狀態通知，成功送出時回傳 True，未設定、頻道無效或發送失敗時回傳 False。"""
        cfg = await self._run_db(self.get_system_notify_config)
        if not cfg:
            return False
        ch_id = cfg["channel_id"]
        uid = cfg.get("user_id") or 0
        mentions = format_mentions([uid]) if uid else None
        try:
            channel = self.get_channel(ch_id) or await asyncio.wait_for(
                self.fetch_channel(ch_id), timeout=timeout
            )
            if not isinstance(channel, discord.abc.Messageable):
                log.warning("發送系統狀態通知至頻道 %s 失敗: 頻道不可發送訊息", ch_id)
                return False
            await asyncio.wait_for(
                channel.send(
                    content=_build_push_content(embed, mentions),
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(users=True),
                ),
                timeout=timeout,
            )
            return True
        except Exception as exc:
            log.warning("發送系統狀態通知至頻道 %s 失敗: %s", ch_id, exc)
            return False

    async def _notify_startup_ready(self) -> None:
        await self.wait_until_ready()
        await asyncio.sleep(2.0)
        now = time.time()
        last_alive_raw = self._prev_alive_ts_raw
        await self._run_db(self.store.set_meta, "last_alive_ts", str(int(now)))
        if not (await self._run_db(self.get_system_notify_config)):
            return

        downtime_txt = "首次啟動（尚無上次運行紀錄）"
        if last_alive_raw:
            try:
                prev_ts = float(last_alive_raw)
                gap = max(0.0, now - prev_ts)
                downtime_txt = f"約 `{_fmt_uptime(gap)}`（上次心跳 <t:{int(prev_ts)}:T>）"
            except Exception:
                pass

        embed = discord.Embed(
            title="🚀 [系統通知] Bot 已啟動／重啟完成",
            color=discord.Color.green(),
            description="服務已恢復上線，常駐 DDP 即時推播與斷線期間通知補回檢查已自動啟動。",
        )
        embed.add_field(name="推估離線時間", value=downtime_txt, inline=True)
        embed.add_field(name="常駐訂閱數", value=f"`{len(self.realtime._desired_subs)}` 項", inline=True)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        await self._send_system_status_notice(embed)

    def _write_health_status(self, *, discord_ready: bool | None = None) -> None:
        """原子寫入應用層健康狀態檔（供部署腳本確認 Discord Ready 與 DDP Connected）。"""
        if discord_ready is not None:
            self._discord_ready = bool(discord_ready)
        health_path = getattr(self, "_health_file", "") or "bot_health.json"
        realtime = getattr(self, "realtime", None)
        payload = {
            "pid": os.getpid(),
            "started_at": round(float(getattr(self, "_started_at", time.time())), 3),
            "updated_at": round(time.time(), 3),
            "discord_ready": bool(getattr(self, "_discord_ready", False)),
            "ddp_connected": bool(getattr(realtime, "is_connected", False)) if realtime else False,
            "active_subs": int(getattr(realtime, "active_sub_count", 0)) if realtime else 0,
            "ready_subs": int(getattr(realtime, "ready_sub_count", 0)) if realtime else 0,
            "desired_subs": int(getattr(realtime, "desired_sub_count", 0)) if realtime else 0,
            "failed_subs": int(getattr(realtime, "failed_sub_count", 0)) if realtime else 0,
            "ddp_subs_synced": bool(getattr(realtime, "is_subscriptions_synced", False)) if realtime else False,
            "ddp_resub_state": str(getattr(realtime, "resub_state", "idle")) if realtime else "idle",
        }
        tmp_path = f"{health_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_path, health_path)
        except Exception as exc:
            log.debug("寫入健康狀態檔 %s 失敗: %s", health_path, exc)

    async def on_ready(self) -> None:
        self._write_health_status(discord_ready=True)
        log.info("Discord Gateway 已就緒：%s (PID=%d)", self.user, os.getpid())

    async def on_disconnect(self) -> None:
        self._write_health_status(discord_ready=False)

    async def on_resumed(self) -> None:
        self._write_health_status(discord_ready=True)

    async def _on_realtime_connection_state(
        self,
        state: str,
        reason: str | None,
        metric_sec: float,
    ) -> None:
        self._write_health_status()
        if state == "synced":
            self._last_ddp_partial_failure_notice_ts = 0.0
            if getattr(self, "_ddp_sync_stalled_alerted", False):
                await self._check_ddp_sync_watchdog()
            else:
                self._ddp_sync_pending_since_mono = 0.0
            return
        if state in ("connected", "sync_progress"):
            return
        if not (await self._run_db(self.get_system_notify_config)):
            return
        if state == "disconnected":
            now = time.time()
            # 60 秒內不重複洗版，避免網路抖動連續推播
            if (now - self._last_ddp_disconnect_notice_ts) < 60.0:
                return
            self._last_ddp_disconnect_notice_ts = now
            short_reason = truncate_label(str(reason or "連線異常"), 200)
            embed = discord.Embed(
                title="⚠️ [系統警報] DDP 即時長連線中斷",
                color=discord.Color.orange(),
                description="與 ACGN Stock 伺服器的 WebSocket 即時連線已中斷，系統將自動重連並在恢復後補回遺漏通知。",
            )
            embed.add_field(name="斷線原因", value=f"`{short_reason}`", inline=False)
            embed.add_field(name="預計重連", value=f"約 `{int(round(metric_sec))}` 秒後重試", inline=True)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            await self._send_system_status_notice(embed)
        elif state == "reconnected":
            self._last_ddp_disconnect_notice_ts = 0.0
            embed = discord.Embed(
                title="✅ [系統恢復] DDP 即時長連線已恢復",
                color=discord.Color.green(),
                description="已重新連線至 ACGN Stock，正在背景恢復即時訂閱並觸發斷線期間通知補回檢查。",
            )
            embed.add_field(name="斷線持續時間", value=f"`{_fmt_uptime(metric_sec)}`", inline=True)
            embed.add_field(name="目標訂閱數", value=f"`{len(self.realtime._desired_subs)}` 項", inline=True)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            await self._send_system_status_notice(embed)
        elif state == "partial_failure":
            now = time.time()
            last_pf = float(getattr(self, "_last_ddp_partial_failure_notice_ts", 0.0))
            if (now - last_pf) < 300.0:
                return
            self._last_ddp_partial_failure_notice_ts = now
            failed_map = dict(getattr(self.realtime, "failed_subs", {}) or {})
            ready_cnt = int(getattr(self.realtime, "ready_sub_count", 0))
            desired_cnt = int(getattr(self.realtime, "desired_sub_count", 0))
            detail_lines = [
                f"• `{truncate_label(k, 48)}`：{truncate_label(v, 100)}"
                for k, v in list(failed_map.items())[:5]
            ]
            if len(failed_map) > 5:
                detail_lines.append(f"• …其餘 `{len(failed_map) - 5}` 項失敗")
            embed = discord.Embed(
                title="🚨 [系統警報] DDP 部分即時訂閱失敗",
                color=discord.Color.red(),
                description="部分 DDP 即時訂閱遭伺服器拒絕或多次重試仍失敗，該些公司／類型的即時推播可能受影響。",
            )
            embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
            embed.add_field(name="失敗數量", value=f"`{len(failed_map)}` 項", inline=True)
            if detail_lines:
                embed.add_field(name="失敗明細", value="\n".join(detail_lines), inline=False)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            await self._send_system_status_notice(embed)

    @staticmethod
    def _calc_ddp_sync_timeout_sec(desired_subs: int) -> float:
        """依 DDP 每分鐘 18 條訂閱限流推算批次完整同步的合理超時門檻（至少 300 秒）。"""
        desired = max(1, int(desired_subs))
        return max(300.0, math.ceil(desired / 18) * 60.0 + 180.0)

    async def _check_ddp_sync_watchdog(
        self,
        *,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> str:
        """監察 DDP 已連線後的 syncing／degraded 批次同步進度，逾時未達 synced 時主動告警並於完成後回報恢復。"""
        realtime = getattr(self, "realtime", None)
        mono = time.monotonic() if now_mono is None else float(now_mono)
        wall = time.time() if now_wall is None else float(now_wall)
        if not realtime or not bool(getattr(realtime, "is_connected", False)):
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "inactive"

        desired_cnt = int(getattr(realtime, "desired_sub_count", 0))
        ready_cnt = int(getattr(realtime, "ready_sub_count", 0))
        failed_cnt = int(getattr(realtime, "failed_sub_count", 0))
        resub_state = str(getattr(realtime, "resub_state", "idle"))
        is_synced = bool(getattr(realtime, "is_subscriptions_synced", False))

        if desired_cnt <= 0:
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "inactive"

        if is_synced:
            if getattr(self, "_ddp_sync_stalled_alerted", False):
                started_mono = float(getattr(self, "_ddp_sync_pending_since_mono", 0.0))
                elapsed = max(0.0, mono - started_mono) if started_mono > 0.0 else 0.0
                if await self._run_db(self.get_system_notify_config):
                    embed = discord.Embed(
                        title="✅ [系統恢復] DDP 批次即時訂閱已完成同步",
                        color=discord.Color.green(),
                        description="所有背景批次即時訂閱均已就緒，推播監控恢復完整覆蓋。",
                    )
                    embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
                    embed.add_field(name="同步耗時", value=f"`{_fmt_uptime(elapsed)}`", inline=True)
                    _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
                    sent = await self._send_system_status_notice(embed)
                    if not sent:
                        return "recovery_notify_failed"
                log.info("DDP 批次訂閱已完成完整同步（%d/%d，耗時 %.0fs）", ready_cnt, desired_cnt, elapsed)
                self._ddp_sync_pending_since_mono = 0.0
                self._ddp_sync_stalled_alerted = False
                self._last_ddp_sync_stalled_notice_ts = 0.0
                self._last_ddp_sync_stalled_log_ts = 0.0
                return "recovered"
            self._ddp_sync_pending_since_mono = 0.0
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "synced"

        # 僅監察仍在進行中或暫時降級的同步狀態；partial_failure 已有專屬失敗警報，idle 則非同步中
        if resub_state not in ("syncing", "degraded"):
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return f"ignored:{resub_state}"

        started_mono = float(getattr(self, "_ddp_sync_pending_since_mono", 0.0))
        if started_mono <= 0.0:
            self._ddp_sync_pending_since_mono = mono
            return "pending"

        elapsed = max(0.0, mono - started_mono)
        timeout_sec = self._calc_ddp_sync_timeout_sec(desired_cnt)
        if elapsed < timeout_sec:
            return "pending"

        # Discord 通知節流與無通知時的日誌節流各自獨立，避免關閉通知期間的日誌阻擋重新開啟後的首次告警
        if await self._run_db(self.get_system_notify_config):
            last_notice = float(getattr(self, "_last_ddp_sync_stalled_notice_ts", 0.0))
            if last_notice > 0.0 and (wall - last_notice) < 600.0:
                return "stalled_throttled"
            embed = discord.Embed(
                title="⚠️ [系統警報] DDP 批次即時訂閱同步超時",
                color=discord.Color.orange(),
                description=(
                    "DDP 連線正常，但背景批次訂閱在預期時間內尚未全部就緒，"
                    "部分公司的即時推播可能暫時延遲。系統仍會持續重試並於完成後通知。"
                ),
            )
            embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
            embed.add_field(name="失敗數量", value=f"`{failed_cnt}` 項", inline=True)
            embed.add_field(name="同步狀態", value=f"`{resub_state}`", inline=True)
            embed.add_field(name="已等待時間", value=f"`{_fmt_uptime(elapsed)}`", inline=True)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            sent = await self._send_system_status_notice(embed)
            if not sent:
                log.warning(
                    "DDP 批次訂閱同步超時通知發送失敗，將於下輪排程重試（就緒 %d/%d，狀態=%s）",
                    ready_cnt,
                    desired_cnt,
                    resub_state,
                )
                return "stalled_notify_failed"
            self._ddp_sync_stalled_alerted = True
            self._last_ddp_sync_stalled_notice_ts = wall
            log.warning(
                "DDP 批次訂閱同步超時：已持續 %.0fs（門檻 %.0fs），就緒 %d/%d（失敗 %d，狀態=%s）",
                elapsed,
                timeout_sec,
                ready_cnt,
                desired_cnt,
                failed_cnt,
                resub_state,
            )
            return "stalled_alerted"

        # 系統通知未啟用：僅寫入獨立節流後的 warning 日誌，不影響日後開啟通知時的首次告警
        last_log = float(getattr(self, "_last_ddp_sync_stalled_log_ts", 0.0))
        if last_log > 0.0 and (wall - last_log) < 600.0:
            return "stalled_throttled"
        self._last_ddp_sync_stalled_log_ts = wall
        log.warning(
            "DDP 批次訂閱同步超時（系統通知未啟用）：已持續 %.0fs（門檻 %.0fs），就緒 %d/%d（失敗 %d，狀態=%s）",
            elapsed,
            timeout_sec,
            ready_cnt,
            desired_cnt,
            failed_cnt,
            resub_state,
        )
        return "stalled_logged"

    async def _on_rate_limited(
        self,
        source: str,
        target: str,
        reason: str,
        retry_sec: float,
    ) -> None:
        if not (await self._run_db(self.get_system_notify_config)):
            return
        now = time.time()
        rl_key = f"{source}:{target}"
        # 同一來源＋目標 120 秒內僅發一次，避免多條訂閱同時被限流造成洗版
        self._last_rate_limit_notice_ts = {
            k: v for k, v in self._last_rate_limit_notice_ts.items() if (now - v) < 300.0
        }
        if (now - self._last_rate_limit_notice_ts.get(rl_key, 0.0)) < 120.0:
            return
        self._last_rate_limit_notice_ts[rl_key] = now

        src_label = "DDP 常駐長連線訂閱" if source == "ddp_realtime" else "DDP 即時查詢"
        action_txt = (
            f"已自動排定約 `{int(round(retry_sec))}` 秒後重試補訂"
            if retry_sec > 0
            else "本次查詢暫時受限，建議稍候數秒再試"
        )
        embed = discord.Embed(
            title="🚦 [系統警報] 觸發伺服器限流（Rate Limit）",
            color=discord.Color.gold(),
            description="ACGN Stock 伺服器暫時拒絕訂閱請求（每分鐘上限保護），系統已自動節流處理。",
        )
        embed.add_field(name="觸發來源", value=src_label, inline=True)
        embed.add_field(name="目標項目", value=f"`{truncate_label(target, 80)}`", inline=True)
        embed.add_field(name="伺服器回應", value=f"`{truncate_label(reason, 180)}`", inline=False)
        embed.add_field(name="自動處置", value=action_txt, inline=False)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        await self._send_system_status_notice(embed)

    async def close(self) -> None:
        try:
            await self._run_db(self.store.set_meta, "last_alive_ts", str(int(time.time())))
            if not self._shutdown_notified and not self.is_closed() and (await self._run_db(self.get_system_notify_config)):
                self._shutdown_notified = True
                embed = discord.Embed(
                    title="🛑 [系統通知] Bot 正在關閉／重啟",
                    color=discord.Color.red(),
                    description="服務收到停止或重啟訊號（例如自動部署更新），恢復上線後將自動通知並補回期間遺漏訊息。",
                )
                _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
                await self._send_system_status_notice(embed, timeout=3.0)
        except Exception:
            pass
        await self.realtime.stop()
        self.refresh_company_catalog_loop.cancel()
        self.refresh_rank_users_loop.cancel()
        if self._round_scheduler_task and not self._round_scheduler_task.done():
            self._round_scheduler_task.cancel()
        if self._museum_prefetch_task and not self._museum_prefetch_task.done():
            self._museum_prefetch_task.cancel()
        for t in list(self._foundation_end_tasks.values()):
            if not t.done():
                t.cancel()
        self._foundation_end_tasks.clear()
        for t in list(self._market_window_tasks.values()):
            if not t.done():
                t.cancel()
        self._market_window_tasks.clear()
        self.scheduled_push_loop.cancel()
        self.ddp_sync_watchdog_loop.cancel()
        await self.api.close()
        await super().close()

    # ---------- 背景任務 0A：定期更新公司選單快取（提前結束分頁＋寫入 SQLite 秒開） ----------
    async def _refresh_company_catalog_once(self) -> int:
        """重新抓取上市公司清單並更新記憶體與 SQLite 選單快取。"""
        merged: dict[str, dict] = {}
        for offset in (0, 12, 24, 36, 48):
            batch = await self.api.search_companies(
                keyword="",
                match_type="fuzzy",
                sort_by="totalValue",
                offset=offset,
                use_cache=False,
            )
            for c in batch:
                cid = c.get("_id")
                if cid:
                    merged[cid] = {
                        "_id": cid,
                        "companyName": c.get("companyName") or cid,
                        "lastPrice": c.get("lastPrice"),
                        "listPrice": c.get("listPrice"),
                        "totalValue": c.get("totalValue") or 0,
                        "tags": (c.get("tags") or [])[:10],
                        "pictureSmall": c.get("pictureSmall") or "",
                    }
            # 不足一頁（12 家）表示已抓完所有上市公司，直接結束省去多餘 DDP 呼叫
            if len(batch) < 12:
                break
            await asyncio.sleep(1.5)

        if merged:
            new_catalog = sorted(
                merged.values(),
                key=lambda c: c.get("totalValue") or 0,
                reverse=True,
            )
            persisted = getattr(self, "_persisted_company_catalog", None)
            if new_catalog != self.company_catalog or new_catalog != persisted:
                self.company_catalog = new_catalog
                saved_ok = await self._run_db(self._save_json_meta, "cache_company_catalog", self.company_catalog)
                if saved_ok:
                    self._persisted_company_catalog = [dict(c) for c in new_catalog]
                    log.info("公司選單快取已更新並持久化，共 %d 家公司。", len(self.company_catalog))
                else:
                    log.warning("公司選單快取已更新記憶體（共 %d 家），但持久化寫入失敗，將於下輪重試。", len(self.company_catalog))
            else:
                log.debug("公司選單快取無變動（維持 %d 家公司），略過重複寫入。", len(self.company_catalog))
        return len(self.company_catalog)

    def _upsert_company_in_catalog(self, company: dict) -> None:
        """將單一新上市公司立即寫入記憶體與 SQLite 選單快取，讓 /stock 下拉選單秒現。"""
        cid = str(company.get("_id") or "").strip()
        if not cid:
            return
        entry = {
            "_id": cid,
            "companyName": company.get("companyName") or cid,
            "lastPrice": company.get("lastPrice"),
            "listPrice": company.get("listPrice"),
            "totalValue": company.get("totalValue") or 0,
            "tags": (company.get("tags") or [])[:10],
        }
        updated = [c for c in self.company_catalog if str(c.get("_id") or "") != cid]
        updated.append(entry)
        self.company_catalog = sorted(
            updated,
            key=lambda c: c.get("totalValue") or 0,
            reverse=True,
        )
        if self._save_json_meta("cache_company_catalog", self.company_catalog):
            self._persisted_company_catalog = [dict(c) for c in self.company_catalog]

    @tasks.loop(minutes=15)
    async def refresh_company_catalog_loop(self) -> None:
        try:
            await self._refresh_company_catalog_once()
        except Exception as exc:
            log.warning("更新公司選單快取失敗: %s", exc)

    @refresh_company_catalog_loop.before_loop
    async def before_refresh_catalog(self) -> None:
        await self.wait_until_ready()

    async def _sync_roles_for_users(self, users: list[dict], max_count: int = 30) -> None:
        """背景限速同步排行榜前段玩家的 profile.roles（企劃部、工程部、管理員、金管會等徽章）。"""
        updated = 0
        for u in users[:max_count]:
            uid = str(u.get("userId") or "").strip()
            name = str(u.get("name") or "").strip()
            if not uid or is_special_account_id(uid):
                continue
            try:
                acc = await self.api.get_account_info(uid, use_cache=True)
                profile = (acc or {}).get("profile") or {}
                roles = [str(r) for r in (profile.get("roles") or []) if r]
                real_name = profile.get("name") or name or uid[:8]
                await self._run_db(self.store.upsert_user, user_id=uid, name=real_name, roles=roles)
                if roles:
                    self.user_roles_map[uid] = roles
                    updated += 1
                else:
                    self.user_roles_map.pop(uid, None)
            except Exception as exc:
                log.debug("背景同步玩家職位失敗 (%s): %s", uid, exc)
            # 嚴格控管在每分鐘 <= 18 次，避免觸發 accountInfo 每分鐘 20 次上限
            await asyncio.sleep(3.3)
        log.info("背景職位徽章同步完成：共掃描 %d 位，發現 %d 位具特殊職位。", min(len(users), max_count), updated)

    # ---------- 背景任務 0B：啟動與定期從財富排行榜匯入玩家至選單並自動載入職位徽章 ----------
    @tasks.loop(hours=6)
    async def refresh_rank_users_loop(self) -> None:
        try:
            season_id, rank_users = await self.api.get_latest_wealth_rank_users(
                limit=100,
                use_cache=False,
            )
            if rank_users:
                count = await self._run_db(self.store.bulk_upsert_rank_users, rank_users)
                log.info("已從財富排行榜（季度 %s）匯入 %d 位玩家至選單名冊。", season_id, count)
                synced_users = rank_users
            else:
                fallback_users = await self.api.get_early_season_fallback_users(
                    limit=100,
                    use_cache=False,
                )
                count = await self._run_db(self.store.bulk_upsert_discovered_users, fallback_users)
                log.info(
                    "本輪尚無財富排行榜，已自動改從新創／公司／金管會匯入 %d 位活躍玩家至選單名冊。",
                    count,
                )
                synced_users = fallback_users
            await self._preload_fsc_members(force=True)
            if synced_users:
                await self._sync_roles_for_users(synced_users, max_count=30)
        except Exception as exc:
            log.warning("從排行榜匯入玩家失敗: %s", exc)

    @refresh_rank_users_loop.before_loop
    async def before_refresh_rank_users(self) -> None:
        await self.wait_until_ready()
        # 啟動後稍候 20 秒再開始排行榜與職位徽章批次掃描，優先讓常駐 DDP 訂閱完成就緒
        await asyncio.sleep(20.0)

    # ---------- 背景任務 0C：依官方賽季起訖時間自動排程換季清理與 30 天後博物館更新 ----------
    async def _check_and_run_museum_refresh(self) -> None:
        raw_due = await self._run_db(self.store.get_meta, "museum_refresh_due_ts")
        if not raw_due:
            return
        try:
            due_ts = float(raw_due)
        except ValueError:
            await self._run_db(self.store.set_meta, "museum_refresh_due_ts", "")
            return

        if time.time() < due_ts:
            return

        # 到期：強制重新抓取博物館賽季清單與最新一期前 3 名（全部成功完成後才清除排程旗標）
        rounds = await self.api.get_museum_rounds(use_cache=False)
        self.museum_rounds = rounds
        await self._run_db(self._save_json_meta, "cache_museum_rounds", rounds)

        if not rounds:
            log.warning("博物館排程自動更新暫無有效賽季清單，保留排程待下次重試。")
            return

        latest = rounds[0]
        companies, user_map = await asyncio.gather(
            self.api.get_museum_round_companies(latest["round"], use_cache=False),
            self.api.get_museum_round_users(latest["round"], use_cache=False),
        )
        log.info("已自動更新歷史博物館清單（共 %d 期），最新一期：%s", len(rounds), latest["round"])
        if MUSEUM_PREFETCH_ENABLED:
            self.start_museum_prefetch(initial_delay=5.0)

        embeds = build_museum_top3_embeds(
            latest,
            companies,
            sort_key="totalValue",
            title_prefix="[每月自動更新] ",
            user_map=user_map,
        )
        view = MuseumTop3View(latest, companies, active_tab="totalValue", user_map=user_map)

        sys_cfg = await self._run_db(self.get_system_notify_config)
        if not sys_cfg:
            log.info("未開啟系統監控通知頻道，略過發送歷史博物館自動更新公告")
            await self._run_db(self.store.set_meta, "museum_refresh_due_ts", "")
            return
        ch_id = sys_cfg["channel_id"]
        uid = sys_cfg.get("user_id") or 0
        mention_suffix = f" {format_mentions([uid])}" if uid else ""
        channel = self.get_channel(ch_id) or await self.fetch_channel(ch_id)
        if isinstance(channel, discord.abc.Messageable):
            await channel.send(
                content=f"📢 [博物館自動更新] 新賽季已滿一個月，已更新歷史博物館賽季清單與最新一期歷史前 3 名{mention_suffix}",
                embeds=embeds,
                view=view,
                allowed_mentions=discord.AllowedMentions(users=True),
            )
        await self._run_db(self.store.set_meta, "museum_refresh_due_ts", "")

    def _compute_next_round_wake(self, end_sec: int | None, now_ts: float | None = None) -> tuple[float, str]:
        """依據伺服器記錄的賽季結束時間與博物館 30 天更新時間，計算下一次精準喚醒時間點。"""
        now = time.time() if now_ts is None else now_ts
        candidates: list[tuple[float, str]] = []

        raw_due = self.store.get_meta("museum_refresh_due_ts")
        if raw_due:
            try:
                due_ts = float(raw_due)
                if due_ts > now:
                    candidates.append((due_ts + 10.0, "歷史博物館 30 天自動更新"))
                else:
                    candidates.append((now + 15.0, "歷史博物館自動更新重試"))
            except ValueError:
                pass

        if end_sec:
            rollover_ts = float(end_sec) + 15.0
            if rollover_ts > now:
                candidates.append((rollover_ts, "新賽季切換偵測"))
            else:
                # 已過官方結束時間但新賽季尚未建立，改為每 2 分鐘重試直到換季完成
                candidates.append((now + 120.0, "等待官方新賽季建立"))
        else:
            candidates.append((now + 6 * 3600.0, "補查官方賽季時間"))

        return min(candidates, key=lambda item: item[0])

    async def _sync_round_state_once(self) -> tuple[int | None, int | None]:
        """向官方伺服器查詢一次當前賽季，同步起訖時間、執行博物館更新與換季自動清理。"""
        # 1) 檢查是否已到「新賽季開始一個月後」的博物館自動更新時間
        try:
            await self._check_and_run_museum_refresh()
        except Exception as m_exc:
            log.warning("博物館自動更新排程執行失敗: %s", m_exc)

        # 2) 向官方查詢當前賽季紀錄（含 beginDate / endDate）
        round_doc = await self.api.get_current_round(use_cache=False)
        if not round_doc or not round_doc.get("_id"):
            return None, None

        new_round_id = str(round_doc["_id"])
        saved_round_id = await self._run_db(self.store.get_meta, "current_round_id")
        begin_sec = _ejson_unix_sec(round_doc.get("beginDate"))
        end_sec = _ejson_unix_sec(round_doc.get("endDate"))

        if begin_sec:
            await self._run_db(self.store.set_meta, "round_begin_ts", str(begin_sec))
        if end_sec:
            await self._run_db(self.store.set_meta, "round_end_ts", str(end_sec))

        # 首次啟動僅記錄當前賽季 ID，若本賽季尚未滿 30 天則順便排定博物館自動更新
        if not saved_round_id:
            await self._run_db(self.store.set_meta, "current_round_id", new_round_id)
            if begin_sec and (begin_sec + 30 * 86400) > time.time():
                due_ts = begin_sec + 30 * 86400
                await self._run_db(self.store.set_meta, "museum_refresh_due_ts", str(int(due_ts)))
                log.info("首次記錄賽季 ID：%s（結束 %s），排定博物館自動更新於 %d", new_round_id, end_sec, due_ts)
            else:
                log.info("首次記錄當前賽季 ID：%s（結束 %s）", new_round_id, end_sec)
            return begin_sec, end_sec

        if new_round_id == saved_round_id:
            return begin_sec, end_sec

        # 偵測到新賽季：清理非保留資料、更新賽季紀錄，並排定 30 天後自動更新博物館
        stats = await self._run_db(self.store.cleanup_for_new_round)
        await self._run_db(self.store.set_meta, "current_round_id", new_round_id)
        due_ts = int((begin_sec or time.time()) + 30 * 86400)
        await self._run_db(self.store.set_meta, "museum_refresh_due_ts", str(due_ts))
        self.company_catalog = []
        if await self._run_db(self._save_json_meta, "cache_company_catalog", []):
            self._persisted_company_catalog = []
        else:
            self._persisted_company_catalog = None
        self.api._cache.clear()
        await self.sync_realtime_watchers()
        log.info(
            "偵測到新賽季 (%s -> %s)，已完成自動清理並排定博物館於 %d 自動更新：%s",
            saved_round_id,
            new_round_id,
            due_ts,
            stats,
        )

        period_txt = (
            f"<t:{begin_sec}:d> <t:{begin_sec}:T> ～ <t:{end_sec}:d> <t:{end_sec}:T>"
            if (begin_sec and end_sec)
            else "已開始"
        )

        embed = discord.Embed(
            title="🔄 新賽季開始 — 已自動清理舊賽季資料",
            description=(
                f"偵測到賽季切換：`{saved_round_id}` → **`{new_round_id}`**\n"
                f"賽季時間：{period_txt}\n"
                f"博物館自動更新排程：<t:{due_ts}:d> <t:{due_ts}:T>（<t:{due_ts}:R>）"
            ),
            color=discord.Color.green(),
        )
        embed.add_field(
            name="已自動清理項目",
            value=(
                f"• 定時推播訂閱：`{stats['deleted_scheduled']}` 筆\n"
                f"• 股價變動通知：`{stats['deleted_price_alerts']}` 筆\n"
                f"• 指定價位通知：`{stats['deleted_target_alerts']}` 筆\n"
                f"• 新買賣單追蹤：`{stats.get('deleted_order_alerts', 0)}` 筆\n"
                f"• 即時成交追蹤：`{stats.get('deleted_trade_alerts', 0)}` 筆\n"
                f"• 一般玩家名冊：`{stats['deleted_users']}` 筆（並重置舊排行榜名次）"
            ),
            inline=False,
        )
        embed.add_field(
            name="已完整保留項目",
            value=(
                f"• 帳號綁定（`/bind`）：`{stats['kept_bindings']}` 筆\n"
                f"• 已釘選／具自訂別稱／已綁定玩家名冊：`{stats['kept_users']}` 筆"
            ),
            inline=False,
        )
        _set_timed_footer(embed, "請於新賽季公司上市後重新訂閱所需通知。")

        if not (await self._run_db(self.get_system_notify_config)):
            log.info("未開啟系統監控通知頻道，略過發送換賽季公告")
            return begin_sec, end_sec
        await self._send_system_status_notice(embed)
        return begin_sec, end_sec

    async def _run_round_scheduler(self) -> None:
        """依官方伺服器記錄的賽季起訖時間自動排程喚醒，平時零額外輪詢。"""
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                _begin_sec, end_sec = await self._sync_round_state_once()
                wake_ts, label = await self._run_db(self._compute_next_round_wake, end_sec)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("賽季自動排程同步失敗，5 分鐘後重試: %s", exc)
                wake_ts = time.time() + 300.0
                label = "連線重試"

            self._round_next_wake_ts = wake_ts
            self._round_next_event_label = label
            log.info("新賽季自動排程已就緒：下次喚醒=%s（%s）", _format_utc8_ts(wake_ts), label)

            try:
                while not self.is_closed():
                    remaining = wake_ts - time.time()
                    if remaining <= 0:
                        break
                    # 每小時分片休眠，避免超長 sleep 受系統時間調整影響並保持可即時取消
                    await asyncio.sleep(min(remaining, 3600.0))
            except asyncio.CancelledError:
                raise

    # ---------- 背景任務 1：定時推播（同頻道合併卡片並 @所有到期訂閱者） ----------
    def _get_meta_json_lock(self) -> threading.Lock:
        lock = getattr(self, "_meta_json_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._meta_json_lock = lock
        return lock

    async def _run_db(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """將同步 SQLite 操作移至背景執行緒執行，避免資料庫鎖等待阻塞 asyncio 事件迴圈。"""
        return await asyncio.to_thread(fn, *args, **kwargs)

    async def _retry_pending_deliveries(self) -> None:
        """從 SQLite 持久化送達佇列定期補發所有到期（next_retry_at <= now）的失敗通知，並每 6 小時清理超過 7 天的舊送達與掛單配對紀錄。"""
        try:
            now_ts = time.time()
            if (now_ts - self._last_delivery_prune_ts) >= 6 * 3600:
                self._last_delivery_prune_ts = now_ts
                try:
                    pruned = await self._run_db(self.store.prune_old_notification_deliveries, max_age_sec=7 * 86400)
                    if pruned > 0:
                        log.info("定期清理完成：已清除 %d 筆超過 7 天之舊通知送達／掛單配對紀錄", pruned)
                except Exception as prune_exc:
                    log.warning("定期清理舊通知與掛單配對紀錄失敗: %s", prune_exc)
            await self._run_db(self.store.recover_expired_sending_deliveries)
            await self._run_db(self.store.expire_stale_pending_deliveries, max_age_sec=CATCHUP_MAX_AGE_SEC)
            due_rows = await self._run_db(
                self.store.list_due_pending_deliveries,
                max_age_sec=CATCHUP_MAX_AGE_SEC,
                limit=20,
            )
            if not due_rows:
                return
            for row in due_rows:
                ev_key = str(row["event_key"])
                ch_id = int(row["channel_id"])
                lock_key = f"{ev_key}#{ch_id}"
                if ev_key in self._in_flight_events or lock_key in self._in_flight_events:
                    continue
                async with self._get_delivery_lock(lock_key):
                    # 進鎖後原子認領 pending -> sending（附租約），並依最新訂閱表複查有效收件人
                    claimed = await self._run_db(self.store.claim_pending_delivery, ev_key, ch_id, lease_sec=60.0)
                    if not claimed:
                        continue
                    raw_payload = str(claimed.get("payload_json") or "")
                    if not raw_payload:
                        await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "dead_letter")
                        log.warning("通知 %s（頻道 %s）缺少持久化 payload，已轉為 dead_letter", ev_key, ch_id)
                        continue
                    try:
                        data = json.loads(raw_payload)
                        embed_dict = data.get("embed")
                        if not isinstance(embed_dict, dict):
                            raise ValueError("missing embed dict")
                        embed = discord.Embed.from_dict(embed_dict)
                        content = data.get("content")
                    except Exception as parse_exc:
                        await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "dead_letter")
                        log.warning("通知 %s（頻道 %s）payload 解析失敗，已轉為 dead_letter: %s", ev_key, ch_id, parse_exc)
                        continue

                    active_recips_for_send: list[int] | None = None
                    base_content_for_send: str | None = (
                        data.get("content_without_mentions")
                        if isinstance(data.get("content_without_mentions"), str)
                        else None
                    )
                    try:
                        recips = data.get("recipient_user_ids")
                        if isinstance(recips, list):
                            norm_recips = [int(x) for x in recips if str(x).isdigit()]
                            mem_bl = getattr(self, "blacklisted_user_ids", set())
                            db_bl = await self._run_db(self.store.list_blacklisted_user_ids)
                            all_bl = mem_bl | db_bl
                            if bool(data.get("skip_subscription_recheck")):
                                active_recips = [u for u in norm_recips if u not in all_bl]
                            else:
                                active_list = await self._run_db(
                                    self.store.filter_active_recipients_for_event,
                                    ev_key,
                                    ch_id,
                                    norm_recips,
                                )
                                active_recips = [u for u in active_list if u not in all_bl]
                            if not active_recips:
                                await self._run_db(self.store.delete_pending_delivery, ev_key, ch_id)
                                continue
                            active_recips_for_send = active_recips
                            if active_recips != norm_recips:
                                mention_str = format_mentions(active_recips)
                                if base_content_for_send is not None:
                                    content = f"{base_content_for_send} {mention_str}".strip() if base_content_for_send else mention_str
                                else:
                                    content = _build_push_content(embed, mention_str)
                    except Exception as db_exc:
                        # SQLite 暫時性錯誤不得誤判為 payload 損壞，也不得消耗 Discord 發送重試額度
                        log.warning("通知 %s（頻道 %s）查詢有效收件人時資料庫暫時失敗，保留待重試: %s", ev_key, ch_id, db_exc)
                        try:
                            await self._run_db(
                                self.store.release_sending_delivery_without_penalty,
                                ev_key,
                                ch_id,
                                retry_delay_sec=30.0,
                            )
                        except Exception:
                            pass
                        continue

                    self._in_flight_events.add(lock_key)
                    try:
                        _, send_status = await self._send_channel_notification(
                            ch_id,
                            content=content,
                            embed=embed,
                            allowed_mentions=discord.AllowedMentions(users=True),
                            recipient_user_ids=active_recips_for_send,
                            content_without_mentions=base_content_for_send,
                        )
                        if send_status == "ok":
                            await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "delivered")
                            log.info("背景補發成功：%s → 頻道 %s", ev_key, ch_id)
                        elif send_status == "cancelled":
                            await self._run_db(self.store.delete_pending_delivery, ev_key, ch_id)
                        elif send_status == "permanent":
                            await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "permanent")
                            log.warning("背景補發頻道 %s 永久失效（403/404），停止重試 (%s)", ch_id, ev_key)
                        else:
                            final_st = await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "pending")
                            if final_st == "dead_letter":
                                log.warning("通知 %s（頻道 %s）已達重試上限，轉為 dead_letter", ev_key, ch_id)
                    finally:
                        self._in_flight_events.discard(lock_key)
        except Exception as exc:
            log.warning("背景補發 pending 通知時發生錯誤: %s", exc)

    @tasks.loop(seconds=SCHEDULE_CHECK_SECONDS)
    async def scheduled_push_loop(self) -> None:
        try:
            await self._run_db(self.store.set_meta, "last_alive_ts", str(int(time.time())))
            self._write_health_status()
            await self._retry_pending_deliveries()
            due_subs = await self._run_db(self.store.list_due_scheduled_subs)
            if not due_subs:
                return

            log.info("定時推播檢查：發現 %d 筆到期訂閱。", len(due_subs))
            by_company: dict[str, list] = defaultdict(list)
            for sub in due_subs:
                by_company[sub.company_id].append(sub)

            for cid, subs in by_company.items():
                try:
                    company = self.realtime.get_company_snapshot(cid) or await self.api.get_company_detail(cid, use_cache=False)
                    if not company:
                        log.warning("定時推播略過：找不到公司資料 (%s)", cid)
                        continue

                    try:
                        vip_extra = await self.api.get_company_vip_extra_shares(cid, use_cache=True)
                    except Exception as vip_exc:
                        log.warning("定時推播取得 VIP 加權失敗 (%s)，改以 0 繼續推播: %s", cid, vip_exc)
                        vip_extra = 0.0

                    embed = build_company_embed(
                        company,
                        title_prefix="[定時推播] ",
                        vip_level=0,
                        vip_extra_shares=vip_extra,
                    )

                    by_channel: dict[int, list] = defaultdict(list)
                    for sub in subs:
                        by_channel[sub.channel_id].append(sub)

                    mem_bl = getattr(self, "blacklisted_user_ids", set())
                    db_bl = await self._run_db(self.store.list_blacklisted_user_ids)
                    all_bl = mem_bl | db_bl
                    for ch_id, ch_subs in by_channel.items():
                        active_subs = [s for s in ch_subs if s.user_id not in all_bl]
                        if not active_subs:
                            continue
                        try:
                            recip_ids = [s.user_id for s in active_subs]
                            mentions = format_mentions(recip_ids)
                            _, send_status = await self._send_channel_notification(
                                ch_id,
                                content=_build_push_content(embed, mentions),
                                embed=embed,
                                allowed_mentions=discord.AllowedMentions(users=True),
                                recipient_user_ids=recip_ids,
                                content_without_mentions=_build_push_content(embed, ""),
                            )
                            if send_status == "ok":
                                log.info("定時推播已發送：公司=%s 頻道=%s 訂閱數=%d", cid, ch_id, len(active_subs))
                                for s in active_subs:
                                    await self._run_db(self.store.mark_scheduled_sent, s.channel_id, s.user_id, cid)
                            else:
                                log.warning("定時推播未成功送達（%s）：公司=%s 頻道=%s，保留到期狀態待下次重試", send_status, cid, ch_id)
                        except Exception as ch_exc:
                            log.warning("定時推播發送至頻道 %s 失敗 (%s): %s", ch_id, cid, ch_exc)
                except Exception as exc:
                    log.warning("定時推播失敗 (%s): %s", cid, exc)
                await asyncio.sleep(3.5)
        except Exception as outer_exc:
            log.exception("scheduled_push_loop 發生未預期例外: %s", outer_exc)

    @scheduled_push_loop.before_loop
    async def before_scheduled_push(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(seconds=30)
    async def ddp_sync_watchdog_loop(self) -> None:
        """固定 30 秒週期監察 DDP 批次訂閱同步與健康狀態，不受 /set_intervals 推播週期影響。"""
        try:
            self._write_health_status()
            await self._check_ddp_sync_watchdog()
        except Exception as exc:
            log.exception("ddp_sync_watchdog_loop 發生未預期例外: %s", exc)

    @ddp_sync_watchdog_loop.before_loop
    async def before_ddp_sync_watchdog(self) -> None:
        await self.wait_until_ready()

    # ---------- 即時長連線回呼 1：股價更新 + 指定價位達標（毫秒級推播，0 重複訂閱） ----------
    async def _on_realtime_company_changed(
        self,
        company: dict,
        old_last: int | None,
        old_list: int | None,
    ) -> None:
        cid = str(company.get("_id") or "")
        if not cid:
            return
        # 依公司 ID 串行化處理，避免多 worker 並行時較舊事件晚完成而倒退覆寫 SQLite 價格快照
        async with self._company_price_locks[cid]:
            await self._on_realtime_company_changed_locked(cid, company, old_last, old_list)

    async def _on_realtime_company_changed_locked(
        self,
        cid: str,
        company: dict,
        old_last: int | None,
        old_list: int | None,
    ) -> None:
        try:
            new_last = company.get("lastPrice")
            new_list = company.get("listPrice")

            # 同步更新公司下拉選單快取中的即時價格
            for item in self.company_catalog:
                if item.get("_id") == cid:
                    item["lastPrice"] = new_last
                    item["listPrice"] = new_list
                    if company.get("totalValue") is not None:
                        item["totalValue"] = company.get("totalValue")
                    break

            price_subs = [
                a for a in await self._run_db(self.store.list_all_price_alerts) if a.company_id == cid
            ]
            target_subs = [
                t for t in await self._run_db(self.store.list_all_target_price_alerts) if t.company_id == cid
            ]
            if not price_subs and not target_subs:
                return

            # 1) 股價變動通知（精簡卡片：只顯示價格變動與漲跌幅，不重複輸出完整公司資料）
            changed_subs = [
                s for s in price_subs if (s.last_price != new_last or s.list_price != new_list)
            ]
            if changed_subs:
                ref = changed_subs[0]
                cname = company.get("companyName") or ref.company_name or cid

                def _fmt_price_delta(old_v: int | None, new_v: int | None) -> str:
                    if old_v is None or new_v is None or old_v == new_v:
                        return ""
                    diff = new_v - old_v
                    sign = "+" if diff > 0 else ""
                    if old_v > 0:
                        pct = diff / old_v * 100.0
                        return f"（`{sign}{fmt_num(diff)}` / `{sign}{pct:.1f}%`）"
                    return f"（`{sign}{fmt_num(diff)}`）"

                diff_last = (
                    (new_last - ref.last_price)
                    if (new_last is not None and ref.last_price is not None)
                    else 0
                )
                diff_list = (
                    (new_list - ref.list_price)
                    if (new_list is not None and ref.list_price is not None)
                    else 0
                )
                trend = diff_last if diff_last != 0 else diff_list
                if trend > 0:
                    icon, color = "📈", discord.Color.green()
                elif trend < 0:
                    icon, color = "📉", discord.Color.red()
                else:
                    icon, color = "📊", discord.Color.gold()

                embed = discord.Embed(
                    title=f"{icon} [股價即時更新] {cname}",
                    url=f"{BASE_URL}/company/detail/{cid}",
                    description=(
                        f"• 最後價格：`${fmt_num(ref.last_price)}` → **`${fmt_num(new_last)}`**"
                        f"{_fmt_price_delta(ref.last_price, new_last)}\n"
                        f"• 參考價格：`${fmt_num(ref.list_price)}` → **`${fmt_num(new_list)}`**"
                        f"{_fmt_price_delta(ref.list_price, new_list)}"
                    ),
                    color=color,
                )
                pic = company.get("pictureSmall") or company.get("pictureBig")
                if pic:
                    embed.set_thumbnail(url=pic)
                _set_timed_footer(embed, f"Company ID: {cid}")

                by_channel: dict[int, list] = defaultdict(list)
                for sub in changed_subs:
                    by_channel[sub.channel_id].append(sub)

                price_event_key = f"price:{cid}:{ref.last_price}->{new_last}:{ref.list_price}->{new_list}:{int(time.time() * 1000)}"
                for ch_id, ch_subs in by_channel.items():
                    mentions = format_mentions([s.user_id for s in ch_subs])
                    _, send_status = await self._deliver_to_channel(
                        price_event_key,
                        ch_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=discord.AllowedMentions(users=True),
                        recipient_user_ids=[s.user_id for s in ch_subs],
                    )
                    if send_status == "permanent":
                        log.warning("即時股價通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, cid)

                await self._run_db(self.store.update_price_alert_snapshot, cid, new_last, new_list)

            # 2) 指定價位達標通知
            need_resync = False
            vip_extra: float | None = None
            for alert in target_subs:
                current_val = new_last if alert.price_field == "lastPrice" else new_list
                if current_val is None:
                    continue

                hit = (
                    current_val >= alert.target_price
                    if alert.direction == "above"
                    else current_val <= alert.target_price
                )

                if hit and not alert.triggered:
                    if vip_extra is None:
                        try:
                            vip_extra = await self.api.get_company_vip_extra_shares(cid, use_cache=True)
                        except Exception:
                            vip_extra = 0.0
                    field_name = PRICE_FIELD_LABEL.get(alert.price_field, alert.price_field)
                    dir_name = DIRECTION_LABEL.get(alert.direction, alert.direction)
                    embed = build_company_embed(
                        company,
                        title_prefix="[指定價位達標] ",
                        vip_level=0,
                        vip_extra_shares=vip_extra,
                    )
                    embed.color = (
                        discord.Color.green() if alert.direction == "above" else discord.Color.red()
                    )
                    embed.description = (
                        f"觸發條件：{field_name} **{dir_name} `${fmt_num(alert.target_price)}`**\n"
                        f"目前 {field_name}：**`${fmt_num(current_val)}`**"
                        + ("（單次觸發，已自動移除此提醒）" if alert.one_shot else "（持續監控中）")
                    )
                    mentions = format_mentions([alert.user_id])
                    target_event_key = f"target:{alert.id}:{current_val}:{int(time.time() * 1000)}"
                    _, send_status = await self._deliver_to_channel(
                        target_event_key,
                        alert.channel_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=discord.AllowedMentions(users=True),
                        recipient_user_ids=[alert.user_id],
                        skip_subscription_recheck=bool(alert.one_shot),
                    )
                    if send_status == "permanent":
                        log.warning("指定價位通知頻道 %s 無法存取（已刪除或無權限）(%s)", alert.channel_id, cid)
                    if alert.one_shot:
                        await self._run_db(self.store.delete_target_price_alert_by_id, alert.id)
                        need_resync = True
                    else:
                        await self._run_db(self.store.set_target_price_triggered, alert.id, True)
                elif not hit and alert.triggered:
                    await self._run_db(self.store.set_target_price_triggered, alert.id, False)

            if need_resync:
                await self.sync_realtime_watchers()
        except Exception as exc:
            log.warning("處理即時股價事件失敗 (%s): %s", cid, exc)

    # ---------- 即時長連線回呼 2：新買賣單推播 ----------
    # ---------- 斷線／重啟通知補回水位管理 ----------
    def _load_log_watermarks(self) -> dict[str, dict]:
        raw = self.store.get_meta("catchup_log_watermarks")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_log_watermarks(self, watermarks: dict[str, dict]) -> None:
        try:
            self.store.set_meta(
                "catchup_log_watermarks",
                json.dumps(watermarks, ensure_ascii=False, separators=(",", ":")),
            )
        except Exception as exc:
            log.warning("儲存通知補回水位失敗: %s", exc)

    def _record_log_watermark(
        self,
        cid: str,
        kind: str,  # "order" | "trade"
        doc_id: str | None = None,
        created_ms: int | None = None,
        advance_ms: bool = True,
    ) -> None:
        if not cid:
            return
        with self._get_meta_json_lock():
            wm = self._load_log_watermarks()
            entry = wm.get(cid)
            if not isinstance(entry, dict):
                entry = {"last_order_ms": 0, "last_trade_ms": 0, "seen_ids": []}
            if advance_ms:
                ts_ms = int(created_ms or 0) or int(time.time() * 1000)
                key_ms = "last_order_ms" if kind == "order" else "last_trade_ms"
                if ts_ms > int(entry.get(key_ms) or 0):
                    entry[key_ms] = ts_ms
            if doc_id:
                seen = [str(x) for x in (entry.get("seen_ids") or []) if x]
                if doc_id not in seen:
                    seen.append(doc_id)
                entry["seen_ids"] = seen[-40:]
            wm[cid] = entry
            self._save_log_watermarks(wm)

    def _load_market_begins(self) -> dict[str, int]:
        raw = self.store.get_meta("catchup_market_begins")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return {str(k): int(v) for k, v in data.items() if v} if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_market_begins(self, begins: dict[str, int]) -> None:
        try:
            self.store.set_meta(
                "catchup_market_begins",
                json.dumps(begins, ensure_ascii=False, separators=(",", ":")),
            )
        except Exception as exc:
            log.warning("儲存系統事件水位失敗: %s", exc)

    def _merge_market_begins(self, updates: dict[str, int]) -> dict[str, int]:
        """在鎖內原子合併 catchup_market_begins，並強制同一事件鍵水位僅單調遞增，防止亂序回呼倒退覆蓋。"""
        with self._get_meta_json_lock():
            current = self._load_market_begins()
            changed = False
            for ev_key, ts in updates.items():
                val = int(ts)
                prev = int(current.get(ev_key, 0) or 0)
                if val > prev:
                    current[ev_key] = val
                    changed = True
            if changed:
                self._save_market_begins(current)
            return current

    async def _on_realtime_log_ready(self, cid: str, logs: list[dict]) -> None:
        """
        companyLog 訂閱就緒時，依 SQLite 水位時間戳自動補回斷線／重啟期間遺漏的：
        1) 新買賣單（含公司釋股）
        2) 即時成交紀錄
        僅補回 CATCHUP_MAX_AGE_SEC（6 小時）內且未通知過的紀錄，避免首次訂閱或長時關機洗版。
        """
        try:
            now_ms = int(time.time() * 1000)
            min_allowed_ms = now_ms - CATCHUP_MAX_AGE_SEC * 1000
            wm = await self._run_db(self._load_log_watermarks)
            entry = wm.get(cid) if isinstance(wm.get(cid), dict) else {}
            seen_ids = set(str(x) for x in (entry.get("seen_ids") or []))
            last_order_ms = int(entry.get("last_order_ms") or 0)
            last_trade_ms = int(entry.get("last_trade_ms") or 0)

            has_order_sub = any(s.company_id == cid for s in await self._run_db(self.store.list_all_order_alerts))
            has_trade_sub = any(s.company_id == cid for s in await self._run_db(self.store.list_all_trade_alerts))

            # 若離線期間熱門股超過預設 30 筆 companyLog 視窗，最多向後補查 1 頁（offset=30，共約 60 筆）
            extra_page_failed = False
            active_cutoffs = []
            if has_order_sub and last_order_ms > 0:
                active_cutoffs.append(max(last_order_ms, min_allowed_ms))
            if has_trade_sub and last_trade_ms > 0:
                active_cutoffs.append(max(last_trade_ms, min_allowed_ms))
            if active_cutoffs and len(logs) >= 28:
                earliest_cutoff = min(active_cutoffs)
                oldest_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                if oldest_ms > earliest_cutoff:
                    try:
                        extra_logs = await self.api.get_company_logs_page(cid, offset=30)
                        if extra_logs:
                            merged_by_id = {str(d.get("_id") or ""): d for d in logs if d.get("_id")}
                            for ed in extra_logs:
                                eid = str(ed.get("_id") or "")
                                if eid and eid not in merged_by_id:
                                    merged_by_id[eid] = ed
                            logs = sorted(
                                merged_by_id.values(),
                                key=lambda d: _ejson_unix_ms(d.get("createdAt")),
                            )
                    except Exception as page_exc:
                        extra_page_failed = True
                        log.debug("補查公司 %s 較早一頁 companyLog 失敗，沿用預設 30 筆視窗並保留水位: %s", cid, page_exc)

            # 1) 補回新買賣單（含公司釋股）
            if has_order_sub:
                order_catchup_ok = True
                if last_order_ms > 0:
                    cutoff_o = max(last_order_ms, min_allowed_ms)
                    missed_orders: list[dict] = []
                    for doc in logs:
                        ltype = doc.get("logType")
                        if ltype not in ("購買下單", "販賣下單", "公司釋股"):
                            continue
                        doc_id = str(doc.get("_id") or "")
                        synth_id = f"log:{doc_id}"
                        doc_ms = _ejson_unix_ms(doc.get("createdAt"))
                        has_pending = doc_id and doc_ms >= min_allowed_ms and (await self._run_db(self.store.has_pending_delivery, f"order:{cid}:{synth_id}"))
                        if not doc_id or (not has_pending and (doc_ms <= cutoff_o or synth_id in seen_ids)):
                            continue
                        if ltype == "公司釋股":
                            uid = "!system"
                        else:
                            raw_uids = doc.get("userId")
                            uid = raw_uids[0] if isinstance(raw_uids, list) and raw_uids else str(raw_uids or "")
                        data = doc.get("data") or {}
                        missed_orders.append(
                            {
                                "_id": synth_id,
                                "companyId": cid,
                                "orderType": "購入" if ltype == "購買下單" else "賣出",
                                "userId": str(uid),
                                "unitPrice": data.get("price"),
                                "amount": data.get("amount", 0),
                                "done": 0,
                                "createdAt": doc.get("createdAt"),
                                "_source": "log",
                                "_catchup": True,
                                "_preserve_watermark": extra_page_failed,
                            }
                        )
                    for item in missed_orders[-CATCHUP_MAX_ITEMS_PER_COMPANY:]:
                        if not await self._on_realtime_order_added(item):
                            order_catchup_ok = False
                    if len(missed_orders) > CATCHUP_MAX_ITEMS_PER_COMPANY:
                        overflow_orders = missed_orders[:-CATCHUP_MAX_ITEMS_PER_COMPANY]
                        oldest_log_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                        may_have_more = extra_page_failed or (len(logs) >= 58 and oldest_log_ms > cutoff_o)
                        await self._send_catchup_overflow_summary(
                            cid=cid,
                            kind="order",
                            overflow_count=len(overflow_orders),
                            may_have_more=may_have_more,
                            cutoff_ms=cutoff_o,
                            first_overflow_id=str(overflow_orders[0].get("_id") or ""),
                        )
                if order_catchup_ok and not extra_page_failed:
                    await self._run_db(self._record_log_watermark, cid, "order", created_ms=now_ms)

            # 2) 補回即時成交
            if has_trade_sub:
                trade_catchup_ok = True
                if last_trade_ms > 0:
                    cutoff_t = max(last_trade_ms, min_allowed_ms)
                    missed_trades: list[dict] = []
                    for doc in logs:
                        if doc.get("logType") != "交易紀錄":
                            continue
                        doc_id = str(doc.get("_id") or "")
                        doc_ms = _ejson_unix_ms(doc.get("createdAt"))
                        has_pending = doc_id and doc_ms >= min_allowed_ms and (await self._run_db(self.store.has_pending_delivery, f"trade:{cid}:{doc_id}"))
                        if not doc_id or (not has_pending and (doc_ms <= cutoff_t or doc_id in seen_ids)):
                            continue
                        item = dict(doc)
                        item["_catchup"] = True
                        item["_preserve_watermark"] = extra_page_failed
                        missed_trades.append(item)
                    for item in missed_trades[-CATCHUP_MAX_ITEMS_PER_COMPANY:]:
                        if not await self._on_realtime_trade_added(item):
                            trade_catchup_ok = False
                    if len(missed_trades) > CATCHUP_MAX_ITEMS_PER_COMPANY:
                        overflow_trades = missed_trades[:-CATCHUP_MAX_ITEMS_PER_COMPANY]
                        oldest_log_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                        may_have_more = extra_page_failed or (len(logs) >= 58 and oldest_log_ms > cutoff_t)
                        await self._send_catchup_overflow_summary(
                            cid=cid,
                            kind="trade",
                            overflow_count=len(overflow_trades),
                            may_have_more=may_have_more,
                            cutoff_ms=cutoff_t,
                            first_overflow_id=str(overflow_trades[0].get("_id") or ""),
                        )
                if trade_catchup_ok and not extra_page_failed:
                    await self._run_db(self._record_log_watermark, cid, "trade", created_ms=now_ms)
        except Exception as exc:
            log.warning("補回公司 %s 斷線期間掛單／成交紀錄失敗: %s", cid, exc)

    async def _send_catchup_overflow_summary(
        self,
        *,
        cid: str,
        kind: str,
        overflow_count: int,
        may_have_more: bool,
        cutoff_ms: int,
        first_overflow_id: str,
    ) -> None:
        """當斷線補發事件超過單公司防洗版上限（8 筆）時，補發一張精簡摘要卡提示訂閱者尚有較舊紀錄未逐筆展開。"""
        if overflow_count <= 0:
            return
        if kind == "order":
            subs = [s for s in await self._run_db(self.store.list_all_order_alerts) if s.company_id == cid]
            kind_label = "新買賣單"
        else:
            subs = [s for s in await self._run_db(self.store.list_all_trade_alerts) if s.company_id == cid]
            kind_label = "即時成交紀錄"
        if not subs:
            return

        cname = subs[0].company_name
        count_text = f"至少 `{overflow_count}` 筆" if may_have_more else f"`{overflow_count}` 筆"
        embed = discord.Embed(
            title=f"[補發超額摘要] {cname}",
            url=f"{BASE_URL}/company/detail/{cid}",
            description=(
                f"斷線／重啟期間此公司遺漏的{kind_label}超過防洗版上限；"
                f"已逐筆補發最新 `{CATCHUP_MAX_ITEMS_PER_COMPANY}` 筆，另有 {count_text} 較舊紀錄未逐筆展開。\n"
                f"請點擊上方標題前往公司頁面查看完整紀錄。"
            ),
            color=discord.Color.orange(),
        )
        _set_timed_footer(embed, f"Company ID: {cid}")

        by_channel: dict[int, list] = defaultdict(list)
        for s in subs:
            by_channel[s.channel_id].append(s)

        summary_key = f"catchup_overflow:{kind}:{cid}:{cutoff_ms}:{first_overflow_id}"
        for ch_id, ch_subs in by_channel.items():
            mentions = format_mentions([s.user_id for s in ch_subs])
            await self._deliver_to_channel(
                summary_key,
                ch_id,
                content=_build_push_content(embed, mentions),
                embed=embed,
                allowed_mentions=discord.AllowedMentions(users=True),
                recipient_user_ids=[s.user_id for s in ch_subs],
            )

    def _get_user_delivery_locks(self, user_ids: list[int] | set[int] | tuple[int, ...]) -> list[asyncio.Lock]:
        """以固定 64 條 User ID 條紋鎖池回傳遞增排序後的鎖清單，協調黑名單操作與在途發送並避免死鎖。"""
        stripes = getattr(self, "_user_delivery_lock_stripes", None)
        if not stripes:
            stripes = tuple(asyncio.Lock() for _ in range(64))
            self._user_delivery_lock_stripes = stripes
        indices = sorted({int(u) % len(stripes) for u in user_ids if int(u) > 0})
        return [stripes[i] for i in indices]

    async def add_user_to_blacklist_and_sync(
        self,
        target_id: int,
        *,
        reason: str = "",
        added_by: int = 0,
        clear_subs: bool = True,
    ) -> tuple[bool, int]:
        """將使用者加入黑名單、清理待發佇列並等待該使用者的在途發送鎖釋放，防止黑名單競態。"""
        is_new = await self._run_db(self.store.add_blacklisted_user, 
            target_id,
            reason=reason,
            added_by=added_by,
        )
        self.blacklisted_user_ids.add(target_id)
        removed_subs = 0
        try:
            if clear_subs:
                removed_subs = await self._run_db(self.store.remove_all_user_subscriptions, target_id)
                if removed_subs > 0:
                    await self.sync_realtime_watchers()
            else:
                await self._run_db(self.store.prune_user_from_pending_deliveries, target_id)
        finally:
            # 柵欄等待放進 finally：即使訂閱同步發生例外，仍必須等待該使用者的在途發送鎖結算
            async with contextlib.AsyncExitStack() as stack:
                for lock in self._get_user_delivery_locks([target_id]):
                    await stack.enter_async_context(lock)
        return is_new, removed_subs

    async def _send_channel_notification(
        self,
        channel_id: int,
        *,
        content: str | None = None,
        embed: discord.Embed,
        allowed_mentions: discord.AllowedMentions | None = None,
        max_attempts: int = 3,
        recipient_user_ids: list[int] | None = None,
        content_without_mentions: str | None = None,
    ) -> tuple[discord.Message | None, str]:
        """發送頻道通知，區分永久失效（403/404）、已取消（黑名單阻斷）與暫時性失敗（自動短退避重試）。
        每次實際呼叫 channel.send() 前皆於使用者鎖內複核黑名單，避免黑名單與在途發送競態。
        回傳 (message_or_none, status)，status 為 'ok' | 'cancelled' | 'permanent' | 'transient'。
        """
        norm_recips: list[int] = (
            list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
            if recipient_user_ids is not None
            else []
        )
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            try:
                channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
                if not isinstance(channel, discord.abc.Messageable):
                    return (None, "permanent")
                async with contextlib.AsyncExitStack() as stack:
                    if norm_recips:
                        for lock in self._get_user_delivery_locks(norm_recips):
                            await stack.enter_async_context(lock)
                        mem_bl = getattr(self, "blacklisted_user_ids", set())
                        active_recips = [u for u in norm_recips if u not in mem_bl]
                        if not active_recips:
                            return (None, "cancelled")
                        if active_recips != norm_recips:
                            mention_str = format_mentions(active_recips)
                            if content_without_mentions is not None:
                                attempt_content = (
                                    f"{content_without_mentions} {mention_str}".strip()
                                    if content_without_mentions
                                    else mention_str
                                )
                            else:
                                attempt_content = _build_push_content(embed, mention_str)
                        else:
                            attempt_content = content
                    else:
                        attempt_content = content
                    msg_obj = await channel.send(
                        content=attempt_content,
                        embed=embed,
                        allowed_mentions=allowed_mentions,
                    )
                return (msg_obj, "ok")
            except (discord.NotFound, discord.Forbidden):
                return (None, "permanent")
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(1.0 * (2 ** attempt))
        log.warning("頻道 %s 通知重試 %d 次後仍暫時失敗: %s", channel_id, max_attempts, last_exc)
        return (None, "transient")

    def _get_delivery_lock(self, lock_key: str) -> asyncio.Lock:
        """以固定 256 條條紋鎖池提供單頻道送達序列化，避免鎖字典隨事件鍵無界增長。"""
        return self._delivery_lock_stripes[hash(lock_key) % len(self._delivery_lock_stripes)]

    async def _deliver_to_channel(
        self,
        event_key: str,
        channel_id: int,
        *,
        content: str | None = None,
        embed: discord.Embed,
        allowed_mentions: discord.AllowedMentions | None = None,
        recipient_user_ids: list[int] | None = None,
        skip_subscription_recheck: bool = False,
    ) -> tuple[discord.Message | None, str]:
        """統一單頻道發送、共用 (event_key, channel_id) 鎖定與 SQLite 持久化送達狀態寫入。"""
        if not event_key:
            return await self._send_channel_notification(
                channel_id,
                content=content,
                embed=embed,
                allowed_mentions=allowed_mentions,
            )

        lock_key = f"{event_key}#{channel_id}"
        async with self._get_delivery_lock(lock_key):
            if channel_id in (await self._run_db(self.store.get_delivered_channel_ids, event_key)):
                return (None, "ok")
            if recipient_user_ids is not None:
                uniq_recips = list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
                if uniq_recips:
                    mem_bl = getattr(self, "blacklisted_user_ids", set())
                    active_recips = [
                        u for u in await self._run_db(self.store.filter_active_recipients_for_event, event_key, channel_id, uniq_recips)
                        if u not in mem_bl
                    ]
                    if not active_recips:
                        return (None, "ok")
                    if active_recips != uniq_recips:
                        recipient_user_ids = active_recips
                        content = _build_push_content(embed, format_mentions(active_recips))
            self._in_flight_events.add(lock_key)
            try:
                msg_obj, send_status = await self._send_channel_notification(
                    channel_id,
                    content=content,
                    embed=embed,
                    allowed_mentions=allowed_mentions,
                    recipient_user_ids=recipient_user_ids,
                    content_without_mentions=_build_push_content(embed, ""),
                )
                if send_status == "ok":
                    await self._run_db(self.store.mark_notification_delivery, event_key, channel_id, "delivered")
                elif send_status == "cancelled":
                    await self._run_db(self.store.delete_pending_delivery, event_key, channel_id)
                    return (None, "ok")
                elif send_status == "permanent":
                    await self._run_db(self.store.mark_notification_delivery, event_key, channel_id, "permanent")
                else:
                    payload_obj: dict[str, Any] = {
                        "content": content,
                        "embed": embed.to_dict(),
                    }
                    if recipient_user_ids is not None:
                        uniq_recips = list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
                        payload_obj["recipient_user_ids"] = uniq_recips
                        payload_obj["content_without_mentions"] = _build_push_content(embed, "")
                    if skip_subscription_recheck:
                        payload_obj["skip_subscription_recheck"] = True
                    payload_json = json.dumps(
                        payload_obj,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    await self._run_db(self.store.mark_notification_delivery, 
                        event_key,
                        channel_id,
                        "pending",
                        payload_json=payload_json,
                    )
                return (msg_obj, send_status)
            finally:
                self._in_flight_events.discard(lock_key)

    async def _on_realtime_order_added(self, order: dict) -> bool:
        oid = str(order.get("_id") or "")
        cid = str(order.get("companyId") or "")
        otype_raw = order.get("orderType", "")
        t_key = "buy" if otype_raw == "購入" else ("sell" if otype_raw == "賣出" else "")
        if not oid or not cid or not t_key:
            return True
        event_key = f"order:{cid}:{oid}"

        source = str(order.get("_source") or "orders")
        uid = str(order.get("userId") or "")
        total_amount = max(0, int(order.get("amount", 0)))
        remain = max(0, total_amount - int(order.get("done", 0)))
        price = order.get("unitPrice")

        # 跨來源配對去重（companyOrders 與 companyLog 若在短時間內命中同一筆下單，僅通知一次）
        # 以訂單 createdAt 時差（±15 秒內，與 SQLite 持久化配對窗口一致）挑選最接近的異來源候選，
        # 並於配對成功後一次性消耗，避免多筆同條件訂單交錯到達時錯配。
        now_ts = time.time()
        order_created_ms = _ejson_unix_ms(order.get("createdAt")) or int(now_ts * 1000)
        self._recent_order_fingerprints = [
            e for e in self._recent_order_fingerprints if (now_ts - e["ts"]) < 60.0
        ]
        matched_idx: int | None = None
        best_sort_key: tuple[int, float] | None = None
        for idx, e in enumerate(self._recent_order_fingerprints):
            if e.get("consumed"):
                continue
            if e["source"] == source:
                continue
            if (
                e["cid"] != cid
                or e["t_key"] != t_key
                or e["uid"] != uid
                or e["price"] != price
            ):
                continue
            created_diff_ms = abs(order_created_ms - int(e.get("created_ms") or 0))
            if created_diff_ms > 15_000:
                continue
            exact_match = (remain == e["remain"]) or (total_amount > 0 and total_amount == e["amount"])
            partial_fill_match = (
                (source == "orders" and e["source"] == "log" and remain <= e["amount"])
                or (source == "log" and e["source"] == "orders" and e["remain"] <= total_amount)
            )
            if exact_match or partial_fill_match:
                sort_key = (created_diff_ms, float(e.get("ts") or 0.0))
                if best_sort_key is None or sort_key < best_sort_key:
                    best_sort_key = sort_key
                    matched_idx = idx

        def _format_order_value(orig_qty: int, rem_qty: int, display_name: str) -> str:
            if orig_qty > rem_qty:
                prefix = "原釋出" if uid == "!system" else "原掛單"
                return f"`${fmt_num(price)}` × {prefix} `{fmt_num(orig_qty)}` 股（剩 `{fmt_num(rem_qty)}` 股｜{display_name}）"
            return f"`${fmt_num(price)}` × `{fmt_num(rem_qty)}` 股（{display_name}）"

        if matched_idx is not None:
            matched_entry = self._recent_order_fingerprints[matched_idx]
            # 一次性消耗此筆即時指紋，避免 60 秒內另一筆同條件的獨立訂單（例如瞬間成交的 log 單）被誤配對
            matched_entry["consumed"] = True
            partner_ids: list[str] = matched_entry.setdefault("partner_ids", [])
            if oid not in partner_ids:
                partner_ids.append(oid)
            # 若兩來源揭露了「原釋出／原掛單股數 > 盤口剩餘股數」（下單瞬間部分成交），
            # 原地更新已發送的卡片（或寫入合併股數給尚未送完的第一筆任務）
            merged_orig = max(int(matched_entry.get("amount") or 0), total_amount)
            merged_rem = min(int(matched_entry.get("remain") or 0), remain)
            if merged_orig > merged_rem:
                matched_entry["merged_qty"] = (merged_orig, merged_rem)
                sent_msgs = matched_entry.get("sent_messages") or []
                base_embed = matched_entry.get("embed")
                label_txt = matched_entry.get("label")
                uname_txt = matched_entry.get("uname")
                if sent_msgs and base_embed is not None and label_txt and uname_txt:
                    updated_embed = base_embed.copy()
                    updated_embed.set_field_at(
                        0,
                        name=label_txt,
                        value=_format_order_value(merged_orig, merged_rem, uname_txt),
                        inline=False,
                    )
                    for sent_msg in sent_msgs:
                        try:
                            await sent_msg.edit(embed=updated_embed)
                        except Exception:
                            pass
            # 僅在第一來源已完整送達時才補記第二來源送達狀態與水位；若第一來源仍在發送中，交由其完成後統一寫入
            if matched_entry.get("done"):
                primary_ek = str(matched_entry.get("event_key") or "")
                if primary_ek:
                    await self._run_db(self.store.record_order_source_link, 
                        event_key=event_key,
                        source=source,
                        company_id=cid,
                        order_type=t_key,
                        user_id=uid,
                        unit_price=price,
                        amount=total_amount,
                        remain=remain,
                        created_ms=order_created_ms,
                        matched_event_key=primary_ek,
                    )
                    await self._run_db(self.store.bind_order_source_pair, primary_ek, event_key)
                for ch_id in matched_entry.get("succeeded_channels") or []:
                    await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "delivered")
                for ch_id in matched_entry.get("permanent_channels") or []:
                    await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "permanent")
                # pending 由第一來源 event_key 持久化 payload 負責背景補發，不另建重複 pending
                if not matched_entry.get("had_transient_failure"):
                    try:
                        await self._run_db(self._record_log_watermark, 
                            cid,
                            "order",
                            doc_id=oid,
                            created_ms=order_created_ms,
                            advance_ms=not bool(order.get("_preserve_watermark")),
                        )
                    except Exception:
                        pass
                return not bool(matched_entry.get("had_transient_failure"))
            return True

        fp_entry: dict[str, Any] = {
            "event_key": event_key,
            "cid": cid,
            "t_key": t_key,
            "uid": uid,
            "price": price,
            "amount": total_amount,
            "remain": remain,
            "source": source,
            "ts": now_ts,
            "created_ms": order_created_ms,
            "sent_messages": [],
            "merged_qty": None,
            "embed": None,
            "label": None,
            "uname": None,
            "partner_ids": [],
            "consumed": False,
            "done": False,
            "had_transient_failure": False,
            "succeeded_channels": [],
            "permanent_channels": [],
            "pending_channels": [],
        }
        if event_key in self._in_flight_events:
            return True
        self._in_flight_events.add(event_key)
        self._recent_order_fingerprints.append(fp_entry)

        try:
            subs = [
                s
                for s in await self._run_db(self.store.list_all_order_alerts)
                if s.company_id == cid
                and s.watch_type in ("both", t_key)
                and oid not in set(s.seen_order_ids)
            ]
            if not subs:
                fp_entry["done"] = True
                return True

            # 優先從本地 SQLite 名冊 0ms 取得玩家名稱，查不到才以 1.2 秒超時向遠端補查
            raw_uname: str | None = None
            if uid and not is_special_account_id(uid):
                try:
                    raw_uname = await self._run_db(self.store.get_saved_user_name, uid)
                except Exception:
                    raw_uname = None
                if not raw_uname:
                    try:
                        uinfo = await asyncio.wait_for(self.api.get_user_info_http(uid), timeout=1.2)
                        raw_uname = (uinfo or {}).get("name")
                        if raw_uname:
                            await self._run_db(self.store.upsert_user, user_id=uid, name=raw_uname)
                    except Exception:
                        raw_uname = None
            uname = format_user_display(uid, raw_uname, fsc_member_ids=self.fsc_member_ids, user_roles_map=self.user_roles_map)
            cname = subs[0].company_name

            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            if t_key == "buy":
                label = "🟢 新增買單"
            elif uid == "!system":
                label = "🔴 新增賣單（🏢 公司釋股）"
            else:
                label = "🔴 新增賣單"
            is_catchup = bool(order.get("_catchup"))
            title_prefix = "[補發新單通知]" if is_catchup else "[即時新單通知]"

            # 若另一來源已在送出前完成配對，直接套用合併後的原股數／剩餘股數
            merged_qty = fp_entry.get("merged_qty")
            if merged_qty:
                init_orig, init_rem = merged_qty
            else:
                init_orig = max(total_amount, remain)
                init_rem = remain

            embed = discord.Embed(
                title=f"{title_prefix} {cname}",
                url=f"{BASE_URL}/company/detail/{cid}",
                color=discord.Color.green() if t_key == "buy" else discord.Color.red(),
            )
            embed.add_field(
                name=label,
                value=_format_order_value(init_orig, init_rem, uname),
                inline=False,
            )
            _set_timed_footer(embed, f"Company ID: {cid}")

            fp_entry["embed"] = embed
            fp_entry["label"] = label
            fp_entry["uname"] = uname

            # 持久化一次性 1 對 1 跨來源掛單配對：重連補發時原子認領尚未配對的異來源紀錄並繼承其送達狀態，
            # 確保同一用戶在同分鐘內以相同價格掛出多筆同方向單時，第二筆補發不會被第一筆的紀錄誤跳過。
            already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, event_key)
            claimed_partner_key: str | None = None
            if is_catchup:
                claimed_partner_key = await self._run_db(self.store.claim_cross_source_order_link, 
                    event_key=event_key,
                    source=source,
                    company_id=cid,
                    order_type=t_key,
                    user_id=uid,
                    unit_price=price,
                    amount=total_amount,
                    remain=remain,
                    created_ms=order_created_ms,
                )
                if claimed_partner_key:
                    partner_done_chs = await self._run_db(self.store.get_delivered_channel_ids, claimed_partner_key)
                    for ch_id in partner_done_chs:
                        await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "delivered")
                    already_done_chs = already_done_chs | partner_done_chs
            sent_msgs: list[discord.Message] = []
            succeeded_chs: list[int] = []
            permanent_chs: list[int] = []
            pending_chs: list[int] = []
            had_transient_failure = False

            for ch_id, ch_subs in by_channel.items():
                if ch_id in already_done_chs:
                    succeeded_chs.append(ch_id)
                    continue
                mentions = format_mentions([s.user_id for s in ch_subs])
                msg_obj, send_status = await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(embed, mentions),
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(users=True),
                    recipient_user_ids=[s.user_id for s in ch_subs],
                )
                if send_status == "ok" and msg_obj is not None:
                    sent_msgs.append(msg_obj)
                    succeeded_chs.append(ch_id)
                elif send_status == "permanent":
                    permanent_chs.append(ch_id)
                    log.warning("即時新單通知頻道 %s 無法存取（已刪除或無權限，略過重試）(%s)", ch_id, cid)
                else:
                    had_transient_failure = True
                    pending_chs.append(ch_id)

            fp_entry["sent_messages"] = sent_msgs
            fp_entry["succeeded_channels"] = succeeded_chs
            fp_entry["permanent_channels"] = permanent_chs
            fp_entry["pending_channels"] = pending_chs
            fp_entry["had_transient_failure"] = had_transient_failure
            fp_entry["done"] = True

            # 持久化此筆掛單來源紀錄（若重連補發時已認領對方則記錄綁定關係）
            await self._run_db(self.store.record_order_source_link, 
                event_key=event_key,
                source=source,
                company_id=cid,
                order_type=t_key,
                user_id=uid,
                unit_price=price,
                amount=total_amount,
                remain=remain,
                created_ms=order_created_ms,
                matched_event_key=claimed_partner_key,
            )

            # 同步送達狀態與配對綁定至發送期間配對進來的跨來源 ID
            for p_oid in list(fp_entry.get("partner_ids") or []):
                p_key = f"order:{cid}:{p_oid}"
                await self._run_db(self.store.bind_order_source_pair, event_key, p_key)
                for ch_id in succeeded_chs:
                    await self._run_db(self.store.mark_notification_delivery, p_key, ch_id, "delivered")
                for ch_id in permanent_chs:
                    await self._run_db(self.store.mark_notification_delivery, p_key, ch_id, "permanent")
                # pending 由主事件 event_key 持久化 payload 負責背景補發，避免重複排入兩筆 pending

            # 若另一來源恰好在 channel.send 進行期間完成配對，補做一次原地更新
            late_merged = fp_entry.get("merged_qty")
            if late_merged and late_merged != (init_orig, init_rem) and sent_msgs:
                l_orig, l_rem = late_merged
                if l_orig > l_rem:
                    updated_embed = embed.copy()
                    updated_embed.set_field_at(
                        0,
                        name=label,
                        value=_format_order_value(l_orig, l_rem, uname),
                        inline=False,
                    )
                    for sent_msg in sent_msgs:
                        try:
                            await sent_msg.edit(embed=updated_embed)
                        except Exception:
                            pass

            # 僅在無暫時性發送失敗時才標記已送達與推進補發水位，避免暫時異常導致通知永久遺失
            if not had_transient_failure:
                current_ids = [
                    str(o["_id"])
                    for o in self.realtime.docs["orders"].values()
                    if o.get("companyId") == cid and o.get("_id")
                ]
                for done_oid in [oid] + list(fp_entry.get("partner_ids") or []):
                    if done_oid not in current_ids:
                        current_ids.append(done_oid)
                    await self._run_db(self._record_log_watermark, 
                        cid,
                        "order",
                        doc_id=done_oid,
                        created_ms=_ejson_unix_ms(order.get("createdAt")) or int(time.time() * 1000),
                        advance_ms=not bool(order.get("_preserve_watermark")),
                    )
                await self._run_db(self.store.update_order_alert_seen, cid, current_ids)
                return True
            log.warning("即時新單 %s (%s) 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", oid, cid)
            return False
        except Exception as exc:
            log.warning("處理即時新買賣單事件失敗 (%s): %s", cid, exc)
            return False
        finally:
            self._in_flight_events.discard(event_key)

    # ---------- 即時長連線回呼 3：新創計畫推播與到期結果排程 ----------
    def _load_tracked_foundations(self) -> dict[str, dict]:
        raw = self.store.get_meta("tracked_foundations")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_tracked_foundations(self, tracked: dict[str, dict]) -> None:
        try:
            self.store.set_meta("tracked_foundations", json.dumps(tracked, ensure_ascii=False))
        except Exception as exc:
            log.debug("儲存 tracked_foundations 失敗: %s", exc)

    def _persist_tracked_foundation(self, foundation: dict) -> tuple[str, int, dict] | None:
        """解析並持久化追蹤中的新創到期紀錄（純同步，供 _run_db 呼叫）。"""
        fid = str(foundation.get("_id") or "").strip()
        if not fid:
            return None
        created_sec = _ejson_unix_sec(foundation.get("createdAt"))
        if not created_sec:
            raw_end = foundation.get("end_ts")
            end_ts = int(raw_end) if raw_end else None
        else:
            end_ts = int(created_sec) + FOUNDATION_EXPIRE_SECONDS
        if not end_ts:
            return None

        record = {
            "_id": fid,
            "companyName": foundation.get("companyName") or fid,
            "founder": str(foundation.get("founder") or ""),
            "picture": foundation.get("pictureSmall") or foundation.get("pictureBig") or "",
            "created_ts": int(created_sec) if created_sec else (end_ts - FOUNDATION_EXPIRE_SECONDS),
            "end_ts": end_ts,
        }
        with self._get_meta_json_lock():
            tracked = self._load_tracked_foundations()
            tracked[fid] = record
            self._save_tracked_foundations(tracked)
        return fid, end_ts, record

    def _prune_expired_tracked_foundations(self, now_ts: float) -> list[dict]:
        """在鎖內原子清理超過 24 小時的過期新創紀錄並回傳仍有效的追蹤清單。"""
        with self._get_meta_json_lock():
            tracked = self._load_tracked_foundations()
            pruned = False
            active: list[dict] = []
            for fid, info in list(tracked.items()):
                end_ts = int(info.get("end_ts") or 0)
                if not end_ts or (now_ts - end_ts) > 86400:
                    tracked.pop(fid, None)
                    pruned = True
                else:
                    active.append(dict(info))
            if pruned:
                self._save_tracked_foundations(tracked)
            return active

    def _remove_tracked_foundation(self, fid: str) -> bool:
        """在鎖內原子移除單筆已結算的新創追蹤紀錄，避免覆蓋同時新增的其他新創。"""
        with self._get_meta_json_lock():
            tracked = self._load_tracked_foundations()
            if fid not in tracked:
                return False
            tracked.pop(fid, None)
            self._save_tracked_foundations(tracked)
            return True

    def _ensure_foundation_end_task(self, fid: str, end_ts: int, record: dict) -> int:
        existing = self._foundation_end_tasks.get(fid)
        if existing and not existing.done():
            return end_ts
        self._foundation_end_tasks[fid] = asyncio.create_task(
            self._wait_and_check_foundation_result(fid, record)
        )
        return end_ts

    def schedule_foundation_end_check(self, foundation: dict) -> int | None:
        """依據新創發起時間（createdAt + 12 小時）排定到期結果檢查任務。"""
        persisted = self._persist_tracked_foundation(foundation)
        if not persisted:
            return None
        fid, end_ts, record = persisted
        return self._ensure_foundation_end_task(fid, end_ts, record)

    async def schedule_foundation_end_check_async(self, foundation: dict) -> int | None:
        """非同步版本：先於背景執行緒持久化追蹤紀錄，再於事件迴圈建立到期檢查任務。"""
        persisted = await self._run_db(self._persist_tracked_foundation, foundation)
        if not persisted:
            return None
        fid, end_ts, record = persisted
        return self._ensure_foundation_end_task(fid, end_ts, record)

    async def _bootstrap_foundation_schedules(self) -> None:
        """啟動時恢復未結算的新創到期排程，並掃描盤面現有進行中的新創計畫。"""
        await self.wait_until_ready()
        try:
            now = time.time()
            # 1) 恢復 SQLite 裡先前已追蹤但尚未結算的新創（鎖內原子清理超過 24 小時的過期舊紀錄）
            active_infos = await self._run_db(self._prune_expired_tracked_foundations, now)
            for info in active_infos:
                await self.schedule_foundation_end_check_async(info)

            # 2) 主動抓取一次盤面目前進行中的新創並排入到期檢查，同時補發斷線期間剛發起且未通知的新創
            items = await self.api.get_foundation_list(keyword="", offset=0, use_cache=False)
            foundation_subs = await self._run_db(self.store.list_all_foundation_alerts)
            for f in items:
                await self.schedule_foundation_end_check_async(f)
                fid = str(f.get("_id") or "")
                if fid and foundation_subs:
                    if any(fid not in set(s.seen_foundation_ids) for s in foundation_subs):
                        catchup_doc = dict(f)
                        catchup_doc["_catchup"] = True
                        await self._on_realtime_foundation_added(catchup_doc)
            if items:
                log.info("已為盤面 %d 筆進行中新創計畫排定到期結果檢查。", len(items))
        except Exception as exc:
            log.warning("初始化新創到期排程失敗: %s", exc)

    async def _wait_and_check_foundation_result(self, fid: str, info: dict) -> None:
        """休眠至新創結束時間（+20 秒緩衝），檢查是否成功上市並通知訂閱者與補查公司快取。"""
        try:
            end_ts = int(info.get("end_ts") or 0)
            target_ts = float(end_ts) + 20.0
            while not self.is_closed():
                rem = target_ts - time.time()
                if rem <= 0:
                    break
                await asyncio.sleep(min(rem, 1800.0))
            if self.is_closed():
                return

            cname = str(info.get("companyName") or fid)
            founder_uid = str(info.get("founder") or "")
            picture = str(info.get("picture") or "")

            # 最多檢查 4 次（間隔 90 秒），避免官方結算排程略有延遲時誤判
            company: dict | None = None
            still_in_foundation = False
            for attempt in range(4):
                try:
                    company = await self.api.get_company_detail(fid, use_cache=False)
                except Exception as exc:
                    log.debug("檢查新創 %s 上市狀態失敗 (第 %d 次): %s", fid, attempt + 1, exc)
                    company = None

                if company and str(company.get("_id") or "") == fid:
                    break

                # 尚未出現在 companies，確認是否仍滯留在 foundations 等待官方結算
                try:
                    active_foundations = await self.api.get_foundation_list(keyword="", offset=0, use_cache=False)
                    still_in_foundation = any(str(f.get("_id") or "") == fid for f in active_foundations)
                except Exception:
                    still_in_foundation = False

                if not still_in_foundation:
                    break
                if attempt < 3:
                    await asyncio.sleep(90.0)

            succeeded = bool(company and str(company.get("_id") or "") == fid)

            # 若新創成功上市：立即寫入新股並觸發一次完整公司選單快取補查
            if succeeded and company:
                await self._run_db(self._upsert_company_in_catalog, company)
                try:
                    await self._refresh_company_catalog_once()
                except Exception as c_exc:
                    log.warning("新創成功後補查公司選單快取失敗: %s", c_exc)
                log.info("新創計畫 %s (%s) 已成功上市，完成公司選單快取補查。", cname, fid)
            elif still_in_foundation:
                # 多次重試後仍在盤面，不誤發失敗通知
                log.info("新創計畫 %s (%s) 到期後仍在盤面等待官方結算，本次略過判定。", cname, fid)
                return
            else:
                log.info("新創計畫 %s (%s) 未成立（募資不足或已撤回）。", cname, fid)

            # 通知所有訂閱新創的頻道與用戶（@mention）
            subs = await self._run_db(self.store.list_all_foundation_alerts)
            if subs:
                founder_name = "未知"
                if founder_uid:
                    try:
                        uinfo = await self.api.get_user_info_http(founder_uid)
                        founder_name = (uinfo or {}).get("name") or founder_uid[:8]
                    except Exception:
                        founder_name = founder_uid[:8]

                if succeeded and company:
                    cname_final = company.get("companyName") or cname
                    init_price = company.get("lastPrice") or company.get("listPrice")
                    total_release = company.get("totalRelease")
                    capital = company.get("capital")
                    embed = discord.Embed(
                        title=f"🎉 [新創成功上市] {cname_final}",
                        url=f"{BASE_URL}/company/detail/{fid}",
                        description="新創計畫已成功通過募資並正式上市！系統已同步更新 `/stock` 下拉選單快取。",
                        color=discord.Color.green(),
                    )
                    thumb_url = company.get("pictureSmall") or company.get("pictureBig") or picture
                    if thumb_url:
                        embed.set_thumbnail(url=thumb_url)
                    embed.add_field(name="創立人", value=founder_name, inline=True)
                    embed.add_field(name="初始股價", value=f"`${fmt_num(init_price)}`", inline=True)
                    embed.add_field(name="初始釋股", value=f"`{fmt_num(total_release)}` 股", inline=True)
                    embed.add_field(name="公司資本額", value=f"`${fmt_num(capital)}`", inline=True)
                    _set_timed_footer(embed, f"Company ID: {fid}｜現在可直接用 /stock 查詢")
                else:
                    embed = discord.Embed(
                        title=f"❌ [新創失敗] {cname}",
                        description="此新創計畫已達 12 小時截止時間，因投資人數未達門檻或已撤回而未能成立。",
                        color=discord.Color.red(),
                    )
                    if picture:
                        embed.set_thumbnail(url=picture)
                    embed.add_field(name="創立人", value=founder_name, inline=True)
                    embed.add_field(name="原定截止時間", value=f"<t:{end_ts}:d> <t:{end_ts}:T>", inline=True)
                    _set_timed_footer(embed, f"Foundation ID: {fid}")

                by_channel: dict[int, list] = defaultdict(list)
                for s in subs:
                    by_channel[s.channel_id].append(s)

                result_tag = "success" if company else "failed"
                result_event_key = f"foundation:result:{fid}:{result_tag}"
                for ch_id, ch_subs in by_channel.items():
                    mentions = format_mentions([s.user_id for s in ch_subs])
                    _, send_status = await self._deliver_to_channel(
                        result_event_key,
                        ch_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=discord.AllowedMentions(users=True),
                        recipient_user_ids=[s.user_id for s in ch_subs],
                    )
                    if send_status == "permanent":
                        log.warning("新創結果通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, fid)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("新創到期結果檢查任務異常 (%s): %s", fid, exc)
        finally:
            self._foundation_end_tasks.pop(fid, None)
            await self._run_db(self._remove_tracked_foundation, fid)

    async def _on_realtime_foundation_added(self, foundation: dict) -> None:
        fid = str(foundation.get("_id") or "")
        if not fid:
            return

        # 無論目前是否有訂閱者，皆排定 12 小時到期結果檢查（成功時自動補查新股快取）
        end_ts = await self.schedule_foundation_end_check_async(foundation)

        try:
            subs = [
                s
                for s in await self._run_db(self.store.list_all_foundation_alerts)
                if fid not in set(s.seen_foundation_ids)
            ]
            if not subs:
                return

            f_uid = str(foundation.get("founder") or "")
            uinfo = await self.api.get_user_info_http(f_uid) if f_uid else None
            founder_name = (uinfo or {}).get("name") or (f_uid[:8] if f_uid else "未知")
            if (uinfo or {}).get("name") and f_uid:
                await self._run_db(self.store.upsert_user, user_id=f_uid, name=founder_name)

            cname = foundation.get("companyName") or fid
            invest_list = foundation.get("invest") or []
            total_invest = sum(int(i.get("amount") or 0) for i in invest_list)
            tags = ", ".join(foundation.get("tags") or []) or "無"
            desc = (foundation.get("description") or "").strip()
            if len(desc) > 200:
                desc = desc[:197] + "…"
            created_sec = _ejson_unix_sec(foundation.get("createdAt"))
            created_txt = f"<t:{created_sec}:d> <t:{created_sec}:T>（<t:{created_sec}:R>）" if created_sec else "剛剛"

            found_prefix = "🌱 [補發新創通知]" if foundation.get("_catchup") else "🌱 [即時新創通知]"
            embed = discord.Embed(
                title=f"{found_prefix} {cname}",
                url=f"{BASE_URL}/foundation/view/{fid}",
                description=desc or "無簡介",
                color=discord.Color.brand_green(),
            )
            thumb_url = foundation.get("pictureSmall") or foundation.get("pictureBig")
            if thumb_url:
                embed.set_thumbnail(url=thumb_url)
            embed.add_field(name="創立人", value=founder_name, inline=True)
            embed.add_field(name="投資人數", value=f"`{len(invest_list)}` 人", inline=True)
            embed.add_field(name="目前募資金額", value=f"`${fmt_num(total_invest)}`", inline=True)
            embed.add_field(name="標籤", value=truncate_label(tags, 200), inline=False)
            embed.add_field(name="發起時間", value=created_txt, inline=True)
            if end_ts:
                embed.add_field(name="預計截止（12 小時）", value=f"<t:{end_ts}:d> <t:{end_ts}:T>（<t:{end_ts}:R>）", inline=True)
            moegirl_txt = _moegirl_search_link(cname)
            if moegirl_txt:
                embed.add_field(name="📚 外部百科", value=moegirl_txt, inline=False)
            _set_timed_footer(embed, f"Foundation ID: {fid}")

            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            f_event_key = f"foundation:{fid}"
            if f_event_key in self._in_flight_events:
                return
            self._in_flight_events.add(f_event_key)
            try:
                already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, f_event_key)
                had_transient_failure = False
                for ch_id, ch_subs in by_channel.items():
                    if ch_id in already_done_chs:
                        continue
                    mentions = format_mentions([s.user_id for s in ch_subs])
                    _, send_status = await self._deliver_to_channel(
                        f_event_key,
                        ch_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=discord.AllowedMentions(users=True),
                        recipient_user_ids=[s.user_id for s in ch_subs],
                    )
                    if send_status == "permanent":
                        log.warning("即時新創通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, fid)
                    elif send_status == "transient":
                        had_transient_failure = True

                if not had_transient_failure:
                    current_ids = [str(k) for k in self.realtime.docs["foundations"].keys()]
                    if fid not in current_ids:
                        current_ids.append(fid)
                    await self._run_db(self.store.update_all_foundation_seen, current_ids)
                else:
                    log.warning("即時新創 %s 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", fid)
            finally:
                self._in_flight_events.discard(f_event_key)
        except Exception as exc:
            log.warning("處理即時新創事件失敗 (%s): %s", fid, exc)


    # ---------- 即時長連線回呼 4：即時成交交易追蹤 ----------
    async def _on_realtime_trade_added(self, trade_log: dict) -> bool:
        cid = str(trade_log.get("companyId") or "")
        if not cid:
            return True
        trade_id = str(trade_log.get("_id") or "")
        event_key = f"trade:{cid}:{trade_id}" if trade_id else ""
        if trade_id:
            wm_entry = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
            if (
                trade_id in set(str(x) for x in (wm_entry.get("seen_ids") or []))
                and not (await self._run_db(self.store.has_pending_delivery, event_key))
            ):
                return True
        if event_key and event_key in self._in_flight_events:
            return True
        if event_key:
            self._in_flight_events.add(event_key)
        try:
            data = trade_log.get("data") or {}
            price = int(data.get("price") or 0)
            amount = int(data.get("amount") or 0)
            total_money = price * amount
            if price <= 0 or amount <= 0:
                return True

            subs = [
                s
                for s in await self._run_db(self.store.list_all_trade_alerts)
                if s.company_id == cid and total_money >= s.min_total
            ]
            if not subs:
                return True

            uids = trade_log.get("userId") or []
            buyer_uid = str(uids[0]) if len(uids) >= 1 and uids[0] else ""
            seller_uid = str(uids[1]) if len(uids) >= 2 and uids[1] else ""

            lookup_uids = [u for u in (buyer_uid, seller_uid) if u and not u.startswith("!")]
            name_map: dict[str, str] = {}
            if lookup_uids:
                infos = await asyncio.gather(*(self.api.get_user_info_http(u) for u in lookup_uids))
                for u, info in zip(lookup_uids, infos):
                    uname = (info or {}).get("name")
                    name_map[u] = uname or u[:8]
                    if uname:
                        await self._run_db(self.store.upsert_user, user_id=u, name=uname)

            buyer_name = format_user_display(
                buyer_uid,
                name_map.get(buyer_uid),
                fsc_member_ids=self.fsc_member_ids,
                user_roles_map=self.user_roles_map,
            )
            if not seller_uid:
                seller_name = "🏢 公司釋股"
            else:
                seller_name = format_user_display(
                    seller_uid,
                    name_map.get(seller_uid),
                    fsc_member_ids=self.fsc_member_ids,
                    user_roles_map=self.user_roles_map,
                )
            cname = subs[0].company_name
            created_sec = _ejson_unix_sec(trade_log.get("createdAt"))
            time_txt = f"<t:{created_sec}:T>" if created_sec else "剛剛"

            trade_prefix = "🤝 [補發成交]" if trade_log.get("_catchup") else "🤝 [即時成交]"
            embed = discord.Embed(
                title=f"{trade_prefix} {cname}",
                url=f"{BASE_URL}/company/detail/{cid}",
                color=discord.Color.gold(),
            )
            embed.add_field(name="成交單價", value=f"`${fmt_num(price)}`", inline=True)
            embed.add_field(name="成交股數", value=f"`{fmt_num(amount)}` 股", inline=True)
            embed.add_field(name="成交總額", value=f"**`${fmt_num(total_money)}`**", inline=True)
            embed.add_field(name="買方", value=buyer_name, inline=True)
            embed.add_field(name="賣方", value=seller_name, inline=True)
            embed.add_field(name="成交時間", value=time_txt, inline=True)
            _set_timed_footer(embed, f"Company ID: {cid}")

            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            already_done_chs = (await self._run_db(self.store.get_delivered_channel_ids, event_key)) if event_key else set()
            had_transient_failure = False
            for ch_id, ch_subs in by_channel.items():
                if ch_id in already_done_chs:
                    continue
                mentions = format_mentions([s.user_id for s in ch_subs])
                _, send_status = await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(embed, mentions),
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(users=True),
                    recipient_user_ids=[s.user_id for s in ch_subs],
                )
                if send_status == "permanent":
                    log.warning("即時成交通知頻道 %s 無法存取（已刪除或無權限，略過重試）(%s)", ch_id, cid)
                elif send_status == "transient":
                    had_transient_failure = True

            if not had_transient_failure:
                await self._run_db(self._record_log_watermark, 
                    cid,
                    "trade",
                    doc_id=trade_id or None,
                    created_ms=_ejson_unix_ms(trade_log.get("createdAt")) or int(time.time() * 1000),
                    advance_ms=not bool(trade_log.get("_preserve_watermark")),
                )
                return True
            log.warning("即時成交 %s (%s) 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", trade_id or "-", cid)
            return False
        except Exception as exc:
            log.warning("處理即時成交事件失敗 (%s): %s", cid, exc)
            return False
        finally:
            if event_key:
                self._in_flight_events.discard(event_key)


    # ---------- 即時長連線回呼 5：系統市場事件（股價更新／高價釋股／低量釋股） ----------
    async def _dispatch_market_event_notice(
        self,
        event_type: str,
        trigger_kind: str,  # 'triggered' | 'window_start'
        begin_sec: int | None,
        end_sec: int | None,
        snapshot: dict,
        lead_minutes: int | None = None,
        is_catchup: bool = False,
    ) -> None:
        subs = [
            s
            for s in await self._run_db(self.store.list_all_market_event_alerts, event_type=event_type)
            if s.notify_mode in ("both", trigger_kind)
            and (trigger_kind != "window_start" or lead_minutes is None or s.lead_minutes == lead_minutes)
        ]
        if not subs:
            return

        meta = MARKET_EVENT_META[event_type]
        ev_label = str(meta["label"])
        thresh_key = meta["threshold_key"]
        thresh_label = meta["threshold_label"]
        thresh_val = snapshot.get(thresh_key) if thresh_key else None

        window_txt = (
            f"<t:{begin_sec}:d> <t:{begin_sec}:T> ～ <t:{end_sec}:d> <t:{end_sec}:T>"
            if (begin_sec and end_sec)
            else "待官方更新"
        )

        if trigger_kind == "triggered":
            trig_prefix = "✅ [補發系統事件]" if is_catchup else "✅ [系統事件觸發]"
            trig_desc = (
                "系統於機器人斷線／重啟期間已完成本次結算／釋股作業，以下為最新一輪隨機區間。"
                if is_catchup
                else "官方剛剛完成本次結算／釋股作業，並已更新下一輪隨機區間。"
            )
            embed = discord.Embed(
                title=f"{trig_prefix} {ev_label}已執行",
                url=BASE_URL,
                description=trig_desc,
                color=discord.Color.green(),
            )
            embed.add_field(
                name="下一輪預計區間",
                value=f"{window_txt}" + (f"\n距離開始：<t:{begin_sec}:R>" if begin_sec else ""),
                inline=False,
            )
        elif lead_minutes and lead_minutes > 0:
            embed = discord.Embed(
                title=f"⏰ [提早 {lead_minutes} 分鐘預警] {ev_label}區間即將開始",
                url=BASE_URL,
                description=f"距離進入隨機觸發區間還有 **{lead_minutes} 分鐘**，可提前準備掛單或留意盤面。",
                color=discord.Color.orange(),
            )
            embed.add_field(
                name="即將開始的區間",
                value=f"{window_txt}" + (f"\n距離開始：<t:{begin_sec}:R>" if begin_sec else ""),
                inline=False,
            )
        else:
            embed = discord.Embed(
                title=f"🔔 [進入區間提醒] {ev_label}區間已開始",
                url=BASE_URL,
                description="目前已進入隨機觸發區間，系統將於本區間內隨時執行，請留意盤面與掛單。",
                color=discord.Color.gold(),
            )
            embed.add_field(
                name="本次預計區間",
                value=f"{window_txt}" + (f"\n區間截止：<t:{end_sec}:R>" if end_sec else ""),
                inline=False,
            )

        if thresh_label and thresh_val is not None:
            embed.add_field(name=str(thresh_label), value=f"`${fmt_num(thresh_val)}`", inline=True)
        _set_timed_footer(embed, "可使用 /market_events 查看全部系統區間與門檻")

        by_channel: dict[int, list] = defaultdict(list)
        for s in subs:
            by_channel[s.channel_id].append(s)

        mkt_event_key = f"market:{event_type}:{trigger_kind}:{begin_sec or 0}:{lead_minutes or 0}"
        already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, mkt_event_key)
        for ch_id, ch_subs in by_channel.items():
            if ch_id in already_done_chs:
                continue
            mentions = format_mentions([s.user_id for s in ch_subs])
            _, send_status = await self._deliver_to_channel(
                mkt_event_key,
                ch_id,
                content=_build_push_content(embed, mentions),
                embed=embed,
                allowed_mentions=discord.AllowedMentions(users=True),
                recipient_user_ids=[s.user_id for s in ch_subs],
            )
            if send_status == "permanent":
                log.warning("系統市場事件通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, event_type)

    def _get_market_window_leads(self, event_type: str) -> set[int]:
        """查詢指定市場事件需要排程提早提醒的分鐘數集合（純同步，供 _run_db 呼叫）。"""
        return {
            s.lead_minutes
            for s in self.store.list_all_market_event_alerts(event_type=event_type)
            if s.notify_mode in ("both", "window_start")
        }

    def _install_market_window_reminder_tasks(
        self,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
        lead_set: set[int],
    ) -> None:
        """純事件迴圈排程安裝（不含任何 SQLite I/O）。"""
        for key in [k for k in list(self._market_window_tasks.keys()) if k[0] == event_type]:
            t = self._market_window_tasks.pop(key, None)
            if t and not t.done():
                t.cancel()
        if not begin_sec:
            return
        now = time.time()
        for lead_min in sorted(lead_set):
            wake_ts = float(begin_sec) - float(lead_min) * 60.0
            if wake_ts <= now:
                continue

            async def _runner(lm: int = lead_min, target_wake: float = wake_ts) -> None:
                try:
                    while not self.is_closed():
                        rem = target_wake - time.time()
                        if rem <= 0:
                            break
                        await asyncio.sleep(min(rem, 1800.0))
                    if self.is_closed():
                        return
                    snap = self.realtime.get_variables_snapshot()
                    meta = MARKET_EVENT_META[event_type]
                    cur_begin = _var_unix_sec(snap.get(meta["begin_key"])) or begin_sec
                    cur_end = _var_unix_sec(snap.get(meta["end_key"])) or end_sec
                    if cur_begin != begin_sec:
                        return
                    await self._dispatch_market_event_notice(
                        event_type=event_type,
                        trigger_kind="window_start",
                        begin_sec=cur_begin,
                        end_sec=cur_end,
                        snapshot=snap,
                        lead_minutes=lm,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("系統市場事件進入區間提醒失敗 (%s, -%dm): %s", event_type, lm, exc)
                finally:
                    self._market_window_tasks.pop((event_type, lm), None)

            self._market_window_tasks[(event_type, lead_min)] = asyncio.create_task(_runner())

    def _schedule_market_window_reminder(
        self,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
    ) -> None:
        lead_set = self._get_market_window_leads(event_type) if begin_sec else set()
        self._install_market_window_reminder_tasks(event_type, begin_sec, end_sec, lead_set)

    async def _schedule_market_window_reminder_async(
        self,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
    ) -> None:
        """非同步版本：先於背景執行緒查詢提早提醒設定，再於事件迴圈建立排程任務。"""
        lead_set = await self._run_db(self._get_market_window_leads, event_type) if begin_sec else set()
        self._install_market_window_reminder_tasks(event_type, begin_sec, end_sec, lead_set)

    def reschedule_market_window_reminders(self, event_types: list[str] | None = None) -> None:
        """訂閱或取消系統市場事件後，立即依目前快取的官方變數重整提早提醒排程。"""
        snap = self.realtime.get_variables_snapshot()
        if not snap:
            return
        for ev_key in (event_types or list(MARKET_EVENT_ORDER)):
            meta = MARKET_EVENT_META.get(ev_key)
            if not meta:
                continue
            b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
            e_sec = _var_unix_sec(snap.get(meta["end_key"]))
            self._schedule_market_window_reminder(ev_key, b_sec, e_sec)

    async def reschedule_market_window_reminders_async(self, event_types: list[str] | None = None) -> None:
        """非同步版本：於背景執行緒查詢設定後重整提早提醒排程。"""
        snap = self.realtime.get_variables_snapshot()
        if not snap:
            return
        for ev_key in (event_types or list(MARKET_EVENT_ORDER)):
            meta = MARKET_EVENT_META.get(ev_key)
            if not meta:
                continue
            b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
            e_sec = _var_unix_sec(snap.get(meta["end_key"]))
            await self._schedule_market_window_reminder_async(ev_key, b_sec, e_sec)

    async def _on_realtime_variable_changed(
        self,
        var_id: str,
        old_val: object,
        new_val: object,
        snapshot: dict,
    ) -> None:
        try:
            if var_id == "__ready__":
                saved_begins = await self._run_db(self._load_market_begins)
                pending_updates: dict[str, int] = {}
                now_sec = int(time.time())
                for ev_key, meta in MARKET_EVENT_META.items():
                    b_sec = _var_unix_sec(snapshot.get(meta["begin_key"]))
                    e_sec = _var_unix_sec(snapshot.get(meta["end_key"]))
                    prev_begin = saved_begins.get(ev_key)
                    if (
                        prev_begin
                        and b_sec
                        and b_sec > prev_begin
                        and (now_sec - prev_begin) <= (CATCHUP_MAX_AGE_SEC * 2)
                        and self._last_notified_market_begin.get(ev_key) != b_sec
                    ):
                        await self._dispatch_market_event_notice(
                            event_type=ev_key,
                            trigger_kind="triggered",
                            begin_sec=b_sec,
                            end_sec=e_sec,
                            snapshot=snapshot,
                            is_catchup=True,
                        )
                        self._last_notified_market_begin[ev_key] = b_sec
                    if b_sec and b_sec != prev_begin:
                        pending_updates[ev_key] = b_sec
                    await self._schedule_market_window_reminder_async(ev_key, b_sec, e_sec)
                if pending_updates:
                    await self._run_db(self._merge_market_begins, pending_updates)
                return

            ev_key = MARKET_BEGIN_KEY_TO_EVENT.get(var_id)
            if not ev_key:
                return

            meta = MARKET_EVENT_META[ev_key]
            new_begin = _var_unix_sec(new_val)
            if not new_begin:
                return

            # 稍等 1 秒讓同批更新的 End / Threshold 變數也同步到位
            await asyncio.sleep(1.0)
            latest_snap = self.realtime.get_variables_snapshot() or snapshot
            new_end = _var_unix_sec(latest_snap.get(meta["end_key"]))
            await self._schedule_market_window_reminder_async(ev_key, new_begin, new_end)

            if self._last_notified_market_begin.get(ev_key) == new_begin:
                return

            await self._dispatch_market_event_notice(
                event_type=ev_key,
                trigger_kind="triggered",
                begin_sec=new_begin,
                end_sec=new_end,
                snapshot=latest_snap,
            )
            self._last_notified_market_begin[ev_key] = new_begin
            await self._run_db(self._merge_market_begins, {ev_key: new_begin})
        except Exception as exc:
            log.warning("處理系統市場事件變動失敗 (%s): %s", var_id, exc)

bot = ACGNStockBot()

# 全域攔截所有互動元件（按鈕、下拉選單）：黑名單成員即使點擊他人觸發的訊息亦完全無法互動
_ORIG_VIEW_INTERACTION_CHECK = discord.ui.View.interaction_check


async def _global_view_interaction_check(
    self: discord.ui.View,
    interaction: discord.Interaction,
) -> bool:
    if interaction.user is not None and bot.is_blacklisted(interaction.user.id):
        if not await bot.is_bot_owner(interaction.user.id):
            if not interaction.response.is_done():
                try:
                    await interaction.response.send_message(
                        BLACKLIST_DENY_MESSAGE,
                        ephemeral=True,
                    )
                except discord.HTTPException:
                    pass
            return False
    return await _ORIG_VIEW_INTERACTION_CHECK(self, interaction)


discord.ui.View.interaction_check = _global_view_interaction_check  # type: ignore[method-assign]


# ==================== Autocomplete 下拉選單 ====================

def _score_saved_user_match(u: SavedUser, query: str, allow_fuzzy: bool = True) -> float:
    """
    計算名冊玩家與查詢詞的模糊比對分數（0 表示不符）：
    105: 精確 User ID
    100: 精確名稱或別稱
     90: 名稱或別稱前綴符合
     80: 名稱、別稱或 ID 包含關鍵字
     75: 空白分詞全部命中名稱＋別稱
     62: 跳字順序匹配（長度 >= 2）
     33~60: SequenceMatcher 編輯相似度（容錯錯字／漏字）
    """
    q = query.strip().lower()
    if not q:
        return 1.0
    uid_l = (u.user_id or "").lower()
    name_l = (u.name or "").lower()
    alias_l = (u.alias or "").lower()

    if q == uid_l:
        return 105.0
    if q == name_l or (alias_l and q == alias_l):
        return 100.0
    if name_l.startswith(q) or (alias_l and alias_l.startswith(q)):
        return 90.0
    if q in name_l or (alias_l and q in alias_l) or q in uid_l:
        return 80.0

    tokens = [t for t in q.split() if t]
    combined = f"{name_l} {alias_l}".strip()
    if len(tokens) > 1 and all(t in combined for t in tokens):
        return 75.0

    if not allow_fuzzy:
        return 0.0

    compact_q = "".join(tokens)
    if len(compact_q) >= 2:
        if _is_subsequence(compact_q, name_l) or (alias_l and _is_subsequence(compact_q, alias_l)):
            return 62.0

    best_ratio = 0.0
    if name_l and abs(len(name_l) - len(q)) <= max(6, len(q)):
        best_ratio = difflib.SequenceMatcher(None, q, name_l).ratio()
    if alias_l and abs(len(alias_l) - len(q)) <= max(6, len(q)):
        r_alias = difflib.SequenceMatcher(None, q, alias_l).ratio()
        if r_alias > best_ratio:
            best_ratio = r_alias
    if best_ratio >= 0.55:
        return round(best_ratio * 60.0, 2)
    return 0.0


def search_saved_users_fuzzy(
    users: list[SavedUser],
    query: str,
    limit: int = 25,
    allow_fuzzy: bool = True,
) -> list[SavedUser]:
    """對本地名冊玩家執行模糊搜尋（依分數、釘選、財富排名排序）。"""
    q = query.strip()
    if not q:
        return users[:limit]
    scored: list[tuple[float, int, int, float, SavedUser]] = []
    for u in users:
        sc = _score_saved_user_match(u, q, allow_fuzzy=allow_fuzzy)
        if sc > 0:
            scored.append(
                (
                    sc,
                    1 if u.pinned else 0,
                    -(u.rank_pos if u.rank_pos is not None else 999999),
                    float(u.updated_at or 0.0),
                    u,
                )
            )
    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
    return [item[4] for item in scored[:limit]]


async def company_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """
    公司下拉選單（零等待記憶體模糊搜尋版）：
    - 直接從已持久化載入的記憶體快取即時模糊比對（支援公司名稱、標籤 Tags、多詞、跳字與錯字容錯），回應時間 < 5ms
    - 僅當快取已滿 60 家且本地完全無符合結果時，才以 1.2 秒超時向遠端補查，徹底消除手機端轉圈與載入失敗
    """
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        q = current.strip()
        catalog = bot.company_catalog
        candidates: list[dict] = []

        if q:
            candidates = search_museum_companies_fuzzy(catalog, q, limit=25)
            # 只有當市場公司數 >= 60（快取未涵蓋全市場）且本地查無結果時才發遠端搜尋
            if not candidates and len(catalog) >= 60:
                try:
                    candidates = await asyncio.wait_for(
                        bot.api.search_companies(q, match_type="fuzzy", use_cache=True),
                        timeout=1.2,
                    )
                except Exception as exc:
                    log.debug("company_autocomplete 遠端補查略過 (%s): %s", q, exc)
        else:
            candidates = catalog[:25]

        choices: list[app_commands.Choice[str]] = []
        for c in candidates[:25]:
            cid = str(c.get("_id") or "").strip()
            if not cid:
                continue
            name = str(c.get("companyName") or cid).strip() or cid
            price = c.get("lastPrice")
            label = truncate_label(f"{name}（最後價 ${fmt_num(price)}）")
            choices.append(app_commands.Choice(name=label, value=cid[:100]))
        return choices
    except Exception as exc:
        log.warning("company_autocomplete 發生例外: %s", exc)
        return []


async def user_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        q = current.strip()
        if not q:
            users = await bot._run_db(bot.store.search_users, "", limit=25, discord_user_id=interaction.user.id)
        else:
            all_users = await bot._run_db(bot.store.search_users, "", limit=5000, discord_user_id=interaction.user.id)
            users = search_saved_users_fuzzy(
                all_users, q, limit=25, allow_fuzzy=(len(all_users) <= 3000)
            )
        choices: list[app_commands.Choice[str]] = []
        for u in users:
            uid = (u.user_id or "").strip()
            if not uid:
                continue
            pin = "★ " if u.pinned else ""
            rank_part = f"#{u.rank_pos} " if u.rank_pos is not None else ""
            alias_part = f" [{u.alias}]" if u.alias else ""
            disp_name = format_user_display(
                uid, u.name, roles=u.roles, fsc_member_ids=bot.fsc_member_ids, user_roles_map=bot.user_roles_map
            )
            label = truncate_label(f"{pin}{rank_part}{disp_name}{alias_part} ({uid[:6]})")
            choices.append(app_commands.Choice(name=label, value=uid[:100]))

        # 若使用者輸入原始 ACGN User ID 或個人頁網址且尚未出現在選單中，補上「直接使用 ID」選項（避免手機端顯示無選項）
        if q:
            norm_uid = _normalize_user_id_input(q)
            existing_vals = {c.value for c in choices}
            is_from_url = norm_uid != q
            looks_like_id = bool(re.fullmatch(r"[A-Za-z0-9_-]{8,32}", norm_uid))
            if norm_uid and norm_uid not in existing_vals and (is_from_url or looks_like_id):
                direct_choice = app_commands.Choice(
                    name=truncate_label(f"🆔 直接使用 ID：{norm_uid}"),
                    value=norm_uid[:100],
                )
                if not choices:
                    choices.append(direct_choice)
                elif len(choices) < 25:
                    choices.append(direct_choice)
                else:
                    choices[-1] = direct_choice
        return choices
    except Exception as exc:
        log.warning("user_autocomplete 發生例外: %s", exc)
        return []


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
        rounds = bot.museum_rounds
        if not rounds:
            try:
                rounds = await asyncio.wait_for(bot.api.get_museum_rounds(use_cache=True), timeout=1.5)
                bot.museum_rounds = rounds
            except Exception:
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


# ==================== Slash Commands ====================

@bot.tree.command(
    name="stock",
    description="整合查詢公司股價、本益比、即時買賣單、股東排行、角色簡介與經理人競選",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    company="從下拉選單選取公司（支援模糊搜尋名稱／標籤／跳字／錯字容錯、ID 或貼上網址）",
    vip_level="選填：手動指定模擬 VIP 等級（0~5，預設 0）；個人持股請點卡片下方「🔒 我的持股」私密查看",
)
@app_commands.autocomplete(company=company_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_stock(
    interaction: discord.Interaction,
    company: str,
    vip_level: app_commands.Range[int, 0, 5] | None = None,
) -> None:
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


BIND_VERIFY_TTL_SEC = 600.0
BIND_VERIFY_COOLDOWN_SEC = 10.0
_BIND_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _generate_bind_verify_code() -> str:
    """產生 6 碼高可讀性隨機驗證碼（排除 0/O/1/I）。"""
    token = "".join(secrets.choice(_BIND_CODE_ALPHABET) for _ in range(6))
    return f"ACGN-{token}"


async def _resolve_acgn_account_name(candidate_id: str) -> str | None:
    """透過 HTTP /userInfo 與 DDP accountInfo 雙軌驗證 ACGN User ID 並取得玩家名稱。"""
    try:
        http_info = await bot.api.get_user_info_http(candidate_id)
        if http_info and http_info.get("name"):
            return str(http_info["name"]).strip()
    except Exception as exc:
        log.debug("get_user_info_http(%s) 失敗，改以 DDP 補查: %s", candidate_id, exc)
    try:
        ddp_acct = await bot.api.get_account_info(candidate_id, use_cache=True)
        if ddp_acct:
            prof = ddp_acct.get("profile") or {}
            nm = str(prof.get("name") or ddp_acct.get("username") or "").strip()
            if nm:
                return nm
    except Exception as exc:
        log.debug("get_account_info(%s) 失敗: %s", candidate_id, exc)
    return None


class BindVerifyView(discord.ui.View):
    """個人簡介驗證碼（Bio Challenge-Response）互動按鈕：點擊後即時抓取 accountInfo 驗證並完成綁定。"""

    def __init__(
        self,
        *,
        discord_user_id: int,
        acgn_user_id: str,
        acgn_name: str,
        code: str,
        expires_at: float,
    ) -> None:
        super().__init__(timeout=BIND_VERIFY_TTL_SEC + 30.0)
        self.discord_user_id = int(discord_user_id)
        self.acgn_user_id = acgn_user_id
        self.acgn_name = acgn_name
        self.code = code
        self.expires_at = expires_at
        self._last_check_ts: float = 0.0

    def _disable_all(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True

    @discord.ui.button(label="✅ 我已貼上，立即驗證", style=discord.ButtonStyle.success)
    async def verify_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ 此驗證按鈕僅限發起 `/bind` 的本人使用。",
                ephemeral=True,
            )
            return

        now = time.time()
        pending = bot._pending_binds.get(self.discord_user_id)
        if not pending or pending.get("code") != self.code or now > self.expires_at:
            bot._pending_binds.pop(self.discord_user_id, None)
            self._disable_all()
            await interaction.response.edit_message(
                content="⌛ 此驗證碼已過期或已被新的 `/bind` 請求取代，請重新執行 `/bind` 取得新驗證碼。",
                embed=None,
                view=self,
            )
            return

        elapsed = now - self._last_check_ts
        if elapsed < BIND_VERIFY_COOLDOWN_SEC:
            remain = max(1, math.ceil(BIND_VERIFY_COOLDOWN_SEC - elapsed))
            await interaction.response.send_message(
                f"⏳ 請稍候 `{remain}` 秒後再點擊驗證（避免觸發 ACGN 伺服器查詢限流）。",
                ephemeral=True,
            )
            return

        self._last_check_ts = now
        await interaction.response.defer(ephemeral=True)

        try:
            acct = await bot.api.get_account_info(self.acgn_user_id, use_cache=False)
        except Exception as exc:
            await interaction.followup.send(
                f"⚠️ {_format_safe_error('讀取 ACGN 個人資訊', exc, f'uid={self.acgn_user_id}')}",
                ephemeral=True,
            )
            return

        about_desc = str(((acct or {}).get("about") or {}).get("description") or "")
        if self.code not in about_desc:
            await interaction.followup.send(
                f"❌ 尚未在 **{self.acgn_name}** 的「個人簡介」中偵測到驗證碼 `{self.code}`。\n"
                f"請確認已在 [ACGN 個人資訊頁]({BASE_URL}/accountInfo/{self.acgn_user_id}) 貼上驗證碼並按下儲存，約 2～3 秒後再點擊上方按鈕（驗證碼於 <t:{int(self.expires_at)}:R> 到期）。",
                ephemeral=True,
            )
            return

        # 驗證通過 → 寫入資料庫（維持嚴格 1 對 1 唯一檢查防搶綁）
        bot._pending_binds.pop(self.discord_user_id, None)
        self._disable_all()
        status, conflict = await bot._run_db(bot.store.bind_account, 
            discord_user_id=self.discord_user_id,
            acgn_user_id=self.acgn_user_id,
            acgn_user_name=self.acgn_name,
        )
        if status == "already_bound_same" and conflict is not None:
            await interaction.edit_original_response(
                content=f"ℹ️ 你目前已經綁定 ACGN 帳號 **{conflict.acgn_user_name}**（`{conflict.acgn_user_id}`）。",
                embed=None,
                view=self,
            )
            return
        if status == "already_bound_other" and conflict is not None:
            await interaction.edit_original_response(
                content=(
                    f"⛔ 你目前已綁定 ACGN 帳號 **{conflict.acgn_user_name}**（`{conflict.acgn_user_id}`），禁止重複綁定。\n"
                    "若要更換綁定帳號，請先執行 `/unbind` 後再重新 `/bind`。"
                ),
                embed=None,
                view=self,
            )
            return
        if status == "acgn_taken":
            await interaction.edit_original_response(
                content=f"⛔ ACGN 帳號 **{self.acgn_name}**（`{self.acgn_user_id}`）剛被其他 Discord 帳號綁定，無法重複綁定。",
                embed=None,
                view=self,
            )
            return

        await bot._run_db(bot.store.upsert_user, user_id=self.acgn_user_id, name=self.acgn_name)
        ok_embed = discord.Embed(
            title="✅ 驗證通過，已完成帳號綁定",
            description=(
                f"已成功綁定 ACGN 帳號 **{self.acgn_name}**（`{self.acgn_user_id}`）。\n\n"
                "• 現在可以回到 ACGN 個人資訊頁將簡介裡的驗證碼刪除了。\n"
                "• 之後執行 `/stock` 會自動帶入持股與 VIP 試算分紅，也可用 `/me`、`/dividends` 或 `/vip_plan` 查看總資產與分紅規劃。"
            ),
            color=discord.Color.green(),
        )
        _set_timed_footer(ok_embed)
        await interaction.edit_original_response(content=None, embed=ok_embed, view=self)
        await interaction.followup.send(
            f"✅ 驗證通過！已成功綁定 ACGN 帳號 **{self.acgn_name}**（`{self.acgn_user_id}`），現在可以回 ACGN 個人簡介把驗證碼刪除了。",
            ephemeral=True,
        )

    @discord.ui.button(label="📋 單獨顯示驗證碼", style=discord.ButtonStyle.primary)
    async def copy_code_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ 此按鈕僅限發起 `/bind` 的本人使用。",
                ephemeral=True,
            )
            return
        # 僅發送純文字驗證碼（無多餘字元與 Markdown），方便手機版長按直接「複製文字」
        await interaction.response.send_message(self.code, ephemeral=True)

    @discord.ui.button(label="❌ 取消驗證", style=discord.ButtonStyle.secondary)
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ 此按鈕僅限發起 `/bind` 的本人使用。",
                ephemeral=True,
            )
            return
        pending = bot._pending_binds.get(self.discord_user_id)
        if pending and pending.get("code") == self.code:
            bot._pending_binds.pop(self.discord_user_id, None)
        self._disable_all()
        await interaction.response.edit_message(
            content="已取消本次帳號綁定驗證。",
            embed=None,
            view=self,
        )


@bot.tree.command(name="bind", description="透過個人簡介驗證碼綁定你的 ACGN 帳號（1 對 1 唯一綁定）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(user="輸入 ACGN User ID、貼上個人頁網址，或從下拉選單選取你的帳號")
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_bind(interaction: discord.Interaction, user: str) -> None:
    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(user)

    # 1) 先檢查自己是否已有綁定（免多打外部 API）
    existing_self = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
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

    # 5) 產生 10 分鐘有效的個人簡介驗證碼（僅存記憶體，不寫入資料庫）
    now = time.time()
    if len(bot._pending_binds) > 500:
        bot._pending_binds = {
            k: v for k, v in bot._pending_binds.items()
            if float(v.get("expires_at", 0.0)) > now
        }
    code = _generate_bind_verify_code()
    expires_at = now + BIND_VERIFY_TTL_SEC
    bot._pending_binds[interaction.user.id] = {
        "acgn_user_id": uid,
        "acgn_name": acgn_name,
        "code": code,
        "expires_at": expires_at,
    }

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


@bot.tree.command(name="unbind", description="解除目前 Discord 帳號與 ACGN 帳號的綁定")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_unbind(interaction: discord.Interaction) -> None:
    removed = await bot._run_db(bot.store.unbind_account, interaction.user.id)
    if removed:
        await interaction.response.send_message("已解除你的 ACGN 帳號綁定。", ephemeral=True)
    else:
        await interaction.response.send_message("你目前尚未綁定任何 ACGN 帳號。", ephemeral=True)


@bot.tree.command(name="me", description="快速查看自己已綁定 ACGN 帳號的財富、餘額、消費券與持股（預設僅自己可見）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    limit="持股顯示筆數（1~20，預設 10）",
    public="是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_me(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 1, 20] = 10,
    public: bool = False,
) -> None:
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
        embed, err = await build_holdings_embed(bot.api, bot.store, bound.acgn_user_id, limit=limit)
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /me 查詢個人資料失敗", err_id)
        await interaction.followup.send(f"查詢個人資料時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not embed:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return
    await interaction.followup.send(embed=embed, view=HoldingsActionView(bound.acgn_user_id), ephemeral=ephemeral)


@bot.tree.command(
    name="dividends",
    description="一次統計所有持股公司的本季預估總分紅（含各公司個人 VIP 加權）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="選填：從下拉選單選取玩家、貼上玩家網址／User ID（留空則統計已綁定帳號，預設僅自己可見）",
    max_companies="最多統計前幾大持股公司（1~30，預設 15，避免觸發限速）",
    include_vip_dilution="是否一併估算各公司全體 VIP 稀釋股數（預設為是；關閉可加快速度）",
    public="查詢自己已綁定帳號時是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.autocomplete(user=user_autocomplete)
@app_commands.checks.cooldown(1, 15.0)
async def cmd_dividends(
    interaction: discord.Interaction,
    user: str | None = None,
    max_companies: app_commands.Range[int, 1, 30] = 15,
    include_vip_dilution: bool = True,
    public: bool = False,
) -> None:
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
    await interaction.followup.send(embed=embed, ephemeral=ephemeral)

@bot.tree.command(
    name="vip_plan",
    description="查看本季產品已購狀態、10% 剩餘額度、VIP 超額／缺額與下季消費預估",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="選填：選取玩家、貼上玩家網址／User ID（留空則試算已綁定帳號，預設僅自己可見）",
    company="選填：指定單一公司（關鍵字／ID／網址），直接試算該公司 Lv.1～5 完整門檻與超額／缺額",
    mode="試算目標模式：保級（預設）、升下一級或本季購買明細（未指定 company 時適用）",
    max_companies="最多統計前幾家 VIP／持股公司（1~30，預設 15，避免觸發限速）",
    public="查詢自己已綁定帳號時是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.choices(
    mode=[
        app_commands.Choice(name="🛡️ 保級模式（維持目前 VIP 等級）", value="maintain"),
        app_commands.Choice(name="⬆️ 升下一級模式（挑戰下一階 VIP）", value="upgrade"),
        app_commands.Choice(name="📈 逐階升級試算（Lv.1～Lv.5 每階需購額）", value="ladder"),
        app_commands.Choice(name="🧾 本季購買明細（已購清單＋券／現金分拆）", value="purchases"),
    ]
)
@app_commands.autocomplete(user=user_autocomplete, company=company_autocomplete)
@app_commands.checks.cooldown(1, 10.0)
async def cmd_vip_plan(
    interaction: discord.Interaction,
    user: str | None = None,
    company: str | None = None,
    mode: app_commands.Choice[str] | None = None,
    max_companies: app_commands.Range[int, 1, 30] = 15,
    public: bool = False,
) -> None:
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


@bot.tree.command(
    name="player",
    description="查詢玩家上季度財富、帳號餘額、剩餘消費券與持股清單（支援模糊搜尋）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="選填：從下拉選單選取玩家，或模糊搜尋名稱／別稱、貼上網址／User ID（留空查已綁定帳號，預設僅自己可見）",
    limit="持股顯示筆數（1~20，預設 10）",
    public="留空查詢自己已綁定帳號時是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.autocomplete(user=user_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_player(
    interaction: discord.Interaction,
    user: str | None = None,
    limit: app_commands.Range[int, 1, 20] = 10,
    public: bool = False,
) -> None:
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
        embed, err = await build_holdings_embed(bot.api, bot.store, target_uid, limit=limit)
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
        view=HoldingsActionView(target_uid, limit=limit, fuzzy_candidates=fuzzy_candidates),
        ephemeral=ephemeral,
    )


@bot.tree.command(name="user_add", description="為個人名冊獨立釘選玩家置頂並設定別稱（亦支援直接貼上 User ID）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="從排行榜／名冊下拉選單選取玩家（或直接貼上玩家網址／User ID）",
    alias="選填：僅對你本人可見的自訂備註或別稱（跨伺服器與私訊同步）",
)
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_user_add(
    interaction: discord.Interaction,
    user: str,
    alias: str = "",
) -> None:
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


@bot.tree.command(name="user_remove", description="取消個人名冊中的玩家釘選與自訂別稱（不影響其他使用者）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(user="從下拉選單選取要取消釘選／移除別稱的玩家")
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_user_remove(interaction: discord.Interaction, user: str) -> None:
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


SYNC_RANK_GLOBAL_COOLDOWN_SEC = 600.0  # 全域 10 分鐘冷卻（防止多人連按觸發官方限流）


@bot.tree.command(name="sync_rank_users", description="從最新一季財富排行榜批次匯入玩家至下拉選單（全域 10 分鐘冷卻）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(limit="匯入前幾名玩家（10~100，預設 100）")
async def cmd_sync_rank_users(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 10, 100] = 100,
) -> None:
    is_owner = await bot.is_bot_owner(interaction.user.id)
    now = time.time()

    if bot._rank_sync_lock.locked():
        await interaction.response.send_message(
            "⏳ 系統正在同步財富排行榜中，請稍候再試。", ephemeral=True
        )
        return

    elapsed = now - bot._last_manual_rank_sync_ts
    if not is_owner and elapsed < SYNC_RANK_GLOBAL_COOLDOWN_SEC:
        rem = int(SYNC_RANK_GLOBAL_COOLDOWN_SEC - elapsed) + 1
        mins, secs = divmod(rem, 60)
        wait_txt = f"{mins} 分 {secs} 秒" if mins else f"{secs} 秒"
        await interaction.response.send_message(
            f"⏳ `/sync_rank_users` 全域冷卻中，請於 **{wait_txt}** 後再試"
            "（系統背景亦會定期自動同步最新排行榜）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    used_fallback = False
    async with bot._rank_sync_lock:
        try:
            season_id, rank_users = await bot.api.get_latest_wealth_rank_users(
                limit=limit,
                use_cache=False,
            )
            if rank_users:
                count = await bot._run_db(bot.store.bulk_upsert_rank_users, rank_users)
            else:
                used_fallback = True
                fallback_users = await bot.api.get_early_season_fallback_users(
                    limit=limit,
                    use_cache=False,
                )
                count = await bot._run_db(bot.store.bulk_upsert_discovered_users, fallback_users)
            bot._last_manual_rank_sync_ts = time.time()
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("匯入玩家名冊", exc), ephemeral=True)
            return

    if count == 0:
        await interaction.followup.send("目前查無可匯入的財富排行榜或開季活躍玩家資料。", ephemeral=True)
        return

    if used_fallback:
        await interaction.followup.send(
            f"本輪尚無財富排行榜，已自動改從新創／公司／金管會匯入 **{count}** 位活躍玩家至選單名冊，"
            "現在可直接在 `/bind`、`/player`、`/dividends` 與 `/user_add` 下拉選單中點選。",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        f"已成功從財富排行榜（季度 `{season_id}`）匯入 **{count}** 位玩家至選單名冊，"
        "現在可直接在 `/bind`、`/player`、`/dividends` 與 `/user_add` 下拉選單中點選。",
        ephemeral=True,
    )


@bot.tree.command(name="sub_schedule", description="從選單選取公司，訂閱此頻道的定時推播通知（會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    interval_minutes="推播間隔分鐘數（1~1440，預設 60 分鐘）",
)
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_schedule(
    interaction: discord.Interaction,
    company: str,
    interval_minutes: app_commands.Range[int, 1, 1440] = 60,
) -> None:
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    await bot._run_db(bot.store.upsert_scheduled_sub, 
        channel_id=interaction.channel_id,
        user_id=interaction.user.id,
        company_id=comp["_id"],
        company_name=comp.get("companyName", comp["_id"]),
        interval_minutes=interval_minutes,
    )
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 訂閱 **{comp.get('companyName')}** 定時推播：每 `{interval_minutes}` 分鐘在本頻道 @通知。"
    )


@bot.tree.command(name="unsub_schedule", description="取消你的定時推播通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_schedule_autocomplete)
async def cmd_unsub_schedule(interaction: discord.Interaction, company: str | None = None) -> None:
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
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 定時推播。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的定時推播。")


@bot.tree.command(name="sub_price", description="從選單選取公司，訂閱股價更新通知（變動時會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="從下拉選單選取公司（可輸入關鍵字篩選）")
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_price(interaction: discord.Interaction, company: str) -> None:
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    await bot._run_db(bot.store.upsert_price_alert, 
        channel_id=interaction.channel_id,
        user_id=interaction.user.id,
        company_id=comp["_id"],
        company_name=comp.get("companyName", comp["_id"]),
        last_price=comp.get("lastPrice"),
        list_price=comp.get("listPrice"),
    )
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 股價更新通知"
        f"（目前最後價 `${fmt_num(comp.get('lastPrice'))}` / 參考價 `${fmt_num(comp.get('listPrice'))}`），變動時將 @通知。"
    )


@bot.tree.command(name="unsub_price", description="取消你的股價更新通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_price_alert_autocomplete)
async def cmd_unsub_price(interaction: discord.Interaction, company: str | None = None) -> None:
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
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 股價更新通知。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的股價更新通知。")


@bot.tree.command(name="sub_target", description="從選單選取公司，訂閱指定價位通知（達標時會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    direction="觸發方向（高於等於 / 低於等於）",
    target_price="目標價格（正整數）",
    price_type="監控價格欄位（預設為最後價格）",
    one_shot="觸發一次後是否自動取消（預設為是）",
)
@app_commands.autocomplete(company=company_autocomplete)
@app_commands.choices(
    direction=[
        app_commands.Choice(name="高於等於 (≥)", value="above"),
        app_commands.Choice(name="低於等於 (≤)", value="below"),
    ],
    price_type=[
        app_commands.Choice(name="最後價格 (lastPrice)", value="lastPrice"),
        app_commands.Choice(name="參考價格 (listPrice)", value="listPrice"),
    ],
)
async def cmd_sub_target(
    interaction: discord.Interaction,
    company: str,
    direction: app_commands.Choice[str],
    target_price: app_commands.Range[int, 1, 100000000],
    price_type: app_commands.Choice[str] | None = None,
    one_shot: bool = True,
) -> None:
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    field_val = price_type.value if price_type else "lastPrice"
    alert_id = await bot._run_db(bot.store.add_target_price_alert, 
        channel_id=interaction.channel_id,
        user_id=interaction.user.id,
        company_id=comp["_id"],
        company_name=comp.get("companyName", comp["_id"]),
        price_field=field_val,
        direction=direction.value,
        target_price=target_price,
        one_shot=one_shot,
    )
    await bot.sync_realtime_watchers()
    mode_text = "單次觸發" if one_shot else "持續監控"
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 建立指定價位通知（編號 `#{alert_id}`）：**{comp.get('companyName')}** "
        f"{PRICE_FIELD_LABEL[field_val]} **{DIRECTION_LABEL[direction.value]} `${fmt_num(target_price)}`**（{mode_text}），達標時將 @通知。"
    )


@bot.tree.command(name="unsub_target", description="取消你的指定價位通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(alert_id="選填：從下拉選單選取通知；留空則彈出互動多選選單")
@app_commands.autocomplete(alert_id=channel_target_alert_autocomplete)
async def cmd_unsub_target(interaction: discord.Interaction, alert_id: int | None = None) -> None:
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

    removed = await bot._run_db(bot.store.remove_target_price_alert, interaction.channel_id, interaction.user.id, alert_id)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.response.send_message(f"已取消你的指定價位通知 `#{alert_id}`。")
    else:
        await interaction.response.send_message(f"本頻道找不到屬於你的編號 `#{alert_id}` 通知。")


@bot.tree.command(name="sub_orders", description="從選單選取公司，追蹤新掛出的買單／賣單通知（會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    order_type="要追蹤的掛單類型（預設同時追蹤買單與賣單）",
)
@app_commands.autocomplete(company=company_autocomplete)
@app_commands.choices(
    order_type=[
        app_commands.Choice(name="買單與賣單", value="both"),
        app_commands.Choice(name="僅買單", value="buy"),
        app_commands.Choice(name="僅賣單", value="sell"),
    ]
)
async def cmd_sub_orders(
    interaction: discord.Interaction,
    company: str,
    order_type: app_commands.Choice[str] | None = None,
) -> None:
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

    await bot._run_db(bot.store.upsert_order_alert, 
        channel_id=interaction.channel_id,
        user_id=interaction.user.id,
        company_id=cid,
        company_name=comp.get("companyName", cid),
        watch_type=wtype,
        seen_order_ids=seen_ids,
    )
    await bot._run_db(bot._record_log_watermark, cid, "order", created_ms=int(time.time() * 1000))
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 新買賣單追蹤"
        f"（追蹤類型：**{ORDER_WATCH_LABEL[wtype]}**），有新掛單時將在本頻道 @通知。"
    )


@bot.tree.command(name="unsub_orders", description="取消你的新買賣單追蹤通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_order_alert_autocomplete)
async def cmd_unsub_orders(interaction: discord.Interaction, company: str | None = None) -> None:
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
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 新買賣單追蹤通知。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的新買賣單追蹤。")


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


@bot.tree.command(
    name="foundations",
    description="查看進行中的新創計畫清單，或模糊搜尋特定新創查看完整簡介與投資人明細",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    foundation="選填：從下拉選單選取特定新創（支援模糊搜尋名稱／標籤／跳字／錯字容錯、ID 或網址）；留空顯示清單",
)
@app_commands.autocomplete(foundation=foundation_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_foundations(
    interaction: discord.Interaction,
    foundation: str | None = None,
) -> None:
    await interaction.response.defer()
    try:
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
                    f"新創計畫 **{cname}** 已成功上市！請改用 `/stock` 查詢該公司資料。"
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


@bot.tree.command(name="sub_foundation", description="訂閱本頻道的新創計畫通知（有新公司發起新創時自動 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def cmd_sub_foundation(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    try:
        items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
        seen_ids = [str(f["_id"]) for f in items if f.get("_id")]
        for f in items:
            await bot.schedule_foundation_end_check_async(f)
    except Exception:
        items = []
        seen_ids = []

    await bot._run_db(bot.store.upsert_foundation_alert, 
        channel_id=interaction.channel_id,
        user_id=interaction.user.id,
        seen_foundation_ids=seen_ids,
    )
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟本頻道的**新創計畫通知**（目前盤面已有 `{len(items)}` 筆進行中新創計畫），"
        "之後有新公司發起新創、或新創到期結算（成功上市／失敗）時皆會自動 @通知。"
    )


@bot.tree.command(name="unsub_foundation", description="取消本頻道的新創計畫通知")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def cmd_unsub_foundation(interaction: discord.Interaction) -> None:
    removed = await bot._run_db(bot.store.remove_foundation_alert, interaction.channel_id, interaction.user.id)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.response.send_message("已取消你在本頻道的新創計畫通知。")
    else:
        await interaction.response.send_message("你在本頻道尚未訂閱新創計畫通知。", ephemeral=True)


@bot.tree.command(name="sub_trades", description="從選單選取公司，即時追蹤每一筆實際成交紀錄（會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    min_total="選填：最低成交總金額門檻（預設 0＝全部成交皆通知；可設例如 100000 只追大單）",
)
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_trades(
    interaction: discord.Interaction,
    company: str,
    min_total: app_commands.Range[int, 0, 1000000000] = 0,
) -> None:
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    cid = comp["_id"]
    await bot._run_db(bot.store.upsert_trade_alert, 
        channel_id=interaction.channel_id,
        user_id=interaction.user.id,
        company_id=cid,
        company_name=comp.get("companyName", cid),
        min_total=min_total,
    )
    await bot._run_db(bot._record_log_watermark, cid, "trade", created_ms=int(time.time() * 1000))
    await bot.sync_realtime_watchers()
    cond_txt = f"成交總額 ≥ `${fmt_num(min_total)}`" if min_total > 0 else "全部成交"
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 即時成交追蹤（條件：**{cond_txt}**），"
        "有新成交時將透過長連線即時 @通知。"
    )


@bot.tree.command(name="unsub_trades", description="取消你的即時成交追蹤通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_trade_alert_autocomplete)
async def cmd_unsub_trades(interaction: discord.Interaction, company: str | None = None) -> None:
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
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 即時成交追蹤。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的即時成交追蹤。")


@bot.tree.command(
    name="market_events",
    description="查看目前股價更新、高價釋股與低量釋股區間倒數及高低價門檻",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_market_events(interaction: discord.Interaction) -> None:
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


@bot.tree.command(
    name="sub_market_events",
    description="訂閱股價更新、高價釋股或低量釋股通知（支援剛觸發通知與進入區間提醒）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    event="選擇要訂閱的系統市場事件",
    notify_mode="選擇通知時機（預設：剛觸發＋進入區間皆通知）",
    lead_minutes="選填：進入區間前提前幾分鐘預警（0～60，預設 0＝準時進入區間時提醒）",
)
@app_commands.choices(
    event=[
        app_commands.Choice(name="全部（股價更新＋高價釋股＋低量釋股）", value="all"),
        app_commands.Choice(name="📈 股價更新（參考價結算）", value="price_update"),
        app_commands.Choice(name="⬆️ 高價釋股", value="high_release"),
        app_commands.Choice(name="⬇️ 低量釋股", value="low_release"),
    ],
    notify_mode=[
        app_commands.Choice(name="觸發＋進區間（兩者皆通知）", value="both"),
        app_commands.Choice(name="僅剛觸發（完成結算／釋股並回報下次區間）", value="triggered"),
        app_commands.Choice(name="僅進區間提醒（進入區間前／開始時提醒）", value="window_start"),
    ],
)
async def cmd_sub_market_events(
    interaction: discord.Interaction,
    event: app_commands.Choice[str],
    notify_mode: app_commands.Choice[str] | None = None,
    lead_minutes: app_commands.Range[int, 0, 60] = 0,
) -> None:
    mode_val = notify_mode.value if notify_mode else "both"
    eff_lead = int(lead_minutes) if mode_val in ("both", "window_start") else 0
    target_events = list(MARKET_EVENT_ORDER) if event.value == "all" else [event.value]
    for ev_key in target_events:
        await bot._run_db(bot.store.upsert_market_event_alert, 
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            event_type=ev_key,
            notify_mode=mode_val,
            lead_minutes=eff_lead,
        )
    await bot.reschedule_market_window_reminders_async(target_events)
    ev_names = "、".join(str(MARKET_EVENT_META[k]["short"]) for k in target_events)
    mode_lbl = MARKET_NOTIFY_MODE_LABEL.get(mode_val, mode_val)
    lead_note = f"，進區間前 **提早 `{eff_lead}` 分鐘** 預警" if eff_lead > 0 else ""
    await interaction.response.send_message(
        f"已為 {interaction.user.mention} 開啟本頻道的系統市場事件通知：**{ev_names}**（模式：`{mode_lbl}`{lead_note}）。"
    )


@bot.tree.command(
    name="unsub_market_events",
    description="取消你的系統市場事件通知（留空將彈出互動多選選單）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(event="選填：指定要取消的事件（留空開啟互動選單）")
@app_commands.choices(
    event=[
        app_commands.Choice(name="全部系統市場事件", value="all"),
        app_commands.Choice(name="📈 股價更新", value="price_update"),
        app_commands.Choice(name="⬆️ 高價釋股", value="high_release"),
        app_commands.Choice(name="⬇️ 低量釋股", value="low_release"),
    ],
)
async def cmd_unsub_market_events(
    interaction: discord.Interaction,
    event: app_commands.Choice[str] | None = None,
) -> None:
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


@bot.tree.command(name="unsubscribe", description="開啟私密多選選單取消本頻道訂閱（管理人員可管理非管理成員的訂閱）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    member="選填（限管理人員）：指定要取消訂閱的非管理成員，留空則開啟個人（及管理人員私密）選單",
)
async def cmd_unsubscribe(
    interaction: discord.Interaction,
    member: discord.Member | None = None,
) -> None:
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


@bot.tree.command(name="subscriptions", description="列出本頻道所有訂閱，並附互動選單可直接取消自己的訂閱")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def cmd_subscriptions(interaction: discord.Interaction) -> None:
    embed = await asyncio.to_thread(build_subscriptions_embed, bot.store, interaction.channel_id)
    options = await asyncio.to_thread(build_unsubscribe_options, 
        bot.store, interaction.channel_id, interaction.user.id, category="all"
    )
    if options:
        view = UnsubscribeView(
            interaction.channel_id,
            interaction.user.id,
            options,
            category="all",
            refresh_channel_embed=True,
        )
        await interaction.response.send_message(embed=embed, view=view)
    else:
        await interaction.response.send_message(embed=embed)


@bot.tree.command(
    name="set_intervals",
    description="查看或即時調整定時背景排程週期（限 Bot 擁有者）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    schedule_check_sec="定時推播檢查間隔（秒，15~300，預設 30）",
    catalog_refresh_min="公司下拉選單快取更新間隔（分鐘，5~120，預設 15）",
    rank_sync_hours="財富排行榜玩家名冊同步間隔（小時，1~48，預設 6）",
)
async def cmd_set_intervals(
    interaction: discord.Interaction,
    schedule_check_sec: app_commands.Range[int, 15, 300] | None = None,
    catalog_refresh_min: app_commands.Range[int, 5, 120] | None = None,
    rank_sync_hours: app_commands.Range[int, 1, 48] | None = None,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return
    changed = any(
        v is not None
        for v in (schedule_check_sec, catalog_refresh_min, rank_sync_hours)
    )
    if changed:
        cfg = await bot._run_db(bot.apply_intervals, 
            schedule_check_sec=schedule_check_sec,
            catalog_refresh_min=catalog_refresh_min,
            rank_sync_hours=rank_sync_hours,
        )
        title = "✅ 已即時更新背景排程週期"
        color = discord.Color.green()
    else:
        cfg = await bot._run_db(bot.get_current_intervals)
        title = "⏱️ 目前排程與串流設定"
        color = discord.Color.blurple()

    next_wake_txt = (
        f"📅 依官方賽季自動排程（下次：<t:{int(bot._round_next_wake_ts)}:R>）"
        if bot._round_next_wake_ts
        else "📅 依官方賽季時間自動排程"
    )
    embed = discord.Embed(title=title, color=color)
    embed.add_field(name="股價／指定價／買賣單／成交／新創", value="⚡ **DDP 長連線即時推播（0 次/分）**", inline=False)
    embed.add_field(name="新賽季與博物館偵測", value=next_wake_txt, inline=False)
    embed.add_field(name="定時推播檢查", value=f"每 `{cfg['schedule_check_sec']}` 秒", inline=True)
    embed.add_field(name="公司選單快取更新", value=f"每 `{cfg['catalog_refresh_min']}` 分鐘", inline=True)
    embed.add_field(name="排行榜玩家同步", value=f"每 `{cfg['rank_sync_hours']}` 小時", inline=True)
    _set_timed_footer(embed, "設定已保存至資料庫，重啟 Bot 仍會自動套用。")
    await interaction.response.send_message(embed=embed, ephemeral=True)


def _get_memory_mb() -> float | None:
    """讀取目前 Python 程序實際佔用記憶體 (RSS, MB)，支援 Linux / macOS。"""
    try:
        status_file = Path("/proc/self/status")
        if status_file.exists():
            for line in status_file.read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    kb = int(line.split()[1])
                    return kb / 1024.0
    except Exception:
        pass
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return (rss / (1024.0 * 1024.0)) if os.uname().sysname == "Darwin" else (rss / 1024.0)
    except Exception:
        return None


def _fmt_uptime(seconds: float) -> str:
    sec = max(0, int(seconds))
    days, rem = divmod(sec, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} 天")
    if hours:
        parts.append(f"{hours} 小時")
    if mins:
        parts.append(f"{mins} 分")
    if not parts or secs:
        parts.append(f"{secs} 秒")
    return " ".join(parts)


def _build_round_countdown_text(now: float) -> str:
    round_id = bot.store.get_meta("current_round_id") or "尚未記錄"
    raw_begin = bot.store.get_meta("round_begin_ts")
    raw_end = bot.store.get_meta("round_end_ts")
    begin_ts = int(raw_begin) if (raw_begin and raw_begin.isdigit()) else None
    end_ts = int(raw_end) if (raw_end and raw_end.isdigit()) else None

    lines = [f"• 當前賽季 ID：`{round_id}`"]
    if begin_ts and end_ts:
        lines.append(f"• 賽季期間：<t:{begin_ts}:d> <t:{begin_ts}:T> ～ <t:{end_ts}:d> <t:{end_ts}:T>")
        remaining = end_ts - now
        if remaining > 0:
            total = max(1.0, float(end_ts - begin_ts))
            pct = max(0.0, min(100.0, ((now - begin_ts) / total) * 100.0))
            filled = round(pct / 10.0)
            bar = "🟩" * filled + "⬜" * (10 - filled)
            lines.append(f"• 距離賽季結束：**`{_fmt_uptime(remaining)}`**（<t:{end_ts}:R>）")
            lines.append(f"• 賽季進度：{bar} `{pct:.1f}%`")
        else:
            lines.append("• 距離賽季結束：**已達官方結束時間**（等待新賽季建立中）")
    else:
        lines.append("• 賽季時間：尚未同步官方賽季紀錄")
    return "\n".join(lines)


async def build_status_embed() -> discord.Embed:
    now = time.time()
    uptime_txt = _fmt_uptime(now - bot.started_at)
    start_unix = int(bot.started_at)
    latency_ms = round(bot.latency * 1000) if bot.latency is not None else -1
    mem_mb = _get_memory_mb()
    mem_txt = f"`{mem_mb:.1f} MB`" if mem_mb is not None else "`N/A`"

    cfg = await bot._run_db(bot.get_current_intervals)
    m_stats = {
        **bot.api.get_museum_memory_cache_stats(),
        **(await bot._run_db(bot.api.get_museum_disk_cache_stats)),
    }
    _cr = m_stats["company_rounds"]
    m_rounds_suffix = (
        f"；已載入 {', '.join(_cr[:5])}{'…' if len(_cr) > 5 else ''}"
        if _cr
        else ""
    )

    # 讀取資料庫各表筆數與檔案大小（移至背景執行緒，避免阻塞事件迴圈）
    db_counts = await bot._run_db(bot.store.get_status_db_counts)

    total_subs = sum(
        db_counts[t]
        for t in (
            "scheduled_subs",
            "price_alerts",
            "target_price_alerts",
            "order_alerts",
            "foundation_alerts",
            "trade_alerts",
            "market_event_alerts",
        )
    )

    db_main_kb = float(db_counts.get("db_size_bytes", 0)) / 1024.0
    db_wal_shm_kb = float(
        db_counts.get("db_wal_size_bytes", 0) + db_counts.get("db_shm_size_bytes", 0)
    ) / 1024.0
    db_total_kb = float(
        db_counts.get("db_total_size_bytes", db_counts.get("db_size_bytes", 0))
    ) / 1024.0
    db_size_display = (
        f"`{db_total_kb:.1f} KB`（主庫 `{db_main_kb:.1f}` + WAL/SHM `{db_wal_shm_kb:.1f}` KB）"
        if db_wal_shm_kb > 0
        else f"`{db_main_kb:.1f} KB`"
    )

    rt_synced = getattr(bot.realtime, "is_subscriptions_synced", bot.realtime.is_connected)
    rt_resub_state = getattr(bot.realtime, "resub_state", "idle")
    rt_ready_cnt = getattr(bot.realtime, "ready_sub_count", bot.realtime.active_sub_count)
    rt_desired_cnt = getattr(bot.realtime, "desired_sub_count", 0)
    rt_failed_cnt = getattr(bot.realtime, "failed_sub_count", 0)
    rt_icon = "🟢" if (bot.realtime.is_connected and rt_synced) else "🟡"
    if not bot.realtime.is_connected:
        rt_state = "重連中"
    elif rt_resub_state == "partial_failure":
        rt_state = f"連線中（部分訂閱失敗：就緒 {rt_ready_cnt}/{rt_desired_cnt}，失敗 {rt_failed_cnt}）"
    elif not rt_synced and rt_desired_cnt > 0:
        rt_state = f"連線中（訂閱就緒 {rt_ready_cnt}/{rt_desired_cnt}）"
    else:
        rt_state = "連線中"
    rs_running = bot.is_round_scheduler_running()
    rs_icon = "🟢" if rs_running else "🔴"
    if bot._round_next_wake_ts:
        rs_line = (
            f"{rs_icon} **換季與博物館**：下次 <t:{int(bot._round_next_wake_ts)}:d> <t:{int(bot._round_next_wake_ts)}:T>（<t:{int(bot._round_next_wake_ts)}:R>）\n"
            f"　└ {bot._round_next_event_label}"
        )
    else:
        rs_line = f"{rs_icon} **換季與博物館**：{bot._round_next_event_label}"

    prefetch_icon = (
        "🟢"
        if (bot.is_museum_prefetch_running() or bot._museum_prefetch_state.startswith("已完成"))
        else "⚪"
    )

    periodic_loops = (
        (bot.scheduled_push_loop, f"定時 `{cfg['schedule_check_sec']}秒`"),
        (bot.refresh_company_catalog_loop, f"公司 `{cfg['catalog_refresh_min']}分`"),
        (bot.refresh_rank_users_loop, f"排行 `{cfg['rank_sync_hours']}時`"),
    )
    if all(lp.is_running() for lp, _ in periodic_loops):
        periodic_line = "🟢 **週期排程**：" + "｜".join(lbl for _, lbl in periodic_loops)
    else:
        periodic_line = "｜".join(
            f"{'🟢' if lp.is_running() else '🔴'} {lbl}" for lp, lbl in periodic_loops
        )

    tasks_text = "\n".join(
        [
            f"{rt_icon} **DDP 長連線**：{rt_state}（訂閱 `{bot.realtime.active_sub_count}` 項｜0 次/分）",
            rs_line,
            f"{prefetch_icon} **博物館預熱**：{bot._museum_prefetch_state}",
            periodic_line,
        ]
    )

    all_running = bot.realtime.is_connected and rt_synced and rs_running and all(
        lp.is_running() for lp, _ in periodic_loops
    )

    embed = discord.Embed(
        title="🤖 ACGN Stock Bot 運行狀態",
        color=discord.Color.green() if all_running else discord.Color.orange(),
    )
    embed.add_field(name="📡 Discord 延遲", value=f"`{latency_ms} ms`", inline=True)
    embed.add_field(name="💾 記憶體佔用", value=mem_txt, inline=True)
    user_install_count = await bot.get_approximate_user_install_count()
    user_install_txt = f"約 `{user_install_count}` 人" if user_install_count is not None else "`未知`"
    embed.add_field(
        name="🌐 安裝規模",
        value=f"伺服器 `{len(bot.guilds)}` 個｜個人 {user_install_txt}",
        inline=True,
    )

    embed.add_field(
        name="⏱️ 連續運行時間",
        value=f"`{uptime_txt}`（啟動於 <t:{start_unix}:d> <t:{start_unix}:T>）",
        inline=False,
    )
    embed.add_field(
        name="⏳ 當前賽季實時倒數",
        value=await asyncio.to_thread(_build_round_countdown_text, now),
        inline=False,
    )
    embed.add_field(name="⚙️ 背景排程狀態", value=tasks_text, inline=False)

    # 資料庫與訂閱統計
    db_text = (
        f"• **基本資料**：綁定 `{db_counts['user_bindings']}`｜名冊 `{db_counts['saved_users']}`｜黑名單 `{db_counts['blacklisted_users']}`｜磁碟 {db_size_display}\n"
        f"• **推播訂閱（共 `{total_subs}` 筆）**：\n"
        f"　└ 定時 `{db_counts['scheduled_subs']}`｜股價 `{db_counts['price_alerts']}`｜指定價 `{db_counts['target_price_alerts']}`｜買賣單 `{db_counts['order_alerts']}`｜成交 `{db_counts['trade_alerts']}`｜事件 `{db_counts['market_event_alerts']}`｜新創 `{db_counts['foundation_alerts']}`"
    )
    embed.add_field(name="🗄️ 資料庫與訂閱統計", value=db_text, inline=False)

    # 快取統計
    mem_has_detail = any(
        (
            len(m_stats["company_rounds"]),
            len(m_stats["user_rounds"]),
            len(m_stats["wealth_rounds"]),
            m_stats["player_stocks_count"],
            m_stats["profile_count"],
        )
    )
    mem_detail_line = (
        f"\n　└ 公司/玩家/財富 `{len(m_stats['company_rounds'])}/{len(m_stats['user_rounds'])}/{len(m_stats['wealth_rounds'])}` 期｜持股 `{m_stats['player_stocks_count']}`｜簡介 `{m_stats['profile_count']}`{m_rounds_suffix}"
        if mem_has_detail
        else ""
    )
    cache_text = (
        f"• **即時快取**：公司 `{len(bot.company_catalog)}` 家｜金管會 `{len(bot.fsc_member_ids)}` 位｜新創排程 `{len(bot._foundation_end_tasks)}` 筆｜總計 `{m_stats['total_cache_entries']}` 筆\n"
        f"• **博物館記憶體**：`{m_stats['total_museum_entries']}` 筆（賽季清單 `{len(bot.museum_rounds)}` 期）{mem_detail_line}\n"
        f"• **博物館本地**：`{m_stats['disk_files']}` 檔 / `{m_stats['disk_size_bytes'] / (1024 * 1024):.2f} MB`\n"
        f"　└ 公司/玩家/財富 `{m_stats['disk_company_rounds']}/{m_stats['disk_user_rounds']}/{m_stats['disk_wealth_rounds']}` 期｜持股 `{m_stats['disk_player_stocks_count']}`｜簡介 `{m_stats['disk_profile_count']}`"
    )
    embed.add_field(name="📦 快取統計", value=cache_text, inline=False)

    # 維運與監控
    museum_due = await bot._run_db(bot.store.get_meta, "museum_refresh_due_ts")
    sys_cfg = await bot._run_db(bot.get_system_notify_config)
    museum_due_line = (
        f"• **博物館自動更新**：<t:{int(float(museum_due))}:d> <t:{int(float(museum_due))}:T>（<t:{int(float(museum_due))}:R>）"
        if museum_due
        else "• **博物館自動更新**：待新賽季開始後自動排定"
    )
    sys_notify_line = (
        f"• **系統監控通知**：🟢 已開啟（<#{sys_cfg['channel_id']}>）"
        if sys_cfg
        else "• **系統監控通知**：⚪ 未開啟（點下方按鈕於此頻道開啟）"
    )
    catchup_cap_line = (
        f"• **斷線有限補發**：`{CATCHUP_MAX_AGE_SEC // 3600}` 小時內／每公司每類上限 `{CATCHUP_MAX_ITEMS_PER_COMPANY}` 筆（防洗版）"
    )
    embed.add_field(
        name="🔔 維運與監控",
        value=f"{sys_notify_line}\n{museum_due_line}\n{catchup_cap_line}",
        inline=False,
    )

    _set_timed_footer(embed)
    return embed


class StatusRefreshView(discord.ui.View):
    def __init__(self, *, sys_notify_enabled: bool = False) -> None:
        super().__init__(timeout=600)
        self._sync_sys_notify_btn(sys_notify_enabled)

    def _sync_sys_notify_btn(self, enabled: bool) -> None:
        if enabled:
            self.toggle_sys_notify_btn.label = "🔕 關閉系統監控通知"
            self.toggle_sys_notify_btn.style = discord.ButtonStyle.secondary
        else:
            self.toggle_sys_notify_btn.label = "🔔 開啟此頻道系統監控通知"
            self.toggle_sys_notify_btn.style = discord.ButtonStyle.success

    @discord.ui.button(label="🔄 重新整理倒數與狀態", style=discord.ButtonStyle.secondary)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可重新整理狀態。", ephemeral=True
            )
            return
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)

    @discord.ui.button(label="🧹 清除記憶體快取", style=discord.ButtonStyle.secondary)
    async def clear_museum_cache_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可清除快取。", ephemeral=True
            )
            return
        removed = bot.api.clear_museum_cache(include_disk=False)
        gc.collect()
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        await interaction.followup.send(
            f"已清除 `{removed}` 筆博物館記憶體快取並執行記憶體回收（本地磁碟快取保留）。",
            ephemeral=True,
        )

    @discord.ui.button(label="🗑️ 清空本地博物館快取", style=discord.ButtonStyle.danger)
    async def clear_museum_disk_cache_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可清除快取。", ephemeral=True
            )
            return
        if bot._museum_prefetch_task and not bot._museum_prefetch_task.done():
            bot._museum_prefetch_task.cancel()
        mem_removed = bot.api.clear_museum_cache(include_disk=False)
        disk_removed = await asyncio.to_thread(bot.api.clear_museum_disk_cache)
        bot._museum_prefetch_state = "已清空（可點「立即背景預熱」重建）"
        gc.collect()
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        await interaction.followup.send(
            f"已清除 `{mem_removed}` 筆記憶體快取與 `{disk_removed}` 個本地博物館快取檔案，並執行記憶體回收。",
            ephemeral=True,
        )

    @discord.ui.button(label="📥 立即背景預熱", style=discord.ButtonStyle.primary, row=1)
    async def start_museum_prefetch_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可啟動背景預熱。", ephemeral=True
            )
            return
        started = bot.start_museum_prefetch(initial_delay=1.0)
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        if started:
            await interaction.followup.send(
                "已啟動博物館本地快取背景預熱（自動跳過已存在的賽季檔案，低速限流不影響正常指令）。",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                f"博物館本地快取背景預熱目前已在執行中：{bot._museum_prefetch_state}",
                ephemeral=True,
            )

    @discord.ui.button(label="🔔 開啟此頻道系統監控通知", style=discord.ButtonStyle.success, row=1)
    async def toggle_sys_notify_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可設定系統監控通知。", ephemeral=True
            )
            return
        cur = await bot._run_db(bot.get_system_notify_config)
        if cur:
            await bot._run_db(bot.set_system_notify_config, None)
            msg = "已關閉系統監控通知。"
        else:
            if not interaction.channel_id:
                await interaction.followup.send("無法取得目前頻道 ID。", ephemeral=True)
                return
            await bot._run_db(bot.set_system_notify_config, interaction.channel_id, interaction.user.id)
            msg = (
                f"已開啟系統監控通知，後續 Bot 啟動／重啟／關閉、DDP 斷線／恢復、伺服器限流、"
                f"換賽季清理公告與歷史博物館更新將通知於 <#{interaction.channel_id}>。"
            )
        new_cfg = await bot._run_db(bot.get_system_notify_config)
        self._sync_sys_notify_btn(bool(new_cfg))
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        await interaction.followup.send(msg, ephemeral=True)

    @discord.ui.button(label="📜 查看最近日誌", style=discord.ButtonStyle.secondary, row=1)
    async def view_logs_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 僅限 Bot 擁有者可查看系統日誌。", ephemeral=True
            )
            return
        view = StatusLogView(warnings_only=False)
        await interaction.response.send_message(
            embed=build_status_log_embed(warnings_only=False),
            view=view,
            ephemeral=True,
        )


def build_status_log_embed(*, warnings_only: bool = False) -> discord.Embed:
    """組裝 /status 日誌檢視面板 Embed（最新訊息置底，自動安全截斷以符合 Discord 字數上限）。"""
    lines = MEMORY_LOG_HANDLER.get_lines(warnings_only=warnings_only)
    mode_title = "⚠️ 最近警告／錯誤日誌" if warnings_only else "📜 最近系統運行日誌"
    if not lines:
        body = "（目前沒有符合條件的日誌紀錄）"
        shown_cnt = 0
    else:
        max_chars = 3800
        picked: list[str] = []
        total_len = 0
        for raw in reversed(lines):
            safe_line = raw.replace("```", "`​``")
            add_len = len(safe_line) + 1
            if picked and (total_len + add_len) > max_chars:
                break
            picked.append(safe_line)
            total_len += add_len
        picked.reverse()
        shown_cnt = len(picked)
        body = "```log\n" + "\n".join(picked) + "\n```"

    embed = discord.Embed(
        title=mode_title,
        description=body,
        color=discord.Color.orange() if warnings_only else discord.Color.blurple(),
    )
    _set_timed_footer(
        embed,
        f"顯示最新 {shown_cnt} / 符合 {len(lines)} 筆（緩衝區 {len(MEMORY_LOG_HANDLER.records)}/{MEMORY_LOG_HANDLER.records.maxlen} 筆）",
    )
    return embed


class StatusLogView(discord.ui.View):
    """限 Bot 擁有者使用的即時日誌檢視與下載面板。"""

    def __init__(self, *, warnings_only: bool = False) -> None:
        super().__init__(timeout=300)
        self.warnings_only = warnings_only
        self._sync_filter_btn()

    def _sync_filter_btn(self) -> None:
        if self.warnings_only:
            self.toggle_filter_btn.label = "📋 顯示全部日誌"
            self.toggle_filter_btn.style = discord.ButtonStyle.primary
        else:
            self.toggle_filter_btn.label = "⚠️ 僅看警告／錯誤"
            self.toggle_filter_btn.style = discord.ButtonStyle.secondary

    @discord.ui.button(label="🔄 重新整理日誌", style=discord.ButtonStyle.secondary, row=0)
    async def refresh_log_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message("⛔ 僅限 Bot 擁有者可查看系統日誌。", ephemeral=True)
            return
        await interaction.response.edit_message(
            embed=build_status_log_embed(warnings_only=self.warnings_only),
            view=self,
        )

    @discord.ui.button(label="⚠️ 僅看警告／錯誤", style=discord.ButtonStyle.secondary, row=0)
    async def toggle_filter_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message("⛔ 僅限 Bot 擁有者可查看系統日誌。", ephemeral=True)
            return
        self.warnings_only = not self.warnings_only
        self._sync_filter_btn()
        await interaction.response.edit_message(
            embed=build_status_log_embed(warnings_only=self.warnings_only),
            view=self,
        )

    @discord.ui.button(label="📥 下載完整日誌 (.txt)", style=discord.ButtonStyle.primary, row=0)
    async def download_log_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send("⛔ 僅限 Bot 擁有者可下載系統日誌。", ephemeral=True)
            return
        lines = MEMORY_LOG_HANDLER.get_lines(warnings_only=self.warnings_only)
        if not lines:
            await interaction.followup.send("目前沒有可下載的日誌紀錄。", ephemeral=True)
            return
        payload = ("\n".join(lines) + "\n").encode("utf-8")
        ts_str = datetime.now(TZ_HKT).strftime("%Y%m%d-%H%M%S")
        suffix = "warn" if self.warnings_only else "all"
        file_obj = discord.File(io.BytesIO(payload), filename=f"acgn-bot-logs-{suffix}-{ts_str}.txt")
        await interaction.followup.send(
            content=f"已匯出 `{len(lines)}` 筆{'警告／錯誤' if self.warnings_only else '完整'}日誌：",
            file=file_obj,
            ephemeral=True,
        )


@bot.tree.command(name="status", description="查看 Bot 連線狀態、記憶體、背景排程健康度與資料庫統計（限 Bot 擁有者）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_status(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.followup.send(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return
    sys_cfg = await bot._run_db(bot.get_system_notify_config)
    embed = await build_status_embed()
    await interaction.followup.send(
        embed=embed,
        view=StatusRefreshView(sys_notify_enabled=bool(sys_cfg)),
        ephemeral=True,
    )


@bot.tree.command(
    name="db_optimize",
    description="清理過期資料、補齊索引並執行 SQLite VACUUM 壓縮優化（限 Bot 擁有者）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    dry_run="設為 True 僅預覽可清理筆數，不實際修改資料庫（預設 False）",
    prune_dead_channels="是否順便掃描並移除已無法存取（404/403）頻道的幽靈訂閱（預設 False）",
)
async def cmd_db_optimize(
    interaction: discord.Interaction,
    dry_run: bool = False,
    prune_dead_channels: bool = False,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)

    dead_chs: set[int] = set()
    if prune_dead_channels:
        for ch_id in await bot._run_db(bot.store.list_all_subscribed_channel_ids):
            if bot.get_channel(ch_id) is not None:
                continue
            try:
                await bot.fetch_channel(ch_id)
            except (discord.NotFound, discord.Forbidden):
                dead_chs.add(ch_id)
            except Exception:
                # 暫時性網路錯誤不視為失效頻道
                pass

    try:
        stats = await asyncio.to_thread(
            bot.store.optimize_database,
            dead_channel_ids=dead_chs,
            dry_run=dry_run,
        )
        if not dry_run and int(stats["deleted_dead_channel_subs"]) > 0:
            await bot.sync_realtime_watchers()
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("資料庫優化", exc), ephemeral=True)
        return

    before_kb = float(stats["size_before_kb"])
    after_kb = float(stats["size_after_kb"])
    saved_kb = max(0.0, before_kb - after_kb)
    saved_pct = (saved_kb / before_kb * 100.0) if before_kb > 0 else 0.0
    mode_tag = "🔍 [預覽模式 — 未寫入]" if dry_run else "✅ [資料庫優化完成]"

    embed = discord.Embed(
        title=f"🧹 {mode_tag}",
        color=discord.Color.blurple() if dry_run else discord.Color.green(),
    )
    embed.add_field(
        name="健康度與耗時",
        value=(
            f"• 完整性檢查（`quick_check`）：`{stats['integrity']}`\n"
            f"• 執行耗時：`{stats['elapsed_ms']} ms`"
        ),
        inline=False,
    )
    embed.add_field(
        name="檔案空間與壓縮",
        value=(
            f"• 檔案大小：`{before_kb:.1f} KB` → **`{after_kb:.1f} KB`**"
            + (f"（節省 `{saved_kb:.1f} KB` / `{saved_pct:.1f}%`）\n" if not dry_run else "（預覽未執行 VACUUM）\n")
            + f"• 空白頁（freelist）：`{stats['freelist_before']}` → `{stats['freelist_after']}`"
            + (f"｜已確保 `{stats['indexes_ensured']}` 組查詢索引" if not dry_run else "")
        ),
        inline=False,
    )
    action_word = "預計清理" if dry_run else "已清理"
    embed.add_field(
        name=f"{action_word}項目",
        value=(
            f"• 已觸發一次性目標價：`{stats['deleted_triggered_targets']}` 筆\n"
            f"• 過期舊版系統設定鍵：`{stats['deleted_deprecated_meta']}` 筆\n"
            f"• 過期未結算新創快取：`{stats['deleted_stale_foundations']}` 筆\n"
            f"• 修剪過長歷史 ID 快照：`{stats['trimmed_seen_rows']}` 筆\n"
            f"• 無效／孤兒個人名冊設定：`{stats['deleted_orphan_roster_prefs']}` 筆\n"
            f"• 過期通知送達紀錄：`{stats['deleted_old_deliveries']}` 筆\n"
            + (
                f"• 失效頻道幽靈訂閱：`{stats['deleted_dead_channel_subs']}` 筆（`{stats['dead_channels_count']}` 個頻道）"
                if prune_dead_channels
                else "• 失效頻道幽靈訂閱：未啟用掃描（可設 `prune_dead_channels:True`）"
            )
        ),
        inline=False,
    )
    _set_timed_footer(embed)
    await interaction.followup.send(embed=embed, ephemeral=True)


def _parse_discord_user_id(raw: str | None) -> int | None:
    """解析純數字 Discord User ID 或 <@123456789> 提及字串。"""
    if not raw:
        return None
    m = re.fullmatch(r"(?:<@!?)?(\d{15,22})>?", raw.strip())
    return int(m.group(1)) if m else None


async def blacklist_user_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """僅限 Bot 擁有者／管理員補全目前已列於黑名單的 User ID。"""
    if not await bot.is_bot_owner(interaction.user.id):
        return []
    q = current.strip().lower()
    entries = await bot._run_db(bot.store.list_blacklisted_users)
    choices: list[app_commands.Choice[str]] = []
    for entry in entries:
        uid_str = str(entry.user_id)
        reason_txt = entry.reason or "未填原因"
        if q and q not in uid_str and q not in reason_txt.lower():
            continue
        user_obj = bot.get_user(entry.user_id)
        name_part = f" ({user_obj.display_name})" if user_obj else ""
        label = f"{uid_str}{name_part}｜{reason_txt}"[:100]
        choices.append(app_commands.Choice(name=label, value=uid_str))
        if len(choices) >= 25:
            break
    return choices


@bot.tree.command(
    name="blacklist",
    description="管理 Bot 全域黑名單（限 Bot 擁有者／管理員，被封鎖者跨伺服器無法使用任何功能）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.choices(
    action=[
        app_commands.Choice(name="加入黑名單（跨伺服器封鎖）", value="add"),
        app_commands.Choice(name="移出黑名單（解除封鎖）", value="remove"),
        app_commands.Choice(name="查看目前黑名單", value="list"),
    ]
)
@app_commands.describe(
    action="要執行的操作：加入、移出或查看黑名單",
    user_id="目標 Discord User ID（可直接貼上數字 ID 或 @提及；移出時可由選單挑選）",
    reason="封鎖原因備註（選填，最多 200 字，僅加入時使用）",
    clear_subs="加入黑名單時是否順便清除該使用者跨所有伺服器的既有訂閱（預設 True）",
)
@app_commands.autocomplete(user_id=blacklist_user_autocomplete)
async def cmd_blacklist(
    interaction: discord.Interaction,
    action: app_commands.Choice[str],
    user_id: str | None = None,
    reason: str | None = None,
    clear_subs: bool = True,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    act = action.value
    if act == "list":
        entries = await bot._run_db(bot.store.list_blacklisted_users)
        if not entries:
            await interaction.response.send_message(
                "📋 目前全域黑名單為空。",
                ephemeral=True,
            )
            return
        lines: list[str] = []
        for idx, entry in enumerate(entries[:25], start=1):
            reason_part = f"｜原因：`{entry.reason}`" if entry.reason else ""
            by_part = f"｜操作：<@{entry.added_by}>" if entry.added_by else ""
            ts_part = f"<t:{int(entry.created_at)}:d>"
            lines.append(f"`{idx}.` <@{entry.user_id}> (`{entry.user_id}`){reason_part}{by_part}（{ts_part}）")
        if len(entries) > 25:
            lines.append(f"…其餘 `{len(entries) - 25}` 位未列出（共 `{len(entries)}` 位）。")
        embed = discord.Embed(
            title=f"🚫 Bot 全域黑名單（共 {len(entries)} 位）",
            description="\n".join(lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    target_id = _parse_discord_user_id(user_id)
    if target_id is None:
        await interaction.response.send_message(
            "❌ 請提供有效的 Discord User ID（純數字 15～22 位，或直接 `@提及` 該使用者）。",
            ephemeral=True,
        )
        return

    if act == "add":
        if bot.user is not None and target_id == bot.user.id:
            await interaction.response.send_message(
                "⛔ 無法將 Bot 本身加入黑名單。",
                ephemeral=True,
            )
            return
        if await bot.is_bot_owner(target_id):
            await interaction.response.send_message(
                "⛔ 無法將 Bot 擁有者／管理員加入黑名單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        clean_reason = (reason or "").strip()[:200]
        is_new, removed_subs = await bot.add_user_to_blacklist_and_sync(
            target_id,
            reason=clean_reason,
            added_by=interaction.user.id,
            clear_subs=clear_subs,
        )

        user_label = f"<@{target_id}> (`{target_id}`)"
        u_obj = bot.get_user(target_id)
        if u_obj is not None:
            user_label = f"<@{target_id}>（{u_obj.display_name} / `{target_id}`）"

        status_title = "🚫 已加入 Bot 全域黑名單" if is_new else "🚫 已更新黑名單備註"
        desc_lines = [
            f"• 對象：{user_label}",
            f"• 生效範圍：跨所有伺服器、私訊與個人安裝（禁止指令、按鈕選單、下拉補全與 `@Bot` 預覽）",
            f"• 原因：`{clean_reason}`" if clean_reason else "• 原因：未填寫",
            (
                f"• 既有訂閱清理：已清除 `{removed_subs}` 筆跨伺服器訂閱"
                if clear_subs
                else "• 既有訂閱清理：未啟用（`clear_subs=False`）"
            ),
        ]
        embed = discord.Embed(
            title=status_title,
            description="\n".join(desc_lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.followup.send(embed=embed, ephemeral=True)
        return

    if act == "remove":
        removed = await bot._run_db(bot.store.remove_blacklisted_user, target_id)
        bot.blacklisted_user_ids.discard(target_id)
        if not removed:
            await interaction.response.send_message(
                f"ℹ️ <@{target_id}> (`{target_id}`) 目前不在黑名單中。",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title="✅ 已移出 Bot 全域黑名單",
            description=f"已解除 <@{target_id}> (`{target_id}`) 的封鎖，該使用者現已可正常使用 Bot 功能。",
            color=discord.Color.green(),
        )
        _set_timed_footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def bound_account_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """僅限 Bot 擁有者／管理員補全目前已綁定的 Discord ↔ ACGN 帳號紀錄。"""
    if not await bot.is_bot_owner(interaction.user.id):
        return []
    q = current.strip().lower()
    bindings = await bot._run_db(bot.store.list_bound_accounts)
    choices: list[app_commands.Choice[str]] = []
    for b in bindings:
        did_str = str(b.discord_user_id)
        u_obj = bot.get_user(b.discord_user_id)
        d_name = u_obj.display_name if u_obj else ""
        haystack = f"{b.acgn_user_name} {b.acgn_user_id} {d_name} {did_str}".lower()
        if q and q not in haystack:
            continue
        d_part = f"{d_name} ({did_str})" if d_name else did_str
        label = truncate_label(f"{b.acgn_user_name} ({b.acgn_user_id[:6]}) ↔ {d_part}", 100)
        choices.append(app_commands.Choice(name=label, value=did_str))
        if len(choices) >= 25:
            break
    return choices


@bot.tree.command(
    name="force_bind",
    description="強制綁定指定 Discord 帳號與 ACGN 帳號，略過簡介驗證（限 Bot 擁有者／管理員）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    discord_user_id="目標 Discord User ID 或 @提及",
    acgn_user="目標 ACGN User ID、個人頁網址或從選單選取",
    overwrite="若雙方已有衝突綁定，是否強制覆蓋舊紀錄（預設 False）",
)
@app_commands.autocomplete(acgn_user=user_autocomplete)
async def cmd_force_bind(
    interaction: discord.Interaction,
    discord_user_id: str,
    acgn_user: str,
    overwrite: bool = False,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_discord_id = _parse_discord_user_id(discord_user_id)
    if target_discord_id is None:
        await interaction.response.send_message(
            "❌ 請提供有效的 Discord User ID（純數字 15～22 位，或直接 `@提及`）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(acgn_user)
    acgn_name = await _resolve_acgn_account_name(uid)
    if not acgn_name:
        await interaction.followup.send(
            f"❌ 找不到 ACGN 帳號 `{uid}`，請確認 ACGN User ID 或個人頁網址是否正確。",
            ephemeral=True,
        )
        return

    status, conflicts = await bot._run_db(bot.store.force_bind_account, 
        discord_user_id=target_discord_id,
        acgn_user_id=uid,
        acgn_user_name=acgn_name,
        overwrite=overwrite,
    )
    if status != "ok":
        conflict_lines = [
            f"• Discord：<@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ ACGN：**{b.acgn_user_name}** (`{b.acgn_user_id}`)"
            for b in conflicts
        ]
        await interaction.followup.send(
            "⛔ 偵測到既有綁定衝突（未啟用 `overwrite=True`）：\n"
            + "\n".join(conflict_lines)
            + "\n若確認要覆蓋，請將 `overwrite` 設為 `True` 後重新執行。",
            ephemeral=True,
        )
        return

    bot._pending_binds.pop(target_discord_id, None)
    await bot._run_db(bot.store.upsert_user, user_id=uid, name=acgn_name)
    desc_lines = [
        f"• Discord：<@{target_discord_id}> (`{target_discord_id}`)",
        f"• ACGN：**{acgn_name}** (`{uid}`)",
    ]
    if conflicts:
        replaced_txt = "\n".join(
            f"  - <@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ **{b.acgn_user_name}** (`{b.acgn_user_id}`)"
            for b in conflicts
        )
        desc_lines.append(f"• 已覆蓋舊綁定（`{len(conflicts)}` 筆）：\n{replaced_txt}")
    embed = discord.Embed(
        title="🔗 已完成強制帳號綁定",
        description="\n".join(desc_lines),
        color=discord.Color.green(),
    )
    _set_timed_footer(embed)
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(
    name="force_unbind",
    description="強制解除指定 Discord 或 ACGN 帳號的綁定紀錄（限 Bot 擁有者／管理員）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    target="從選單挑選，或直接輸入 Discord User ID／@提及、ACGN User ID 或個人頁網址",
)
@app_commands.autocomplete(target=bound_account_autocomplete)
async def cmd_force_unbind(
    interaction: discord.Interaction,
    target: str,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    raw = target.strip()
    if not raw:
        await interaction.response.send_message(
            "❌ 請提供要強制解綁的 Discord User ID、@提及，或 ACGN User ID／個人頁網址。",
            ephemeral=True,
        )
        return

    removed_records = []
    discord_id = _parse_discord_user_id(raw)
    if discord_id is not None:
        existing = await bot._run_db(bot.store.get_bound_account, discord_id)
        if existing is not None and (await bot._run_db(bot.store.unbind_account, discord_id)):
            removed_records.append(existing)

    if not removed_records:
        acgn_id = _normalize_user_id_input(raw)
        if acgn_id:
            removed_records = await bot._run_db(bot.store.unbind_by_acgn_user_id, acgn_id)

    if not removed_records:
        await interaction.response.send_message(
            f"ℹ️ 找不到與 `{raw}` 相符的帳號綁定紀錄。",
            ephemeral=True,
        )
        return

    lines = [
        f"• Discord：<@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ ACGN：**{b.acgn_user_name}** (`{b.acgn_user_id}`)"
        for b in removed_records
    ]
    embed = discord.Embed(
        title=f"🔓 已強制解除帳號綁定（共 {len(removed_records)} 筆）",
        description="\n".join(lines),
        color=discord.Color.green(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(embed=embed, ephemeral=True)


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
            )
            money = int(r.get("money") or 0)
            stocks_val = int(r.get("stocksValue") or 0)
            total = money + stocks_val
            lines.append(
                f"{idx}. [{uname}]({BASE_URL}/accountInfo/{uid}) — 總財富 **`${fmt_num(total)}`**"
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

        # Row 0：五張排行榜切換按鈕
        btn_specs = [
            ("profit", "營利排行"),
            ("price", "熱門排行"),
            ("value", "市值排行"),
            ("capital", "資本額排行"),
            ("wealth", "大富翁排行"),
        ]
        for key, label in btn_specs:
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary if key == active_tab else discord.ButtonStyle.secondary,
                row=0,
            )
            btn.callback = self._make_tab_callback(key)
            self.add_item(btn)

        # Row 1：上下頁翻閱後續排名按鈕
        btn_prev = discord.ui.Button(
            label="◀️ 上一頁",
            style=discord.ButtonStyle.secondary,
            disabled=(self.page <= 0),
            row=1,
        )
        btn_prev.callback = self._make_page_callback(self.page - 1)
        self.add_item(btn_prev)

        btn_indicator = discord.ui.Button(
            label=f"第 {self.page + 1} / {self.total_pages} 頁",
            style=discord.ButtonStyle.secondary,
            disabled=True,
            row=1,
        )
        self.add_item(btn_indicator)

        btn_next = discord.ui.Button(
            label="下一頁 ▶️",
            style=discord.ButtonStyle.secondary,
            disabled=(self.page >= self.total_pages - 1),
            row=1,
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


@bot.tree.command(
    name="season_report",
    description="查看最新一期商業季度報告（營利、股價、市值、資本額與大富翁五榜切換）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(board="選填：預設開啟哪一張排行榜（預設為營利排行）")
@app_commands.choices(
    board=[
        app_commands.Choice(name="公司營利排行", value="profit"),
        app_commands.Choice(name="熱門交易排行", value="price"),
        app_commands.Choice(name="公司市值排行", value="value"),
        app_commands.Choice(name="公司資本額排行", value="capital"),
        app_commands.Choice(name="玩家財富排行（大富翁）", value="wealth"),
    ]
)
@app_commands.checks.cooldown(1, 10.0)
async def cmd_season_report(
    interaction: discord.Interaction,
    board: app_commands.Choice[str] | None = None,
) -> None:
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
    ) -> None:
        super().__init__(timeout=300)
        self.round_info = round_info
        self.companies = companies
        self.active_tab = active_tab
        self.user_map = user_map or {}
        self.wealth_data = wealth_data

        btn_specs = [
            ("totalValue", "總市值前 3"),
            ("lastPrice", "股價前 3"),
            ("profit", "營利前 3"),
            ("capital", "資本額前 3"),
            ("wealth", "玩家財富前 3"),
        ]
        for key, label in btn_specs:
            btn = discord.ui.Button(
                label=label,
                style=discord.ButtonStyle.primary if key == active_tab else discord.ButtonStyle.secondary,
                row=0,
            )
            btn.callback = self._make_callback(key)
            self.add_item(btn)

    def _make_callback(self, target_tab: str):
        async def _callback(interaction: discord.Interaction) -> None:
            embeds = build_museum_top3_embeds(
                self.round_info,
                self.companies,
                sort_key=target_tab,
                user_map=self.user_map,
                wealth_data=self.wealth_data,
            )
            view = MuseumTop3View(
                self.round_info,
                self.companies,
                active_tab=target_tab,
                user_map=self.user_map,
                wealth_data=self.wealth_data,
            )
            await interaction.response.edit_message(embeds=embeds, view=view)

        return _callback


@bot.tree.command(
    name="museum_top3",
    description="查看 ACGN 股市歷史博物館各賽季歷史前 3 名（總市值／股價／營利／資本額／玩家財富）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    round="選填：從下拉選單選取歷史賽季（留空預設顯示最新一期歷史賽季）",
)
@app_commands.autocomplete(round=museum_round_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_top3(
    interaction: discord.Interaction,
    round: str | None = None,
) -> None:
    await interaction.response.defer()
    try:
        rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
        bot.museum_rounds = rounds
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

    embeds = build_museum_top3_embeds(
        round_info,
        companies,
        sort_key="totalValue",
        user_map=user_map,
        wealth_data=wealth_data,
    )
    view = MuseumTop3View(
        round_info,
        companies,
        active_tab="totalValue",
        user_map=user_map,
        wealth_data=wealth_data,
    )
    await interaction.followup.send(embeds=embeds, view=view)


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


def _is_subsequence(needle: str, haystack: str) -> bool:
    """檢查 needle 是否依字元順序出現在 haystack 中（跳字模糊比對）。"""
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _score_museum_company_match(company: dict, query: str) -> float:
    """
    計算博物館公司與查詢字串的模糊比對分數（0 表示不符）：
    1000: 精確 ID
     950: 精確公司名稱
     850: 公司名稱前綴符合
     700: 公司名稱包含關鍵字（或全部空白分詞皆命中公司名）
     550: 標籤／別名包含關鍵字（或全部空白分詞命中公司名＋標籤）
     400: 公司名稱跳字順序匹配（例如「春穹」→「春日野穹」）
     100~350: SequenceMatcher 編輯相似度（處理錯字／漏字）
    """
    kw = query.strip().lower()
    if not kw:
        return 1.0

    cid = str(company.get("_id") or "")
    cid_low = cid.lower()
    cname = str(company.get("companyName") or "")
    cname_low = cname.lower()
    tags_list = [str(t) for t in (company.get("tags") or []) if t]
    tags_joined = " ".join(tags_list).lower()

    if cid == query.strip() or cid_low == kw:
        return 1000.0
    if cname_low == kw:
        return 950.0
    if cname_low.startswith(kw):
        return 850.0
    if kw in cname_low or kw in cid_low:
        return 700.0

    tokens = [t for t in kw.split() if t]
    if len(tokens) > 1 and all(t in cname_low for t in tokens):
        return 700.0

    if kw in tags_joined:
        return 550.0
    combined = f"{cname_low} {tags_joined}"
    if len(tokens) > 1 and all(t in combined for t in tokens):
        return 550.0

    compact_kw = "".join(tokens)
    if len(compact_kw) >= 2 and _is_subsequence(compact_kw, cname_low):
        return 400.0

    best_ratio = difflib.SequenceMatcher(None, kw, cname_low).ratio()
    if best_ratio < 0.55 and tags_list:
        for tag in tags_list[:30]:
            for seg in str(tag).split("/"):
                seg_low = seg.strip().lower()
                if not seg_low:
                    continue
                r = difflib.SequenceMatcher(None, kw, seg_low).ratio()
                if r > best_ratio:
                    best_ratio = r
    if best_ratio >= 0.55:
        return 100.0 + best_ratio * 250.0

    return 0.0


def search_museum_companies_fuzzy(
    companies: list[dict],
    query: str,
    limit: int = 25,
) -> list[dict]:
    """依模糊比對分數（同分依總市值由高到低）回傳符合的博物館公司清單。"""
    kw = query.strip()
    if not kw:
        return sorted(companies, key=lambda c: float(c.get("totalValue") or 0), reverse=True)[:limit]

    scored: list[tuple[float, float, dict]] = []
    for c in companies:
        sc = _score_museum_company_match(c, kw)
        if sc > 0:
            scored.append((sc, float(c.get("totalValue") or 0), c))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:limit]]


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

        btn_profile = discord.ui.Button(
            label="角色簡介",
            style=discord.ButtonStyle.primary if active_tab == "profile" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_profile.callback = self._on_profile
        self.add_item(btn_profile)

        btn_directors = discord.ui.Button(
            label="👥 股東排行",
            style=discord.ButtonStyle.primary if active_tab == "directors" else discord.ButtonStyle.secondary,
            row=0,
        )
        btn_directors.callback = self._on_directors
        self.add_item(btn_directors)

        if active_tab == "directors" and self.directors_total_pages > 1:
            btn_dprev = discord.ui.Button(
                label="◀️ 上頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.directors_page <= 0),
                row=0,
            )
            btn_dprev.callback = self._on_directors_prev
            self.add_item(btn_dprev)

            btn_dnext = discord.ui.Button(
                label="下頁 ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.directors_page >= self.directors_total_pages - 1),
                row=0,
            )
            btn_dnext.callback = self._on_directors_next
            self.add_item(btn_dnext)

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
                    row=1,
                )
                select.callback = self._on_select
                self.add_item(select)

                if self.matches_total_pages > 1:
                    btn_mprev = discord.ui.Button(
                        label="⬅️ 選單上頁",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page <= 0),
                        row=2,
                    )
                    btn_mprev.callback = self._on_matches_prev
                    self.add_item(btn_mprev)

                    btn_mpage = discord.ui.Button(
                        label=f"選單 {self.matches_page + 1}/{self.matches_total_pages}",
                        style=discord.ButtonStyle.secondary,
                        disabled=True,
                        row=2,
                    )
                    self.add_item(btn_mpage)

                    btn_mnext = discord.ui.Button(
                        label="選單下頁 ➡️",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page >= self.matches_total_pages - 1),
                        row=2,
                    )
                    btn_mnext.callback = self._on_matches_next
                    self.add_item(btn_mnext)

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


async def museum_company_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """指定賽季時補全該季公司；留空或選 all 時於已快取的跨賽季清單即時補全（避免超時）。"""
    if bot.is_blacklisted(interaction.user.id):
        return []
    rounds = bot.museum_rounds
    if not rounds:
        return []
    ns_round = getattr(interaction.namespace, "round", None)
    r_raw = str(ns_round).strip().lower() if ns_round else ""
    specific = _resolve_museum_round(rounds, r_raw)

    if specific:
        try:
            companies = await bot.api.get_museum_round_companies(specific["round"], use_cache=True)
        except Exception:
            return []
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

    # 跨賽季即時補全：於背景執行緒串流掃描記憶體＋本地磁碟快取（不佔 RAM、限時 1.4 秒內必回應）
    kw = current.strip().lower()

    def _scan_company_caches_sync() -> tuple[list[tuple[float, int, float, dict, dict]], bool]:
        deadline = time.monotonic() + 1.4
        hits: list[tuple[float, int, float, dict, dict]] = []
        any_loaded = False
        total_r = len(rounds)
        for idx_r, rinfo in enumerate(rounds):
            if time.monotonic() >= deadline:
                break
            key = f"museum:companies:{rinfo['round']}"
            cos = bot.api._get_cached(key)
            if cos is None:
                cos = bot.api._read_museum_disk_sync(key)
            if not cos:
                continue
            any_loaded = True
            rec = total_r - idx_r
            for c in cos:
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
            if (not kw and len(hits) >= 25) or len(hits) >= 80:
                break
        return hits, any_loaded

    scored, any_loaded = await asyncio.to_thread(_scan_company_caches_sync)
    if not any_loaded:
        try:
            latest_cos = await asyncio.wait_for(
                bot.api.get_museum_round_companies(rounds[0]["round"], use_cache=True),
                timeout=1.8,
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
        except Exception:
            return []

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


@bot.tree.command(
    name="museum_stock",
    description="跨賽季模糊查詢 ACGN 股市歷史博物館公司資料（支援名稱／別名／標籤／錯字或貼網址）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    company="輸入公司名稱、別名／作品標籤、ID（支援跨賽季模糊搜尋），或直接貼上博物館公司網址",
    round="選填：指定歷史賽季（留空或選 all 會自動跨全部歷史賽季搜尋；貼網址會自動辨識賽季）",
)
@app_commands.autocomplete(round=museum_round_autocomplete, company=museum_company_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_stock(
    interaction: discord.Interaction,
    company: str,
    round: str | None = None,
) -> None:
    await interaction.response.defer()
    try:
        rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
        bot.museum_rounds = rounds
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


def _score_museum_player_match(uid: str, name: str, kw: str, allow_fuzzy: bool = True) -> float:
    """分層計算博物館玩家名稱／ID 與查詢詞的比對分數（快速子字串優先，必要時才啟用 difflib 容錯）。"""
    q = kw.strip().lower()
    if not q:
        return 0.0
    uid_l = uid.lower()
    name_l = name.lower()
    if q == uid_l or q == name_l:
        return 100.0
    if name_l.startswith(q):
        return 90.0
    if q in name_l:
        return 80.0
    if " " in q:
        tokens = [t for t in q.split() if t]
        if len(tokens) > 1 and all(t in name_l for t in tokens):
            return 75.0
    if not allow_fuzzy:
        return 0.0
    # 長度差距過大直接略過昂貴的序列比對
    if abs(len(name_l) - len(q)) > max(6, len(q)):
        return 0.0
    it = iter(name_l)
    if all(ch in it for ch in q):
        return 62.0
    ratio = difflib.SequenceMatcher(None, q, name_l).ratio()
    if ratio >= 0.60:
        return round(ratio * 60.0, 2)
    return 0.0


def search_museum_players_fuzzy(
    user_map: dict[str, str],
    query: str,
    wealth_rows: list[dict] | None = None,
    limit: int = 25,
) -> list[tuple[str, str]]:
    """依模糊比對分數（同分依最終季報財富由高到低）回傳 [(user_id, name), ...]。"""
    wealth_map = {str(w.get("userId") or ""): float(w.get("totalWealth") or 0) for w in (wealth_rows or [])}
    kw = query.strip()
    if not kw:
        ordered: list[tuple[str, str]] = []
        seen: set[str] = set()
        for w in (wealth_rows or [])[:limit]:
            uid = str(w.get("userId") or "")
            if uid and uid not in seen:
                seen.add(uid)
                ordered.append((uid, str(w.get("name") or user_map.get(uid) or uid)))
        if len(ordered) < limit:
            for uid, uname in user_map.items():
                if uid not in seen:
                    seen.add(uid)
                    ordered.append((uid, uname))
                    if len(ordered) >= limit:
                        break
        return ordered

    scored: list[tuple[float, float, str, str]] = []
    for uid, uname in user_map.items():
        sc = _score_museum_player_match(uid, uname, kw)
        if sc > 0:
            scored.append((sc, wealth_map.get(uid, 0.0), uid, uname))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [(uid, uname) for _, _, uid, uname in scored[:limit]]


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

        if not enriched_stocks:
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
    museum_vac_desc: str | None = None
    if pw.get("isInVacation"):
        museum_vac_desc = "🏖️ **該季結算時處於渡假中**"
        if pw.get("isEndingVacation"):
            museum_vac_desc += "（將於本商業季度結束渡假）"

    embed = discord.Embed(
        title=f"🏛️ 歷史博物館｜{rtitle} 玩家：{uname}",
        url=f"{MUSEUM_BASE_URL}/{rkey}/accountInfo/{user_id}/",
        description=museum_vac_desc,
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


async def search_museum_players_across_rounds(
    rounds: list[dict],
    query: str,
    limit: int | None = None,
    *,
    exact_id_only: bool = False,
    allow_fuzzy: bool = True,
) -> list[tuple[dict, str, str]]:
    """
    跨所有歷史賽季串流搜尋玩家（低記憶體、不卡住事件迴圈）：
    - 第一階段（快速掃描）：O(1) 精確 User ID 與純字串子字串比對；全程包在 Semaphore 內避免同時載入多份大型字典。
    - 第二階段（低優先容錯補查）：僅在所有賽季皆無任何快速命中、且查詢字詞並非 17 碼 Meteor User ID 時，
      以單執行緒分季執行 difflib 容錯比對，徹底避免在 0.25 vCPU 環境下搶佔 GIL 造成 Discord／DDP 逾時斷線。
    """
    kw = query.strip()
    kw_l = kw.lower()
    total_rounds = len(rounds)
    is_meteor_id = (len(kw) == 17 and kw.isalnum()) or kw.startswith("!")
    effective_fuzzy = allow_fuzzy and (not exact_id_only) and (not is_meteor_id)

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
        if fast_hits:
            fast_hits.sort(key=lambda x: x[0], reverse=True)
            return fast_hits[:5]
        return []

    def _scan_fuzzy_sync(rinfo: dict, recency: int, umap: dict[str, str]) -> list[tuple[float, int, dict, str, str]]:
        fuzzy_hits: list[tuple[float, int, dict, str, str]] = []
        for uid, uname in umap.items():
            sc = _score_museum_player_match(uid, uname, kw, allow_fuzzy=True)
            if sc > 0:
                fuzzy_hits.append((sc, recency, rinfo, uid, uname))
        fuzzy_hits.sort(key=lambda x: x[0], reverse=True)
        return fuzzy_hits[:3]

    # 第一階段：控制在 Semaphore(2) 內逐批讀取與快速比對，兼顧速度與 1 GB RAM／0.25 vCPU 穩定度
    sem = asyncio.Semaphore(2)

    async def _scan_one_fast(r_idx: int, rinfo: dict) -> list[tuple[float, int, dict, str, str]]:
        recency = total_rounds - r_idx
        async with sem:
            try:
                umap = await bot.api.get_museum_round_users(rinfo["round"], use_cache=True)
            except Exception:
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
            try:
                umap = await bot.api.get_museum_round_users(rinfo["round"], use_cache=True)
            except Exception:
                continue
            if not umap:
                continue
            hits = await asyncio.to_thread(_scan_fuzzy_sync, rinfo, recency, umap)
            if hits:
                merged.extend(hits)
            await asyncio.sleep(0.02)

    merged.sort(key=lambda item: (item[0], item[1]), reverse=True)
    final_items = merged[:limit] if limit is not None else merged
    return [(rinfo, uid, uname) for _, _, rinfo, uid, uname in final_items]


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
    ) -> None:
        super().__init__(timeout=300)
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

        if self.total_pages > 1:
            btn_prev = discord.ui.Button(
                label="◀️ 上一頁",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page <= 0),
                row=0,
            )
            btn_prev.callback = self._on_prev
            self.add_item(btn_prev)

            btn_next = discord.ui.Button(
                label="下一頁 ▶️",
                style=discord.ButtonStyle.secondary,
                disabled=(self.page >= self.total_pages - 1),
                row=0,
            )
            btn_next.callback = self._on_next
            self.add_item(btn_next)

        btn_current_season = discord.ui.Button(
            label="📊 查詢本賽季資料",
            style=discord.ButtonStyle.secondary,
            row=0,
        )
        btn_current_season.callback = self._on_current_season
        self.add_item(btn_current_season)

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
                    row=1,
                )
                sel.callback = self._on_select
                self.add_item(sel)

                if self.matches_total_pages > 1:
                    btn_mprev = discord.ui.Button(
                        label="⬅️ 選單上頁",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page <= 0),
                        row=2,
                    )
                    btn_mprev.callback = self._on_matches_prev
                    self.add_item(btn_mprev)

                    btn_mpage = discord.ui.Button(
                        label=f"選單 {self.matches_page + 1}/{self.matches_total_pages}",
                        style=discord.ButtonStyle.secondary,
                        disabled=True,
                        row=2,
                    )
                    self.add_item(btn_mpage)

                    btn_mnext = discord.ui.Button(
                        label="選單下頁 ➡️",
                        style=discord.ButtonStyle.secondary,
                        disabled=(self.matches_page >= self.matches_total_pages - 1),
                        row=2,
                    )
                    btn_mnext.callback = self._on_matches_next
                    self.add_item(btn_mnext)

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
        await interaction.response.defer(thinking=True)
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
            view=HoldingsActionView(self.selected_uid, limit=10),
        )

    async def _on_select(self, interaction: discord.Interaction) -> None:
        picked_key = interaction.data["values"][0]
        picked_rkey, picked_uid = picked_key.split(":", 1)
        picked_rinfo = next(
            (rinfo for rinfo, uid, _ in self.matches if rinfo["round"] == picked_rkey and uid == picked_uid),
            self.round_info,
        )

        await interaction.response.defer()
        if picked_rkey != self.round_info["round"]:
            companies, user_map, wealth_data, player_detail = await asyncio.gather(
                bot.api.get_museum_round_companies(picked_rkey, use_cache=True),
                bot.api.get_museum_round_users(picked_rkey, use_cache=True),
                bot.api.get_museum_round_wealth_rank(picked_rkey, use_cache=True),
                bot.api.get_museum_player_detail(picked_rkey, picked_uid, use_cache=True),
            )
        else:
            companies, user_map, wealth_data = self.companies, self.user_map, self.wealth_data
            player_detail = await bot.api.get_museum_player_detail(picked_rkey, picked_uid, use_cache=True)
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
        )
        await interaction.edit_original_response(embed=embed, view=new_view)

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
        rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
        bot.museum_rounds = rounds
        if not rounds:
            return []
        ns_round = getattr(interaction.namespace, "round", None)
        r_raw = str(ns_round).strip().lower() if ns_round else ""
        specific = _resolve_museum_round(rounds, r_raw)

        if specific:
            user_map = await bot.api.get_museum_round_users(specific["round"], use_cache=True)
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

        # 於背景執行緒串流掃描記憶體＋本地磁碟快取（純字串比對、不佔 RAM、限時 1.4 秒內必回應）
        kw = current.strip().lower()

        def _scan_player_caches_sync() -> tuple[list[tuple[float, int, dict, str, str]], bool]:
            deadline = time.monotonic() + 1.4
            hits: list[tuple[float, int, dict, str, str]] = []
            any_loaded = False
            total_r = len(rounds)
            for idx_r, rinfo in enumerate(rounds):
                if time.monotonic() >= deadline:
                    break
                key = f"museum:users:{rinfo['round']}"
                umap = bot.api._get_cached(key)
                if umap is None:
                    umap = bot.api._read_museum_disk_sync(key)
                if not umap:
                    continue
                any_loaded = True
                rec = total_r - idx_r
                for uid, uname in umap.items():
                    if not kw:
                        hits.append((1.0, rec, rinfo, uid, uname))
                        if len(hits) >= 25:
                            break
                        continue
                    sc = _score_museum_player_match(uid, uname, kw, allow_fuzzy=False)
                    if sc > 0:
                        hits.append((sc, rec, rinfo, uid, uname))
                if (not kw and len(hits) >= 25) or len(hits) >= 80:
                    break
            return hits, any_loaded

        scored, any_loaded = await asyncio.to_thread(_scan_player_caches_sync)
        if not any_loaded:
            latest_u = await asyncio.wait_for(
                bot.api.get_museum_round_users(rounds[0]["round"], use_cache=True),
                timeout=1.8,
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


@bot.tree.command(
    name="museum_player",
    description="跨賽季模糊查詢 ACGN 股市歷史博物館玩家資料（財富排行、董事長／經理紀錄）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    player="選填：輸入玩家名稱、User ID 或貼上玩家網址（留空則查詢已綁定帳號）",
    round="選填：指定歷史賽季（留空或選 all 會自動跨全部歷史賽季搜尋；貼博物館網址會自動辨識賽季）",
)
@app_commands.autocomplete(round=museum_round_autocomplete, player=museum_player_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_player(
    interaction: discord.Interaction,
    player: str | None = None,
    round: str | None = None,
) -> None:
    raw_query = (player or "").strip()
    url_rkey: str | None = None
    bound_fallback_name: str | None = None
    if raw_query:
        parsed_links = extract_acgn_links(raw_query)
        for kind, val in parsed_links:
            if kind == "museum_player":
                url_rkey, raw_query = val.split(":", 1)
                break
            if kind == "player":
                raw_query = val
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

    await interaction.response.defer()
    try:
        rounds = bot.museum_rounds or await bot.api.get_museum_rounds(use_cache=True)
        bot.museum_rounds = rounds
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
            companies, user_map, wealth_data = await asyncio.gather(
                bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                bot.api.get_museum_round_users(round_info["round"], use_cache=True),
                bot.api.get_museum_round_wealth_rank(round_info["round"], use_cache=True),
            )
            wealth_rows = (wealth_data or {}).get("rows") or []
            if raw_query in user_map:
                raw_matches = [(raw_query, user_map[raw_query])]
            else:
                raw_matches = search_museum_players_fuzzy(user_map, raw_query, wealth_rows=wealth_rows, limit=25)
                if not raw_matches and bound_fallback_name:
                    raw_matches = search_museum_players_fuzzy(
                        user_map, bound_fallback_name, wealth_rows=wealth_rows, limit=25
                    )
            if not raw_matches:
                await interaction.followup.send(
                    f"在歷史博物館 **{round_info['title']}** 中找不到符合「`{raw_query}`」的玩家。"
                )
                return

            matches = [(round_info, uid, uname) for uid, uname in raw_matches]
            first_uid = matches[0][1]
            player_detail = await bot.api.get_museum_player_detail(
                round_info["round"], first_uid, use_cache=True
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
            )
            content = (
                f"共找到 `{len(matches)}` 位相近歷史玩家，已顯示最接近結果（可用下方選單切換）："
                if len(matches) > 1
                else None
            )
            await interaction.followup.send(content=content, embed=embed, view=view)
            return

        # 跨全部歷史賽季模糊搜尋模式
        matches = await search_museum_players_across_rounds(rounds, raw_query, limit=None)
        if not matches and bound_fallback_name:
            matches = await search_museum_players_across_rounds(rounds, bound_fallback_name, limit=None)
        if not matches:
            await interaction.followup.send(
                f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到符合「`{raw_query}`」的玩家。"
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
        )
        content = (
            f"跨賽季共找到 `{len(matches)}` 筆相近歷史玩家（涵蓋 `{matched_rounds_cnt}` 個歷史賽季），已顯示最新／最接近結果："
            if len(matches) > 1
            else None
        )
        await interaction.followup.send(content=content, embed=embed, view=view)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢歷史博物館玩家", exc), ephemeral=True)
        return

@bot.tree.context_menu(name="解析 ACGN 連結")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_parse_acgn_links(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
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


def _parse_yes_no_flag(raw: str | None, default: bool = True) -> bool:
    val = (raw or "").strip().lower()
    if not val:
        return default
    if val in ("n", "no", "false", "0", "否", "不", "不要", "保留"):
        return False
    if val in ("y", "yes", "true", "1", "是", "要", "清除"):
        return True
    return default


class BlacklistReasonModal(discord.ui.Modal):
    """透過右鍵／長按「應用程式 → 管理 Bot 黑名單」彈出的封鎖原因輸入視窗。"""

    def __init__(
        self,
        target: discord.abc.User,
        *,
        is_update: bool = False,
        current_reason: str = "",
    ) -> None:
        super().__init__(
            title="✏️ 更新黑名單封鎖原因" if is_update else "🚫 加入 Bot 全域黑名單"
        )
        self.target = target
        self.is_update = is_update
        self.reason_input: discord.ui.TextInput = discord.ui.TextInput(
            label=f"封鎖對象：{target.display_name[:35]}（原因選填）",
            placeholder="輸入封鎖原因備註（最多 200 字，留空亦可）",
            default=current_reason[:200],
            required=False,
            max_length=200,
            style=discord.TextStyle.short,
        )
        self.add_item(self.reason_input)
        self.clear_subs_input: discord.ui.TextInput | None = None
        if not is_update:
            self.clear_subs_input = discord.ui.TextInput(
                label="是否一併清除該使用者跨伺服器既有訂閱？（是／否）",
                placeholder="輸入 是 或 否（預設為 是）",
                default="是",
                required=False,
                max_length=10,
                style=discord.TextStyle.short,
            )
            self.add_item(self.clear_subs_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return

        target_id = int(self.target.id)
        if (bot.user is not None and target_id == bot.user.id) or await bot.is_bot_owner(target_id):
            await interaction.response.send_message(
                "⛔ 無法將 Bot 或 Bot 擁有者／管理員加入黑名單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        clean_reason = str(self.reason_input.value or "").strip()[:200]
        clear_subs = (
            _parse_yes_no_flag(str(self.clear_subs_input.value or ""), default=True)
            if self.clear_subs_input is not None
            else False
        )
        is_new, removed_subs = await bot.add_user_to_blacklist_and_sync(
            target_id,
            reason=clean_reason,
            added_by=interaction.user.id,
            clear_subs=clear_subs,
        )

        user_label = f"<@{target_id}>（{self.target.display_name} / `{target_id}`）"
        status_title = "🚫 已加入 Bot 全域黑名單" if is_new else "🚫 已更新黑名單備註"
        desc_lines = [
            f"• 對象：{user_label}",
            "• 生效範圍：跨所有伺服器、私訊與個人安裝（禁止指令、按鈕選單、下拉補全與 `@Bot` 預覽）",
            f"• 原因：`{clean_reason}`" if clean_reason else "• 原因：未填寫",
        ]
        if not self.is_update:
            desc_lines.append(
                f"• 既有訂閱清理：已清除 `{removed_subs}` 筆跨伺服器訂閱"
                if clear_subs
                else "• 既有訂閱清理：未啟用（保留既有訂閱）"
            )
        embed = discord.Embed(
            title=status_title,
            description="\n".join(desc_lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.followup.send(embed=embed, ephemeral=True)


class BlacklistManageView(discord.ui.View):
    """對象已在黑名單中時，提供一鍵移出或修改原因的私密管理面板。"""

    def __init__(self, target: discord.abc.User, current_reason: str = "") -> None:
        super().__init__(timeout=180)
        self.target = target
        self.current_reason = current_reason

    @discord.ui.button(label="✅ 移出黑名單", style=discord.ButtonStyle.success)
    async def remove_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        target_id = int(self.target.id)
        removed = await bot._run_db(bot.store.remove_blacklisted_user, target_id)
        bot.blacklisted_user_ids.discard(target_id)
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if removed:
            embed = discord.Embed(
                title="✅ 已移出 Bot 全域黑名單",
                description=f"已解除 <@{target_id}>（{self.target.display_name} / `{target_id}`）的封鎖，該使用者現已可正常使用 Bot 功能。",
                color=discord.Color.green(),
            )
        else:
            embed = discord.Embed(
                title="ℹ️ 目前不在黑名單中",
                description=f"<@{target_id}> (`{target_id}`) 先前已被移出黑名單。",
                color=discord.Color.blurple(),
            )
        _set_timed_footer(embed)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="✏️ 修改原因", style=discord.ButtonStyle.secondary)
    async def edit_reason_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            BlacklistReasonModal(
                self.target,
                is_update=True,
                current_reason=self.current_reason,
            )
        )


@bot.tree.context_menu(name="管理 Bot 黑名單")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_manage_blacklist(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_id = int(member.id)
    if bot.user is not None and target_id == bot.user.id:
        await interaction.response.send_message(
            "⛔ 無法將 Bot 本身加入黑名單。",
            ephemeral=True,
        )
        return
    if await bot.is_bot_owner(target_id):
        await interaction.response.send_message(
            "⛔ 無法將 Bot 擁有者／管理員加入黑名單。",
            ephemeral=True,
        )
        return

    existing = await bot._run_db(bot.store.get_blacklisted_user, target_id)
    if existing is None:
        await interaction.response.send_modal(BlacklistReasonModal(member))
        return

    reason_txt = f"`{existing.reason}`" if existing.reason else "未填寫"
    by_txt = f"<@{existing.added_by}>" if existing.added_by else "未知"
    embed = discord.Embed(
        title="🚫 此使用者已在 Bot 全域黑名單中",
        description=(
            f"• 對象：<@{target_id}>（{member.display_name} / `{target_id}`）\n"
            f"• 原因：{reason_txt}\n"
            f"• 操作者：{by_txt}（<t:{int(existing.created_at)}:f>）\n\n"
            "可點擊下方按鈕移出黑名單或修改封鎖原因。"
        ),
        color=discord.Color.red(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(
        embed=embed,
        view=BlacklistManageView(member, current_reason=existing.reason),
        ephemeral=True,
    )


class ForceUnbindConfirmView(discord.ui.View):
    """透過右鍵／長按「應用程式 → 強制解除 ACGN 綁定」彈出的二次確認面板。"""

    def __init__(self, target: discord.abc.User, acgn_user_id: str, acgn_user_name: str) -> None:
        super().__init__(timeout=120)
        self.target = target
        self.acgn_user_id = acgn_user_id
        self.acgn_user_name = acgn_user_name

    def _disable_all(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True

    @discord.ui.button(label="🔓 確認強制解綁", style=discord.ButtonStyle.danger)
    async def confirm_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        target_id = int(self.target.id)
        removed = await bot._run_db(bot.store.unbind_account, target_id)
        self._disable_all()
        if removed:
            embed = discord.Embed(
                title="🔓 已強制解除帳號綁定",
                description=(
                    f"• Discord：<@{target_id}>（{self.target.display_name} / `{target_id}`）\n"
                    f"• ACGN：**{self.acgn_user_name}** (`{self.acgn_user_id}`)"
                ),
                color=discord.Color.green(),
            )
        else:
            embed = discord.Embed(
                title="ℹ️ 目前已無綁定紀錄",
                description=f"<@{target_id}> (`{target_id}`) 先前已解除綁定。",
                color=discord.Color.blurple(),
            )
        _set_timed_footer(embed)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="❌ 取消", style=discord.ButtonStyle.secondary)
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        self._disable_all()
        await interaction.response.edit_message(
            content="已取消強制解綁操作。",
            embed=None,
            view=self,
        )


@bot.tree.context_menu(name="強制解除 ACGN 綁定")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_force_unbind(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_id = int(member.id)
    existing = await bot._run_db(bot.store.get_bound_account, target_id)
    if existing is None:
        await interaction.response.send_message(
            f"ℹ️ <@{target_id}>（{member.display_name} / `{target_id}`）目前尚未綁定任何 ACGN 帳號。",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title="⚠️ 確認強制解除 ACGN 帳號綁定？",
        description=(
            f"• Discord：<@{target_id}>（{member.display_name} / `{target_id}`）\n"
            f"• 已綁定 ACGN：**{existing.acgn_user_name}** (`{existing.acgn_user_id}`)\n"
            f"• 綁定時間：<t:{int(existing.updated_at)}:f>\n\n"
            "解除後該 ACGN 帳號將可重新被綁定。"
        ),
        color=discord.Color.orange(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(
        embed=embed,
        view=ForceUnbindConfirmView(member, existing.acgn_user_id, existing.acgn_user_name),
        ephemeral=True,
    )


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    if isinstance(error, app_commands.CheckFailure) and interaction.response.is_done():
        return
    if isinstance(error, app_commands.CommandOnCooldown):
        msg = f"指令冷卻中，請在 `{error.retry_after:.1f}` 秒後再試。"
    else:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] Slash command error: %s", err_id, error)
        msg = f"執行指令時發生未預期錯誤，請稍後再試（錯誤代碼：`{err_id}`）。"

    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


if __name__ == "__main__":
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        raise SystemExit("請先設定環境變數 DISCORD_BOT_TOKEN（或在 .env 中填入）。")
    bot.run(token)