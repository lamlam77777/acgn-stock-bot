"""
ACGN Stock Meteor DDP 與 HTTP 非同步客戶端模組。

主要功能：
- ACGNStockClient   : 透過 Meteor DDP / HTTP 查詢公司詳情（含經理人競選票數）、即時買賣單、股東持股、
                      個人資產／稅務／VIP 頭銜、本季已購產品（userOwnedProducts）與購買消費明細（accountInfoLog）、
                      董事長／經理職位、商業季報排行、系統市場事件變數、金管會／系統權限身分，
                      以及歷史博物館（museum.acgn-stock.com）賽季清單、公司清單、玩家對照表、最終季報大富翁排行、歷史持股明細、角色簡介（Discord Markdown 還原）與記憶體／本地漸進式磁碟快取。
- DDPRealtimeWatcher: 維持單一持久 WebSocket 長連線，即時監聽股價、雙軌掛單（companyOrders＋companyLog）、
                      成交紀錄、新創計畫與系統市場事件（variables）變動，避免重複訂閱觸發伺服器限流。
- 連結擷取與估算工具: extract_acgn_links / extract_museum_company_link 網址解析、calculate_pe_ratios VIP 加權分紅估算，
                      以及 get_vip_thresholds / estimate_next_season_capital 官方 VIP 門檻與增資估算公式。

對應開源專案：
- https://github.com/ACGN-stock/acgn-stock
- https://github.com/erase2004/acgn-stock-museum
"""

from __future__ import annotations

import asyncio
import gzip
import html
import json
import logging
import math
import os
import random
import re
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse
from typing import Any, Awaitable, Callable

import aiohttp
import websockets
try:
    from websockets.exceptions import ConnectionClosed
except ImportError:  # pragma: no cover - 離線測試使用精簡 websockets stub 時的相容退路
    ConnectionClosed = getattr(websockets, "ConnectionClosed", OSError)

DDP_URL = "wss://acgn-stock.com/websocket"
BASE_URL = "https://acgn-stock.com"
DDP_WS_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MUSEUM_BASE_URL = "https://museum.acgn-stock.com"
MUSEUM_ALLOWED_HOST = "museum.acgn-stock.com"


def validate_museum_url(
    raw_url: str,
    *,
    base_url: str = MUSEUM_BASE_URL,
    allowed_hosts: tuple[str, ...] = (MUSEUM_ALLOWED_HOST,),
) -> str | None:
    """驗證博物館目標網址僅限白名單 HTTPS 主機（預設 museum.acgn-stock.com，防止 SSRF 與惡意重導向）。"""
    candidate = (raw_url or "").strip()
    if not candidate:
        return None
    try:
        resolved = urljoin(base_url, candidate)
        parsed = urlparse(resolved)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https":
        return None
    allowed_set = {h.lower() for h in allowed_hosts}
    if (parsed.hostname or "").lower() not in allowed_set:
        return None
    if port not in (None, 443):
        return None
    if parsed.username or parsed.password:
        return None
    return resolved

ACGN_LINK_RE = re.compile(
    r"https?://(?:www\.)?acgn-stock\.com/"
    r"(company/detail|accountInfo|foundation/view)/([A-Za-z0-9_-]{6,32})",
    re.IGNORECASE,
)

MUSEUM_LINK_RE = re.compile(
    r"https?://museum\.acgn-stock\.com/(round\d+)"
    r"(?:/(company/detail|accountInfo)/([A-Za-z0-9_-]{6,32})"
    r"|/(seasonalReport)(?:/[^\s<>)\]]*)?"
    r"|/?(?=$|[\s<>)\]#?]))",
    re.IGNORECASE,
)


def extract_acgn_links(text: str) -> list[tuple[str, str]]:
    """
    從文字中擷取 acgn-stock.com（公司／玩家／新創）與 museum.acgn-stock.com（歷史公司／歷史玩家／賽季季報）連結，
    依出現順序回傳去重後的 (kind, item_id) 清單。
    """
    if not text:
        return []
    raw_matches: list[tuple[int, str, str]] = []
    for match in ACGN_LINK_RE.finditer(text):
        path = match.group(1).lower()
        item_id = match.group(2)
        if path == "company/detail":
            kind = "company"
        elif path == "accountinfo":
            kind = "player"
        else:
            kind = "foundation"
        raw_matches.append((match.start(), kind, item_id))

    for match in MUSEUM_LINK_RE.finditer(text):
        rkey = match.group(1).lower()
        sub = (match.group(2) or "").lower()
        sub_id = match.group(3) or ""
        if sub == "company/detail" and sub_id:
            raw_matches.append((match.start(), "museum_company", f"{rkey}:{sub_id}"))
        elif sub == "accountinfo" and sub_id:
            raw_matches.append((match.start(), "museum_player", f"{rkey}:{sub_id}"))
        else:
            raw_matches.append((match.start(), "museum_round", rkey))

    raw_matches.sort(key=lambda x: x[0])
    seen: set[tuple[str, str]] = set()
    results: list[tuple[str, str]] = []
    for _, kind, item_id in raw_matches:
        pair = (kind, item_id)
        if pair not in seen:
            seen.add(pair)
            results.append(pair)
    return results


def extract_acgn_company_id(text: str) -> str | None:
    """從文字或網址中擷取第一個公司（或已上市新創）ID。"""
    for kind, item_id in extract_acgn_links(text):
        if kind in ("company", "foundation"):
            return item_id
    return None


def extract_acgn_user_id(text: str) -> str | None:
    """從文字或網址中擷取第一個玩家帳號 ID。"""
    for kind, item_id in extract_acgn_links(text):
        if kind == "player":
            return item_id
    return None


MUSEUM_COMPANY_LINK_RE = re.compile(
    r"https?://museum\.acgn-stock\.com/(round\d+)/company/detail/([A-Za-z0-9_-]{6,32})",
    re.IGNORECASE,
)


def extract_museum_company_link(text: str) -> tuple[str, str] | None:
    """從博物館公司網址擷取 (round_key, company_id)。"""
    if not text:
        return None
    m = MUSEUM_COMPANY_LINK_RE.search(text)
    if not m:
        return None
    return m.group(1).lower(), m.group(2)


def _decode_astro_props(val: Any) -> Any:
    """還原 Astro island 序列化格式（[0, value] 與 [1, list]）。"""
    if isinstance(val, list) and len(val) == 2 and isinstance(val[0], int):
        tag, inner = val
        if tag == 0:
            if isinstance(inner, dict):
                return {k: _decode_astro_props(v) for k, v in inner.items()}
            return inner
        if tag == 1 and isinstance(inner, list):
            return [_decode_astro_props(x) for x in inner]
        return inner
    if isinstance(val, dict):
        return {k: _decode_astro_props(v) for k, v in val.items()}
    return val


def _html_to_discord_markdown(raw_html: str) -> str:
    """將博物館角色簡介的 Markdown 渲染 HTML 還原為 Discord 原生支援的 Markdown 格式。"""
    if not raw_html:
        return ""
    text = raw_html

    # 1. 程式碼區塊 <pre><code>...</code></pre>
    text = re.sub(
        r"<pre[^>]*>\s*<code[^>]*>([\s\S]*?)</code>\s*</pre>",
        lambda m: f"\n```\n{m.group(1).strip()}\n```\n",
        text,
        flags=re.IGNORECASE,
    )
    # 2. 行內程式碼 <code>...</code>
    text = re.sub(
        r"<code[^>]*>(.*?)</code>",
        lambda m: f"`{m.group(1)}`" if m.group(1).strip() else "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    # 3. 標題 <h1>~<h6>（Discord 支援 #、##、###）
    for lvl, hashes in ((1, "#"), (2, "##"), (3, "###"), (4, "###"), (5, "###"), (6, "###")):
        text = re.sub(
            rf"<h{lvl}[^>]*>(.*?)</h{lvl}>",
            lambda m, h=hashes: f"\n{h} {m.group(1).strip()}\n",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
    # 4. 粗體、斜體、刪除線
    text = re.sub(
        r"<(?:strong|b)[^>]*>(.*?)</(?:strong|b)>",
        lambda m: f"**{m.group(1).strip()}**" if m.group(1).strip() else "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(
        r"<(?:em|i)[^>]*>(.*?)</(?:em|i)>",
        lambda m: f"*{m.group(1).strip()}*" if m.group(1).strip() else "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(
        r"<(?:del|s)[^>]*>(.*?)</(?:del|s)>",
        lambda m: f"~~{m.group(1).strip()}~~" if m.group(1).strip() else "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    # 5. 圖片與超連結（Discord 禁止 [http...](http...) 偽裝連結，且 URL 含未編碼括號／全形符號會破壞渲染）
    def _clean_md_url(raw_url: str) -> tuple[str, str]:
        """分離誤併入 URL 尾端的全形標點／中文文字，並對括號與空白做安全編碼。"""
        u = html.unescape(raw_url).strip()
        tail = ""
        m_tail = re.search(r"([\s\u3000-\u303f\uff00-\uffef【】《》「」『』，。！？；：、（）].*)$", u)
        if m_tail:
            tail = m_tail.group(1)
            u = u[: m_tail.start()]
        u = (
            u.replace(" ", "%20")
            .replace("(", "%28")
            .replace(")", "%29")
            .replace("<", "%3C")
            .replace(">", "%3E")
        )
        return u, tail

    def _repl_img(m: re.Match) -> str:
        raw_src = m.group(1)
        clean_url, _ = _clean_md_url(raw_src)
        if clean_url.startswith(("http://", "https://")):
            return f"[🖼️ 圖片]({clean_url})"
        return ""

    def _repl_link(m: re.Match) -> str:
        raw_href = m.group(1)
        inner_html = m.group(2)
        clean_href, tail = _clean_md_url(raw_href)
        has_img = bool(re.search(r"<img\b", inner_html, re.IGNORECASE))
        label = html.unescape(re.sub(r"<[^>]+>", "", inner_html)).strip()

        if not clean_href.startswith(("http://", "https://")):
            return label or ""

        # 若連結文字本身就是網址（或與 href 相同），直接輸出裸網址讓 Discord 原生自動連結
        if not label:
            if has_img:
                return f"[🖼️ 圖片]({clean_href}){tail}"
            return f"{clean_href}{tail}"

        clean_label_url, label_tail = _clean_md_url(label) if label.startswith(("http://", "https://")) else ("", "")
        if label.startswith(("http://", "https://")):
            # Discord 封鎖 [http...](http...) 語法，改回裸網址並保留被誤併的尾端文字
            return f"{clean_href}{label_tail or tail}"

        safe_label = re.sub(r"[\r\n]+", " ", label).replace("[", "［").replace("]", "］").strip()
        return f"[{safe_label}]({clean_href}){tail}"

    text = re.sub(
        r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        _repl_link,
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    text = re.sub(
        r'<img[^>]+src=["\']([^"\']+)["\'][^>]*>',
        _repl_img,
        text,
        flags=re.IGNORECASE,
    )
    # 6. 引言 <blockquote>
    def _repl_quote(m: re.Match) -> str:
        inner = re.sub(r"<br\s*/?>", "\n", m.group(1), flags=re.IGNORECASE)
        inner = re.sub(r"</?p[^>]*>", "\n", inner, flags=re.IGNORECASE)
        inner = re.sub(r"<[^>]+>", "", inner)
        qlines = [f"> {ln.strip()}" for ln in inner.splitlines() if ln.strip()]
        return "\n" + "\n".join(qlines) + "\n" if qlines else ""

    text = re.sub(
        r"<blockquote[^>]*>([\s\S]*?)</blockquote>",
        _repl_quote,
        text,
        flags=re.IGNORECASE,
    )
    # 7. 分隔線、清單與換行
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<hr\s*/?>", "\n──────────\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<li[^>]*>", "- ", text, flags=re.IGNORECASE)
    text = re.sub(r"</(?:p|div|li|tr)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)

    lines = [line.rstrip() for line in text.splitlines()]
    cleaned = "\n".join(lines).strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned
def normalize_museum_round_title(title: str, round_num: int | None = None) -> str:
    """
    將博物館賽季標題開頭的十六進制期數前綴（如 (0F)、(11)、(24)）自動轉為十進制（如 (15)、(17)、(36)）。
    具冪等性：若前綴已為對應的十進制數字則保持不變。
    """
    if not title:
        return title
    m = re.match(r"^\(([0-9A-Fa-f]{1,3})\)(\s*.*)$", title.strip())
    if not m:
        return title
    raw_code, rest = m.group(1), m.group(2)
    if round_num is not None and raw_code.isdigit() and int(raw_code) == round_num:
        return f"({round_num:02d}){rest}"
    try:
        dec = int(raw_code, 16)
    except ValueError:
        return title
    return f"({dec:02d}){rest}"


MUSEUM_SITES_TS_URL = "https://raw.githubusercontent.com/erase2004/acgn-stock-museum/main/src/configs/sites.ts"

# 對應 config.js 中的預設營利分配與 VIP 加權參數
INCOME_TAX_RATE_PERCENT = 10.0
EMPLOYEE_VOTING_REWARD_PERCENT = 1.0

VIP_STOCK_BONUS_FACTOR: dict[int, float] = {
    0: 1.00,
    1: 1.02,
    2: 1.05,
    3: 1.10,
    4: 1.25,
    5: 2.00,
}

# 對應 config.js / dbVips.js 的 VIP 產品消費規則常數
VIP_PREVIOUS_SEASON_SCORE_WEIGHT = 0.80
VIP_MAX_SCORE_FACTOR = 1.20


def round_vip_score(x: float) -> float:
    """四捨五入至 VIP 分數小數第 3 位（對應 dbVips.js roundVipScore）。"""
    return round(float(x), 3)


def get_vip_thresholds(capital: float) -> list[float]:
    """依公司資本額計算 Lv.0~Lv.5 的 VIP 分數門檻（對應 dbVips.js getVipThresholds）。"""
    cap = float(capital or 0)
    if cap <= 0:
        return [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    base = ((1487.0 / cap) ** 0.6) * cap
    return [round_vip_score(n * base) for n in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)]


def estimate_next_season_capital(company: dict[str, Any]) -> int:
    """依官方 summarizeAndDistributeProfits.js 規則預估下季增資後的新資本額。"""
    capital = int(company.get("capital") or 0)
    profit = float(company.get("profit") or 0)
    if profit <= 0:
        return capital
    total_profit = round(profit)
    income_tax = min(math.ceil(profit * INCOME_TAX_RATE_PERCENT / 100.0), total_profit)
    remaining = max(0, total_profit - income_tax)
    cap_inc_rate = float(company.get("capitalIncreaseRatePercent") or 0)
    cap_inc = min(math.ceil(profit * cap_inc_rate / 100.0), remaining)
    return capital + cap_inc


@dataclass
class PERatioResult:
    gross_eps: float | None
    net_dps: float | None
    vip_level: int
    vip_factor: float
    effective_total_release: float
    vip_extra_weighted_shares: float
    vip_net_dps: float | None
    director_bonus_rate_percent: float
    pe_list_gross: float | None
    pe_last_gross: float | None
    pe_list_net: float | None
    pe_last_net: float | None
    pe_list_vip: float | None
    pe_last_vip: float | None


def _ejson_date_ms(val: Any) -> int:
    """解析 Meteor EJSON 日期物件 {"$date": ms} 為整數毫秒。"""
    if isinstance(val, dict) and "$date" in val:
        return int(val["$date"])
    if isinstance(val, (int, float)):
        return int(val)
    return 0


def estimate_vip_extra_shares(
    vips: list[dict[str, Any]] | None,
    directors: list[dict[str, Any]] | None,
) -> float:
    """
    依公司 VIP 列表與股東持股列表估算 VIP 加權產生的額外虛擬股數：
    sum((stockBonusFactor[level] - 1.0) * stocks)
    """
    if not vips or not directors:
        return 0.0

    vip_level_by_user: dict[str, int] = {}
    for v in vips:
        uid = v.get("userId")
        lvl = int(v.get("level") or 0)
        if uid and lvl > 0:
            vip_level_by_user[uid] = max(vip_level_by_user.get(uid, 0), min(lvl, 5))

    extra = 0.0
    for d in directors:
        uid = d.get("userId")
        if uid in vip_level_by_user:
            lvl = vip_level_by_user[uid]
            factor = VIP_STOCK_BONUS_FACTOR.get(lvl, 1.0)
            extra += float(d.get("stocks") or 0) * (factor - 1.0)
    return extra


def calculate_pe_ratios(
    company: dict[str, Any],
    vip_level: int = 0,
    vip_extra_weighted_shares: float = 0.0,
) -> PERatioResult:
    """
    計算公司帳面本益比、未加權分紅本益比，以及計入 VIP 股權加權後的預估分紅與本益比。
    """
    vip_level = max(0, min(5, int(vip_level)))
    vip_factor = VIP_STOCK_BONUS_FACTOR[vip_level]

    list_price = float(company.get("listPrice") or 0)
    last_price = float(company.get("lastPrice") or 0)
    profit = float(company.get("profit") or 0)
    total_release = float(company.get("totalRelease") or 0)
    effective_total_release = total_release + max(0.0, float(vip_extra_weighted_shares))

    manager_bonus = float(company.get("managerBonusRatePercent", 5))
    employee_bonus = float(company.get("employeeBonusRatePercent", 5))
    capital_increase = float(company.get("capitalIncreaseRatePercent", 3))

    director_bonus_pct = max(
        0.0,
        100.0
        - INCOME_TAX_RATE_PERCENT
        - EMPLOYEE_VOTING_REWARD_PERCENT
        - manager_bonus
        - employee_bonus
        - capital_increase,
    )

    if total_release <= 0 or profit <= 0:
        return PERatioResult(
            gross_eps=0.0 if total_release > 0 else None,
            net_dps=0.0 if total_release > 0 else None,
            vip_level=vip_level,
            vip_factor=vip_factor,
            effective_total_release=effective_total_release,
            vip_extra_weighted_shares=max(0.0, float(vip_extra_weighted_shares)),
            vip_net_dps=0.0 if total_release > 0 else None,
            director_bonus_rate_percent=director_bonus_pct,
            pe_list_gross=None,
            pe_last_gross=None,
            pe_list_net=None,
            pe_last_net=None,
            pe_list_vip=None,
            pe_last_vip=None,
        )

    distributable_profit = profit * (director_bonus_pct / 100.0)
    gross_eps = profit / total_release
    net_dps = distributable_profit / total_release
    vip_net_dps = (
        (distributable_profit * vip_factor) / effective_total_release
        if effective_total_release > 0
        else None
    )

    pe_list_gross = (list_price / gross_eps) if (list_price > 0 and gross_eps > 0) else None
    pe_last_gross = (last_price / gross_eps) if (last_price > 0 and gross_eps > 0) else None
    pe_list_net = (list_price / net_dps) if (list_price > 0 and net_dps > 0) else None
    pe_last_net = (last_price / net_dps) if (last_price > 0 and net_dps > 0) else None
    pe_list_vip = (list_price / vip_net_dps) if (list_price > 0 and vip_net_dps and vip_net_dps > 0) else None
    pe_last_vip = (last_price / vip_net_dps) if (last_price > 0 and vip_net_dps and vip_net_dps > 0) else None

    return PERatioResult(
        gross_eps=gross_eps,
        net_dps=net_dps,
        vip_level=vip_level,
        vip_factor=vip_factor,
        effective_total_release=effective_total_release,
        vip_extra_weighted_shares=max(0.0, float(vip_extra_weighted_shares)),
        vip_net_dps=vip_net_dps,
        director_bonus_rate_percent=director_bonus_pct,
        pe_list_gross=pe_list_gross,
        pe_last_gross=pe_last_gross,
        pe_list_net=pe_list_net,
        pe_last_net=pe_last_net,
        pe_list_vip=pe_list_vip,
        pe_last_vip=pe_last_vip,
    )


def _is_rate_limit_error(err: Any) -> bool:
    """判斷 Meteor DDP nosub 錯誤是否屬於伺服器限流（too-many-requests / 429）。"""
    if isinstance(err, dict):
        code = str(err.get("error") or "").lower()
        reason = str(err.get("reason") or err.get("message") or "").lower()
        if code in ("too-many-requests", "429") or "too many" in reason or "429" in reason or "rate limit" in reason:
            return True
    txt = str(err or "").lower()
    return "too-many-requests" in txt or "too many requests" in txt or "429" in txt


def _is_permanent_nosub_error(err: Any) -> bool:
    """判斷 Meteor DDP nosub 錯誤是否屬於明確的永久性用戶端／權限／查無資料錯誤（無須重試）。"""
    permanent_codes = {"400", "401", "403", "404", "422", "match-error", "validation-error"}
    permanent_keywords = (
        "forbidden",
        "access denied",
        "unauthorized",
        "not found",
        "match failed",
        "invalid",
    )
    if isinstance(err, dict):
        code = str(err.get("error") or "").strip().lower()
        reason = str(err.get("reason") or err.get("message") or "").strip().lower()
        if code in permanent_codes or any(k in reason for k in permanent_keywords):
            return True
    txt = str(err or "").lower()
    return any(k in txt for k in permanent_keywords)


class DDPSubRateLimiter:
    """跨長短連線共用的 DDP 訂閱滑動視窗限流器（預設每 60 秒最多 18 次 sub，低於伺服器 20 次／分上限）。"""

    def __init__(self, max_per_window: int = 18, window_sec: float = 60.0) -> None:
        self.max_per_window = max(1, int(max_per_window))
        self.window_sec = max(1.0, float(window_sec))
        self._timestamps: deque[float] = deque()
        self._lock: asyncio.Lock = asyncio.Lock()

    async def try_acquire(self) -> float:
        """嘗試立即取得 1 次訂閱配額。

        成功時記錄時間戳並回傳 0.0；若目前視窗已滿則不記錄時間戳，回傳建議等待秒數（> 0）。
        """
        async with self._lock:
            now = time.monotonic()
            while self._timestamps and (now - self._timestamps[0]) >= self.window_sec:
                self._timestamps.popleft()
            if len(self._timestamps) < self.max_per_window:
                self._timestamps.append(now)
                return 0.0
            wait_sec = self.window_sec - (now - self._timestamps[0]) + random.uniform(0.1, 0.5)
            return max(0.1, wait_sec)

    async def acquire(self) -> None:
        while True:
            wait_sec = await self.try_acquire()
            if wait_sec <= 0.0:
                return
            await asyncio.sleep(wait_sec)


_SHARED_DDP_SUB_LIMITER = DDPSubRateLimiter(max_per_window=18, window_sec=60.0)



class _MuseumNotFoundError(Exception):
    """單次博物館 HTTP 請求明確回傳 404 Not Found 時使用（避免共享集合跨並行請求污染）。"""


class ACGNStockClient:
    """
    封裝 Meteor DDP 訂閱查詢與簡易 HTTP 端點，內建 TTL 快取與並發限流，
    避免觸發伺服器的 limitSubscription（多數訂閱為每分鐘最多 20 次）。
    """

    def __init__(
        self,
        cache_ttl: float = 45.0,
        timeout: float = 12.0,
        museum_cache_dir: str | os.PathLike[str] | None = None,
        on_rate_limited: Callable[[str, str, str, float], Awaitable[None]] | None = None,
    ) -> None:
        self.cache_ttl = cache_ttl
        self.timeout = timeout
        self.on_rate_limited = on_rate_limited
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._picture_small_map: dict[str, str] = {}
        self._ddp_sem = asyncio.Semaphore(2)
        self._sub_rate_limiter: DDPSubRateLimiter = _SHARED_DDP_SUB_LIMITER
        self._ddp_retry_delay: float = 3.0
        self._http_session: aiohttp.ClientSession | None = None
        self.museum_cache_dir: Path | None = (
            Path(museum_cache_dir).expanduser() if museum_cache_dir else None
        )
        self._museum_disk_lock = threading.Lock()
        self._museum_disk_generation: int = 0
        self._log = logging.getLogger("acgn-ddp-client")

    async def _get_http(self) -> aiohttp.ClientSession:
        if self._http_session is None or self._http_session.closed:
            self._http_session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout)
            )
        return self._http_session

    async def close(self) -> None:
        pending_bg = [t for t in list(getattr(self, "_bg_tasks", set())) if not t.done()]
        if pending_bg:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*pending_bg, return_exceptions=True),
                    timeout=3.0,
                )
            except asyncio.TimeoutError:
                for t in pending_bg:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*pending_bg, return_exceptions=True)
        if self._http_session and not self._http_session.closed:
            await self._http_session.close()

    def _get_cached(self, key: str) -> Any | None:
        entry = self._cache.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if time.monotonic() < expires_at:
            return value
        self._cache.pop(key, None)
        return None

    def _prune_cache(self, max_entries: int = 500) -> None:
        """清除已過期快取，超過上限時淘汰最快到期的項目，防止長期運行記憶體膨脹。"""
        now = time.monotonic()
        expired = [k for k, (exp, _) in self._cache.items() if exp <= now]
        for k in expired:
            self._cache.pop(k, None)
        if len(self._cache) > max_entries:
            overflow = len(self._cache) - max_entries
            oldest = sorted(self._cache.items(), key=lambda kv: kv[1][0])[:overflow]
            for k, _ in oldest:
                self._cache.pop(k, None)

    def _set_cached(self, key: str, value: Any, ttl: float | None = None) -> None:
        if len(self._cache) >= 500:
            self._prune_cache(max_entries=450)
        # 針對博物館大型賽季快取設定上限（避免 1GB RAM VM 跨賽季搜尋時記憶體暴漲）
        museum_limits = (
            ("museum:users:", 8),
            ("museum:companies:", 10),
            ("museum:wealth:", 10),
            ("museum:player_stocks:", 30),
        )
        for prefix, cap in museum_limits:
            if key.startswith(prefix):
                if key in self._cache:
                    self._cache.pop(key, None)
                same_keys = [k for k in self._cache if k.startswith(prefix)]
                while len(same_keys) >= cap:
                    oldest = same_keys.pop(0)
                    self._cache.pop(oldest, None)
                break
        self._cache[key] = (time.monotonic() + (ttl if ttl is not None else self.cache_ttl), value)

    @staticmethod
    def _safe_cache_part(part: str) -> str:
        """將快取鍵片段正規化為安全的檔案／資料夾名稱。"""
        cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(part or ""))[:120]
        return cleaned or "_"

    def _museum_disk_path(self, key: str) -> Path | None:
        """將 museum:* 快取鍵對應至本地 gzip JSON 檔案路徑。"""
        if not self.museum_cache_dir or not key.startswith("museum:"):
            return None
        parts = key.split(":")
        base = self.museum_cache_dir
        if key == "museum:rounds":
            return base / "rounds.json.gz"
        if len(parts) == 3 and parts[1] in ("companies", "users", "wealth"):
            return base / parts[1] / f"{self._safe_cache_part(parts[2])}.json.gz"
        if len(parts) == 4 and parts[1] in ("companies", "users", "wealth") and re.fullmatch(r"v\d+", parts[2]):
            return base / parts[1] / parts[2] / f"{self._safe_cache_part(parts[3])}.json.gz"
        if len(parts) >= 5 and parts[1] in ("player_stocks", "profile") and re.fullmatch(r"v\d+", parts[2]):
            rk = self._safe_cache_part(parts[3])
            item_id = self._safe_cache_part(":".join(parts[4:]))
            return base / parts[1] / parts[2] / rk / f"{item_id}.json.gz"
        if len(parts) >= 4 and parts[1] in ("player_stocks", "profile"):
            rk = self._safe_cache_part(parts[2])
            item_id = self._safe_cache_part(":".join(parts[3:]))
            return base / parts[1] / rk / f"{item_id}.json.gz"
        return None

    def _read_museum_disk_sync(self, key: str, max_age_sec: float | None = None) -> Any | None:
        """同步讀取本地壓縮博物館快取；檔案損毀或逾期時靜默回傳 None。"""
        path = self._museum_disk_path(key)
        if not path or not path.is_file():
            return None
        try:
            if max_age_sec is not None:
                if (time.time() - path.stat().st_mtime) > max_age_sec:
                    return None
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        except Exception as exc:
            self._log.debug("讀取本地博物館快取失敗 (%s): %s", key, exc)
            return None

    def _write_museum_disk_sync(
        self,
        key: str,
        value: Any,
        expected_generation: int | None = None,
    ) -> None:
        """以同步鎖與原子寫入（暫存檔 + os.replace）將博物館資料壓縮存至本地磁碟。"""
        path = self._museum_disk_path(key)
        if not path:
            return
        with self._museum_disk_lock:
            if expected_generation is not None and self._museum_disk_generation != expected_generation:
                return
            tmp_path: Path | None = None
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
                with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=5) as f:
                    json.dump(value, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp_path, path)
            except Exception as exc:
                self._log.warning("寫入本地博物館快取失敗 (%s): %s", key, exc)
                if tmp_path and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

    async def _get_museum_cached(
        self,
        key: str,
        ttl: float,
        disk_max_age: float | None = None,
    ) -> Any | None:
        """雙層博物館快取讀取：先查記憶體 LRU，未命中再於背景執行緒讀取本地磁碟並回填記憶體。"""
        cached = self._get_cached(key)
        if cached is not None:
            return cached
        if self.museum_cache_dir:
            disk_val = await asyncio.to_thread(self._read_museum_disk_sync, key, disk_max_age)
            if disk_val is not None:
                self._set_cached(key, disk_val, ttl=ttl)
                return disk_val
        return None

    async def _set_museum_cached(self, key: str, value: Any, ttl: float) -> None:
        """同時寫入記憶體 LRU 與本地壓縮磁碟快取（漸進式持久化，背景執行緒不阻塞事件迴圈）。"""
        self._set_cached(key, value, ttl=ttl)
        if self.museum_cache_dir:
            gen = self._museum_disk_generation
            await asyncio.to_thread(self._write_museum_disk_sync, key, value, gen)

    def has_museum_disk_cache(self, key: str, max_age_sec: float | None = None) -> bool:
        """快速檢查本地磁碟是否已存在指定 museum:* 快取檔（O(1) stat，不載入記憶體）。"""
        path = self._museum_disk_path(key)
        if not path or not path.is_file():
            return False
        if max_age_sec is not None:
            try:
                if (time.time() - path.stat().st_mtime) > max_age_sec:
                    return False
            except OSError:
                return False
        return True

    def prune_legacy_museum_disk_cache(self) -> int:
        """清理舊版無版本號（v1）的 users／wealth／player_stocks 本地快取殘留檔，避免磁碟膨脹與統計重複計數。"""
        self._legacy_museum_cache_last_prune_failed = 0
        base = self.museum_cache_dir
        if not base or not base.is_dir():
            return 0
        removed = 0
        failed = 0
        with self._museum_disk_lock:
            for cat in ("users", "wealth"):
                cat_dir = base / cat
                if not cat_dir.is_dir():
                    continue
                try:
                    with os.scandir(cat_dir) as it:
                        entries = list(it)
                except OSError:
                    failed += 1
                    continue
                for entry in entries:
                    if not entry.name.endswith(".json.gz"):
                        continue
                    try:
                        if entry.is_file():
                            Path(entry.path).unlink()
                            removed += 1
                    except OSError:
                        failed += 1
            ps_dir = base / "player_stocks"
            if ps_dir.is_dir():
                try:
                    with os.scandir(ps_dir) as it:
                        ps_children = list(it)
                except OSError:
                    failed += 1
                    ps_children = []
                for child_entry in ps_children:
                    try:
                        if not child_entry.is_dir() or re.fullmatch(r"v\d+", child_entry.name):
                            continue
                    except OSError:
                        failed += 1
                        continue
                    child_path = Path(child_entry.path)
                    try:
                        with os.scandir(child_path) as it:
                            round_entries = list(it)
                    except OSError:
                        failed += 1
                        continue
                    for entry in round_entries:
                        if not entry.name.endswith(".json.gz"):
                            continue
                        try:
                            if entry.is_file():
                                Path(entry.path).unlink()
                                removed += 1
                        except OSError:
                            failed += 1
                    try:
                        with os.scandir(child_path) as it:
                            is_empty = next(it, None) is None
                        if is_empty:
                            child_path.rmdir()
                    except OSError:
                        failed += 1
        self._legacy_museum_cache_last_prune_failed = failed
        if removed > 0:
            self._log.info("已自動清理 %d 個舊版（v1）博物館本地快取檔", removed)
        if failed > 0:
            self._log.debug("清理舊版（v1）博物館本地快取時有 %d 個項目失敗，將於後續重試", failed)
        return removed

    async def ensure_legacy_museum_disk_cache_pruned(self) -> int:
        """確保舊版（v1）博物館本地快取於本程序啟動後自動清理一次；逐檔或整體失敗時允許重試，並發呼叫共用同一任務。"""
        if getattr(self, "_legacy_museum_cache_pruned", False):
            return 0
        task: asyncio.Task[int] | None = getattr(self, "_legacy_museum_cache_prune_task", None)
        if task is None or task.done():
            async def _run_prune() -> int:
                self._legacy_museum_cache_last_prune_failed = 0
                try:
                    removed = await asyncio.to_thread(self.prune_legacy_museum_disk_cache)
                    if getattr(self, "_legacy_museum_cache_last_prune_failed", 0) == 0:
                        self._legacy_museum_cache_pruned = True
                    return removed
                except Exception as exc:
                    self._log.debug("清理舊版博物館快取失敗: %s", exc)
                    return 0
                finally:
                    if getattr(self, "_legacy_museum_cache_prune_task", None) is asyncio.current_task():
                        self._legacy_museum_cache_prune_task = None

            task = asyncio.create_task(_run_prune())
            self._legacy_museum_cache_prune_task = task
        return await asyncio.shield(task)

    async def prefetch_museum_round(
        self,
        round_key: str,
        delay_sec: float = 2.0,
    ) -> dict[str, str]:
        """
        背景預熱單一歷史賽季的本地磁碟快取（companies / users / wealth）：
        - 已存在本地磁碟的項目直接略過（零網路、零記憶體、零等待）
        - 新下載項目寫入本地 .json.gz 後若原本不在記憶體中則立即釋放 RAM，避免 e2-micro 記憶體上升
        - 每次網路請求間自動休眠 delay_sec 秒，對官方靜態站保持友善限流
        """
        await self.ensure_legacy_museum_disk_cache_pruned()
        results: dict[str, str] = {}
        tasks_spec = (
            ("companies", f"museum:companies:{round_key}", self.get_museum_round_companies),
            ("users", f"museum:users:v2:{round_key}", self.get_museum_round_users),
            ("wealth", f"museum:wealth:v2:{round_key}", self.get_museum_round_wealth_rank),
        )
        for name, cache_key, fetcher in tasks_spec:
            if self.has_museum_disk_cache(cache_key):
                results[name] = "skipped"
                continue
            was_in_ram = cache_key in self._cache
            try:
                await fetcher(round_key, use_cache=True)
                results[name] = "fetched" if self.has_museum_disk_cache(cache_key) else "empty"
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._log.debug("背景預熱博物館 %s (%s) 失敗: %s", name, round_key, exc)
                results[name] = "failed"
            finally:
                if not was_in_ram:
                    self._cache.pop(cache_key, None)
            if delay_sec > 0:
                await asyncio.sleep(delay_sec)
        return results

    def get_museum_memory_cache_stats(self) -> dict[str, Any]:
        """統計目前記憶體中的博物館快取分佈（純記憶體操作，應於事件迴圈執行避免字典競爭）。"""
        now = time.monotonic()
        expired = [k for k, (exp, _) in self._cache.items() if exp <= now]
        for k in expired:
            self._cache.pop(k, None)

        company_rounds: list[str] = []
        user_rounds: list[str] = []
        wealth_rounds: list[str] = []
        player_stocks_count = 0
        profile_count = 0
        has_rounds = False
        total_museum = 0

        for k in self._cache:
            if not k.startswith("museum:"):
                continue
            total_museum += 1
            if k == "museum:rounds":
                has_rounds = True
            elif k.startswith("museum:companies:"):
                company_rounds.append(k.split(":", 2)[2])
            elif k.startswith("museum:users:"):
                user_rounds.append(k.split(":", 2)[2])
            elif k.startswith("museum:wealth:"):
                wealth_rounds.append(k.split(":", 2)[2])
            elif k.startswith("museum:player_stocks:"):
                player_stocks_count += 1
            elif k.startswith("museum:profile:"):
                profile_count += 1

        def _rnum(rk: str) -> int:
            return int(rk[5:]) if rk.startswith("round") and rk[5:].isdigit() else 0

        company_rounds.sort(key=_rnum, reverse=True)
        user_rounds.sort(key=_rnum, reverse=True)
        wealth_rounds.sort(key=_rnum, reverse=True)

        return {
            "has_rounds": has_rounds,
            "company_rounds": company_rounds,
            "user_rounds": user_rounds,
            "wealth_rounds": wealth_rounds,
            "player_stocks_count": player_stocks_count,
            "profile_count": profile_count,
            "total_museum_entries": total_museum,
            "total_cache_entries": len(self._cache),
        }

    def get_museum_disk_cache_stats(self) -> dict[str, Any]:
        """統計本地磁碟中的博物館快取檔案與容量（純磁碟 I/O，不觸碰記憶體快取字典，可安全交由背景執行緒執行）。"""
        disk_files = 0
        disk_size_bytes = 0
        disk_company_rounds = 0
        disk_user_rounds = 0
        disk_wealth_rounds = 0
        disk_player_stocks_count = 0
        disk_profile_count = 0
        if self.museum_cache_dir and self.museum_cache_dir.is_dir():
            for p in self.museum_cache_dir.rglob("*.json.gz"):
                if not p.is_file():
                    continue
                disk_files += 1
                try:
                    disk_size_bytes += p.stat().st_size
                except OSError:
                    pass
                try:
                    rel = p.relative_to(self.museum_cache_dir).parts
                except ValueError:
                    continue
                if len(rel) >= 2:
                    cat = rel[0]
                    if cat == "companies":
                        disk_company_rounds += 1
                    elif cat == "users":
                        disk_user_rounds += 1
                    elif cat == "wealth":
                        disk_wealth_rounds += 1
                    elif cat == "player_stocks":
                        disk_player_stocks_count += 1
                    elif cat == "profile":
                        disk_profile_count += 1

        return {
            "disk_dir": str(self.museum_cache_dir) if self.museum_cache_dir else "",
            "disk_files": disk_files,
            "disk_size_bytes": disk_size_bytes,
            "disk_company_rounds": disk_company_rounds,
            "disk_user_rounds": disk_user_rounds,
            "disk_wealth_rounds": disk_wealth_rounds,
            "disk_player_stocks_count": disk_player_stocks_count,
            "disk_profile_count": disk_profile_count,
        }

    def get_museum_cache_stats(self) -> dict[str, Any]:
        """統計目前記憶體與本地磁碟中的博物館快取分佈（先順手清理已過期記憶體鍵）。"""
        return {
            **self.get_museum_memory_cache_stats(),
            **self.get_museum_disk_cache_stats(),
        }

    def clear_museum_disk_cache(self) -> int:
        """在同步鎖保護下清除本地磁碟中的所有博物館快取與殘留暫存檔，回傳清除快取檔案數。"""
        with self._museum_disk_lock:
            self._museum_disk_generation += 1
            if not self.museum_cache_dir or not self.museum_cache_dir.is_dir():
                return 0
            removed = 0
            for p in list(self.museum_cache_dir.rglob("*.json.gz")):
                try:
                    if p.is_file():
                        p.unlink()
                        removed += 1
                except OSError:
                    pass
            for p in list(self.museum_cache_dir.rglob("*.tmp")):
                try:
                    if p.is_file():
                        p.unlink()
                except OSError:
                    pass
            # 清理殘留的空子目錄（保留根目錄本身）
            for d in sorted(self.museum_cache_dir.rglob("*"), key=lambda x: len(x.parts), reverse=True):
                if d.is_dir():
                    try:
                        d.rmdir()
                    except OSError:
                        pass
            return removed

    def clear_museum_cache(self, include_disk: bool = False) -> int:
        """清除記憶體中的博物館快取（museum:*），可選同步清空本地磁碟快取，回傳清除筆數。"""
        keys = [k for k in self._cache if k.startswith("museum:")]
        for k in keys:
            self._cache.pop(k, None)
        removed = len(keys)
        if include_disk:
            removed += self.clear_museum_disk_cache()
        return removed

    async def _run_ddp_subscribe_once(
        self,
        pub_name: str,
        params: list[Any],
        sub_id: str,
        collected: dict[str, dict[str, dict[str, Any]]],
        *,
        timeout: float | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """在已取得並發名額與限流配額後，執行單次短連線 DDP 訂閱並回傳集合資料。"""
        effective_timeout = self.timeout if timeout is None else max(0.1, float(timeout))
        async with websockets.connect(DDP_URL, open_timeout=effective_timeout) as ws:
            await ws.send(json.dumps({"msg": "connect", "version": "1", "support": ["1"]}))

            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=effective_timeout)
                msg = json.loads(raw)
                mtype = msg.get("msg")
                if mtype == "connected":
                    break
                if mtype == "ping":
                    await ws.send(json.dumps({"msg": "pong", "id": msg.get("id")}))

            await ws.send(
                json.dumps(
                    {
                        "msg": "sub",
                        "id": sub_id,
                        "name": pub_name,
                        "params": params,
                    }
                )
            )

            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=effective_timeout)
                msg = json.loads(raw)
                mtype = msg.get("msg")

                if mtype == "ping":
                    await ws.send(json.dumps({"msg": "pong", "id": msg.get("id")}))
                elif mtype == "added":
                    col = msg.get("collection")
                    if col in collected:
                        doc = dict(msg.get("fields", {}))
                        doc["_id"] = msg.get("id")
                        collected[col][doc["_id"]] = doc
                elif mtype == "changed":
                    col = msg.get("collection")
                    doc_id = msg.get("id")
                    if col in collected and doc_id in collected[col]:
                        collected[col][doc_id].update(msg.get("fields", {}))
                elif mtype == "ready" and sub_id in msg.get("subs", []):
                    break
                elif mtype == "nosub" and msg.get("id") == sub_id:
                    err = msg.get("error") or {}
                    reason_txt = str(err.get("reason") or err.get("error") or err)
                    if _is_rate_limit_error(err) and self.on_rate_limited:
                        _t = asyncio.create_task(
                            self.on_rate_limited("ddp_query", pub_name, reason_txt, 0.0)
                        )
                        self._bg_tasks.add(_t)
                        _t.add_done_callback(self._bg_tasks.discard)
                    raise RuntimeError(f"DDP 訂閱失敗 ({pub_name}): {reason_txt}")

            try:
                await ws.send(json.dumps({"msg": "unsub", "id": sub_id}))
            except ConnectionClosed:
                pass

        return {col: list(docs.values()) for col, docs in collected.items()}

    async def _ddp_subscribe(
        self,
        pub_name: str,
        params: list[Any],
        target_collections: set[str],
        *,
        timeout: float | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """建立短連線 DDP、執行單次訂閱並於 ready 後立即 unsub。

        於取得 _ddp_sem 後以 try_acquire() 即時檢查並記錄限流配額：
        - 若配額已滿，立即釋放 _ddp_sem 並在鎖外等待，不佔用並發名額亦不提前開連線空等；
        - 若配額可用，時間戳於實際建立連線與送出 sub 前即時記帳，避免排隊期間配額過期造成突發超限；
        - 若於連線或訂閱期間遭遇暫時性 WebSocket 中斷（ConnectionClosed），釋放鎖後短延遲重試一次。
        """
        max_attempts = 2
        retry_delay = max(0.0, float(getattr(self, "_ddp_retry_delay", 3.0)))

        for attempt in range(max_attempts):
            sub_id = str(uuid.uuid4())
            collected: dict[str, dict[str, dict[str, Any]]] = {c: {} for c in target_collections}

            try:
                try_acquire = getattr(self._sub_rate_limiter, "try_acquire", None)
                if callable(try_acquire):
                    while True:
                        async with self._ddp_sem:
                            wait_sec = await try_acquire()
                            if wait_sec <= 0.0:
                                return await self._run_ddp_subscribe_once(
                                    pub_name, params, sub_id, collected, timeout=timeout
                                )
                        await asyncio.sleep(wait_sec)
                else:
                    await self._sub_rate_limiter.acquire()
                    async with self._ddp_sem:
                        return await self._run_ddp_subscribe_once(
                            pub_name, params, sub_id, collected, timeout=timeout
                        )
            except ConnectionClosed as exc:
                if attempt + 1 >= max_attempts:
                    raise
                self._log.debug(
                    "DDP 短連線中斷 (%s)，%.1f 秒後重試一次: %s",
                    pub_name,
                    retry_delay,
                    exc,
                )
                if retry_delay > 0:
                    await asyncio.sleep(retry_delay)

        raise RuntimeError(f"DDP 訂閱重試失敗 ({pub_name})")

    async def _run_ddp_call_once(
        self,
        method_name: str,
        params: list[Any],
        method_id: str,
    ) -> Any:
        """在已取得並發名額與限流配額後，執行單次短連線 DDP method RPC 並回傳結果。"""
        async with websockets.connect(DDP_URL, open_timeout=self.timeout) as ws:
            await ws.send(json.dumps({"msg": "connect", "version": "1", "support": ["1"]}))

            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=self.timeout)
                msg = json.loads(raw)
                mtype = msg.get("msg")
                if mtype == "connected":
                    break
                if mtype == "ping":
                    await ws.send(json.dumps({"msg": "pong", "id": msg.get("id")}))

            await ws.send(
                json.dumps(
                    {
                        "msg": "method",
                        "id": method_id,
                        "method": method_name,
                        "params": params,
                    }
                )
            )

            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=self.timeout)
                msg = json.loads(raw)
                mtype = msg.get("msg")

                if mtype == "ping":
                    await ws.send(json.dumps({"msg": "pong", "id": msg.get("id")}))
                elif mtype == "result" and msg.get("id") == method_id:
                    err = msg.get("error")
                    if err:
                        err_dict = err if isinstance(err, dict) else {"reason": str(err)}
                        reason_txt = str(err_dict.get("reason") or err_dict.get("error") or err)
                        if _is_rate_limit_error(err_dict) and self.on_rate_limited:
                            _t = asyncio.create_task(
                                self.on_rate_limited("ddp_call", method_name, reason_txt, 0.0)
                            )
                            self._bg_tasks.add(_t)
                            _t.add_done_callback(self._bg_tasks.discard)
                        raise RuntimeError(f"DDP 方法呼叫失敗 ({method_name}): {reason_txt}")
                    return msg.get("result")

    async def _ddp_call(
        self,
        method_name: str,
        params: list[Any],
    ) -> Any:
        """建立短連線 DDP 並呼叫遠端 Meteor method，沿用並發與限流配額控制。"""
        max_attempts = 2
        retry_delay = max(0.0, float(getattr(self, "_ddp_retry_delay", 3.0)))

        for attempt in range(max_attempts):
            method_id = str(uuid.uuid4())
            try:
                try_acquire = getattr(self._sub_rate_limiter, "try_acquire", None)
                if callable(try_acquire):
                    while True:
                        async with self._ddp_sem:
                            wait_sec = await try_acquire()
                            if wait_sec <= 0.0:
                                return await self._run_ddp_call_once(
                                    method_name, params, method_id
                                )
                        await asyncio.sleep(wait_sec)
                else:
                    await self._sub_rate_limiter.acquire()
                    async with self._ddp_sem:
                        return await self._run_ddp_call_once(
                            method_name, params, method_id
                        )
            except ConnectionClosed as exc:
                if attempt + 1 >= max_attempts:
                    raise
                self._log.debug(
                    "DDP 短連線呼叫中斷 (%s)，%.1f 秒後重試一次: %s",
                    method_name,
                    retry_delay,
                    exc,
                )
                if retry_delay > 0:
                    await asyncio.sleep(retry_delay)

        raise RuntimeError(f"DDP 方法呼叫重試失敗 ({method_name})")

    async def get_company_price_history(
        self,
        company_id: str,
        *,
        begin_ms: int | None = None,
        hours: int = 24,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """透過 DDP queryStocksPrice 取得指定區間的股價走勢序列。"""
        cid = str(company_id or "").strip()
        if not cid:
            return []
        norm_hours = max(1, min(24 * 120, int(hours)))
        cache_key = f"stocksPrice:{cid}:{norm_hours}:{int(begin_ms) if begin_ms is not None else 0}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return list(cached)

        start_ms = int(begin_ms) if begin_ms is not None else int(time.time() * 1000) - norm_hours * 3600_000
        raw = await self._ddp_call("queryStocksPrice", [cid, {"begin": start_ms}])
        points: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                t_val = item.get("x")
                if t_val is None:
                    t_val = item.get("time") if item.get("time") is not None else item.get("createdAt")
                t_ms = _ejson_date_ms(t_val)
                if t_ms <= 0 and isinstance(t_val, (int, float)):
                    t_ms = int(t_val)
                if 0 < t_ms < 10_000_000_000:
                    t_ms *= 1000
                p_val = item.get("y") if item.get("y") is not None else item.get("price")
                if t_ms > 0 and p_val is not None:
                    points.append({"time_ms": t_ms, "price": float(p_val)})
        points.sort(key=lambda x: x["time_ms"])
        if use_cache:
            self._set_cached(cache_key, points, ttl=60.0)
        return points

    async def get_company_candlesticks(
        self,
        company_id: str,
        *,
        unit_time_sec: int = 3600,
        last_time_ms: int | None = None,
        begin_ms: int | None = None,
        count: int = 48,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """透過 DDP queryStocksCandlestick 取得指定時間粒度的 K 線資料。"""
        cid = str(company_id or "").strip()
        if not cid:
            return []
        unit_sec = max(60, int(unit_time_sec))
        bar_count = max(1, min(240, int(count)))
        min_time_ms = int(begin_ms) if begin_ms is not None else 0
        cache_key = f"stocksCandle:{cid}:{unit_sec}:{bar_count}:{min_time_ms}"
        if use_cache and last_time_ms is None:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return [dict(b) for b in cached]

        end_ms = int(last_time_ms) if last_time_ms is not None else int(time.time() * 1000)
        raw = await self._ddp_call(
            "queryStocksCandlestick",
            [cid, {"lastTime": end_ms, "unitTime": unit_sec * 1000, "count": bar_count}],
        )
        fetched_ts_ms = int(time.time() * 1000)
        bars: list[dict[str, Any]] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, dict):
                    continue
                t_val = item.get("time") if item.get("time") is not None else item.get("createdAt")
                t_ms = _ejson_date_ms(t_val)
                if t_ms <= 0 and isinstance(t_val, (int, float)):
                    t_ms = int(t_val)
                if 0 < t_ms < 10_000_000_000:
                    t_ms *= 1000
                o = item.get("open")
                h = item.get("high")
                l = item.get("low")
                c = item.get("close")
                if t_ms > 0 and None not in (o, h, l, c):
                    bars.append(
                        {
                            "time_ms": t_ms,
                            "fetched_ts_ms": fetched_ts_ms,
                            "open": float(o),
                            "high": float(h),
                            "low": float(l),
                            "close": float(c),
                        }
                    )
        if min_time_ms > 0:
            bars = [b for b in bars if int(b["time_ms"]) >= min_time_ms]
        bars.sort(key=lambda x: x["time_ms"])
        if len(bars) > bar_count:
            bars = bars[-bar_count:]
        if use_cache and last_time_ms is None:
            self._set_cached(cache_key, bars, ttl=60.0)
        return bars

    async def search_companies(
        self,
        keyword: str,
        match_type: str = "fuzzy",
        sort_by: str = "totalValue",
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        cache_key = f"companyList:{keyword}:{match_type}:{sort_by}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe(
            "companyList",
            [
                {
                    "keyword": keyword,
                    "matchType": match_type,
                    "onlyShow": "none",
                    "sortBy": sort_by,
                    "offset": offset,
                }
            ],
            {"companies"},
        )
        companies = data["companies"]
        self.register_company_thumbnails(companies)
        self._set_cached(cache_key, companies, ttl=30.0)
        return companies

    def register_company_thumbnails(self, companies: list[dict[str, Any]]) -> None:
        """記錄 companyList 回傳的 pictureSmall（因 companyDetail 訂閱固定排除 pictureSmall）。"""
        for c in companies:
            cid = str(c.get("_id") or "").strip()
            pic = str(c.get("pictureSmall") or "").strip()
            if cid and pic:
                self._picture_small_map[cid] = pic

    async def get_foundation_list(
        self,
        keyword: str = "",
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """訂閱 foundationList 取得目前進行中的新創計畫清單。"""
        cache_key = f"foundationList:{keyword}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe(
            "foundationList",
            [{"keyword": keyword, "matchType": "fuzzy", "offset": offset}],
            {"foundations"},
        )
        items = data["foundations"]
        items.sort(key=lambda f: _ejson_date_ms(f.get("createdAt")), reverse=True)
        self._set_cached(cache_key, items, ttl=30.0)
        return items

    async def get_all_foundations(
        self,
        keyword: str = "",
        *,
        max_pages: int = 10,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """分頁抓取全部進行中的新創計畫（每頁 12 筆，依 _id 去重）。"""
        page_limit = max(1, int(max_pages))
        cache_key = f"foundationListAll:{keyword}:{page_limit}"
        if use_cache and hasattr(self, "_cache"):
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        merged: dict[str, dict[str, Any]] = {}
        extra: list[dict[str, Any]] = []
        for page in range(page_limit):
            offset = page * 12
            rows = await self.get_foundation_list(
                keyword=keyword,
                offset=offset,
                use_cache=use_cache,
            )
            if not rows:
                break
            added_new = 0
            for doc in rows:
                if not isinstance(doc, dict):
                    continue
                fid = str(doc.get("_id") or "")
                if fid:
                    if fid not in merged:
                        added_new += 1
                    merged[fid] = doc
                else:
                    added_new += 1
                    extra.append(doc)
            if len(rows) < 12 or (page > 0 and added_new == 0):
                break

        items = list(merged.values()) + extra
        items.sort(key=lambda f: _ejson_date_ms(f.get("createdAt")), reverse=True)
        if hasattr(self, "_cache"):
            self._set_cached(cache_key, items, ttl=30.0)
        return items

    async def get_company_detail(self, company_id: str, use_cache: bool = True) -> dict[str, Any] | None:
        cache_key = f"companyDetail:{company_id}"
        company: dict[str, Any] | None = None
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                company = cached

        if company is None:
            data = await self._ddp_subscribe("companyDetail", [company_id], {"companies"})
            company = data["companies"][0] if data["companies"] else None
            if company is not None:
                self._set_cached(cache_key, company)

        if company is not None and not company.get("pictureSmall"):
            pic_small = self._picture_small_map.get(company_id)
            if not pic_small and company.get("companyName"):
                try:
                    hits = await self.search_companies(
                        str(company["companyName"]),
                        match_type="exact",
                        use_cache=True,
                    )
                    self.register_company_thumbnails(hits)
                    pic_small = self._picture_small_map.get(company_id)
                except Exception:
                    pic_small = None
            if pic_small:
                company["pictureSmall"] = pic_small
        return company

    async def resolve_company(self, query: str, use_cache: bool = True) -> dict[str, Any] | None:
        query = query.strip()
        if not query:
            return None

        url_cid = extract_acgn_company_id(query)
        if url_cid:
            return await self.get_company_detail(url_cid, use_cache=use_cache)

        if len(query) == 17 and query.isalnum():
            detail = await self.get_company_detail(query, use_cache=use_cache)
            if detail:
                return detail

        matches = await self.search_companies(query, match_type="fuzzy", use_cache=use_cache)
        if not matches:
            return await self.get_company_detail(query, use_cache=use_cache)

        target = next((c for c in matches if c.get("companyName") == query), matches[0])
        return await self.get_company_detail(target["_id"], use_cache=use_cache)

    async def get_company_orders(
        self,
        company_id: str,
        order_type: str,
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        if order_type not in ("buy", "sell"):
            raise ValueError("order_type 必須為 'buy' 或 'sell'")

        cache_key = f"companyOrders:{company_id}:{order_type}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe(
            "companyOrders",
            [{"companyId": company_id, "type": order_type, "offset": offset}],
            {"orders"},
        )
        orders = data["orders"]
        orders.sort(key=lambda o: o.get("unitPrice", 0), reverse=(order_type == "buy"))
        self._set_cached(cache_key, orders, ttl=25.0)
        return orders

    async def get_company_logs_page(
        self,
        company_id: str,
        offset: int = 30,
    ) -> list[dict[str, Any]]:
        """補查指定公司較早一頁的 companyLog（每頁約 30 筆），用於長時離線後超出預設 30 筆視窗時的補發。"""
        data = await self._ddp_subscribe(
            "companyLog",
            [company_id, False, max(0, int(offset))],
            {"log"},
            timeout=10.0,
        )
        logs = [
            dict(doc)
            for doc in (data.get("log") or [])
            if str(doc.get("companyId") or "") == company_id
        ]
        logs.sort(key=lambda doc: _ejson_date_ms(doc.get("createdAt")))
        return logs

    async def get_company_directors(
        self,
        company_id: str,
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        cache_key = f"companyDirector:{company_id}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe("companyDirector", [company_id, offset], {"directors"})
        directors = data["directors"]
        directors.sort(key=lambda d: d.get("stocks", 0), reverse=True)
        self._set_cached(cache_key, directors, ttl=45.0)
        return directors

    async def get_company_vips(
        self,
        company_id: str,
        level: int | None = None,
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        cache_key = f"companyVips:{company_id}:{level}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        params_obj: dict[str, Any] = {"companyId": company_id, "offset": offset}
        if level is not None:
            params_obj["level"] = int(level)

        data = await self._ddp_subscribe("companyVips", [params_obj], {"vips"})
        vips = data["vips"]
        self._set_cached(cache_key, vips, ttl=900.0)
        return vips

    async def get_all_company_vips_by_level(
        self,
        company_id: str,
        level: int,
        max_pages: int = 50,
        use_cache: bool = False,
    ) -> list[dict[str, Any]]:
        """分頁抓取指定公司在特定 VIP 等級的全數玩家名單（每頁 10 筆，內建頁數上限與重複 _id 防呆）。"""
        lvl = int(level)
        limit_pages = max(1, int(max_pages))
        seen_doc_ids: set[str] = set()
        seen_user_ids: set[str] = set()
        results: list[dict[str, Any]] = []

        for page in range(limit_pages):
            offset = page * 10
            batch = await self.get_company_vips(
                company_id,
                level=lvl,
                offset=offset,
                use_cache=use_cache,
            )
            if not batch:
                break

            new_in_page = 0
            for row in batch:
                if not isinstance(row, dict):
                    continue
                if row.get("level") is not None and int(row.get("level") or 0) != lvl:
                    continue
                doc_id = str(row.get("_id") or "").strip()
                uid = str(row.get("userId") or "").strip()
                if doc_id:
                    if doc_id in seen_doc_ids:
                        continue
                    seen_doc_ids.add(doc_id)
                if uid:
                    if uid in seen_user_ids:
                        continue
                    seen_user_ids.add(uid)
                if not doc_id and not uid:
                    continue
                results.append(row)
                new_in_page += 1

            if len(batch) < 10 or new_in_page == 0:
                break

        results.sort(
            key=lambda v: (
                -round_vip_score(float(v.get("score") or 0.0)),
                _ejson_date_ms(v.get("createdAt")) or 0,
                str(v.get("userId") or ""),
            )
        )
        return results

    async def get_company_vip_extra_shares(
        self,
        company_id: str,
        use_cache: bool = True,
    ) -> float:
        cache_key = f"vipExtraShares:{company_id}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        vips, directors = await asyncio.gather(
            self.get_company_vips(company_id, level=None, offset=0, use_cache=use_cache),
            self.get_company_directors(company_id, offset=0, use_cache=use_cache),
        )
        extra = estimate_vip_extra_shares(vips, directors)
        self._set_cached(cache_key, extra, ttl=900.0)
        return extra

    async def get_account_vip_titles(
        self,
        user_id: str,
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        cache_key = f"accountVipTitle:page:{user_id}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe("accountVipTitle", [user_id, offset], {"vips"})
        vips = data["vips"]
        self._set_cached(cache_key, vips, ttl=900.0)
        return vips

    async def get_all_account_vip_map(
        self,
        user_id: str,
        max_pages: int = 5,
        use_cache: bool = True,
    ) -> dict[str, int]:
        """取得玩家在所有公司的 VIP 等級對照表 {companyId: level}。"""
        cache_key = f"allVipMap:{user_id}:{max_pages}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        vip_map: dict[str, int] = {}
        for page_idx in range(max_pages):
            page = await self.get_account_vip_titles(user_id, offset=page_idx * 10, use_cache=use_cache)
            for v in page:
                cid = v.get("companyId")
                lvl = max(0, min(5, int(v.get("level") or 0)))
                if cid and lvl > 0:
                    vip_map[cid] = max(vip_map.get(cid, 0), lvl)
            if len(page) < 10:
                break

        self._set_cached(cache_key, vip_map, ttl=120.0)
        return vip_map

    async def get_user_company_position(
        self,
        user_id: str,
        company_id: str,
        use_cache: bool = True,
    ) -> dict[str, int]:
        stocks_list, company_vips = await asyncio.gather(
            self.get_account_own_stocks(user_id, offset=0, limit=500, include_seal=False, use_cache=use_cache),
            self.get_company_vips(company_id, level=None, offset=0, use_cache=use_cache),
        )

        stocks = 0
        for s in stocks_list:
            if s.get("companyId") == company_id:
                stocks = int(s.get("stocks") or 0)
                break

        vip_level: int | None = None
        for v in company_vips:
            if v.get("userId") == user_id:
                vip_level = max(0, min(5, int(v.get("level") or 0)))
                break

        if vip_level is None:
            vip_map = await self.get_all_account_vip_map(user_id, max_pages=3, use_cache=use_cache)
            vip_level = vip_map.get(company_id, 0)

        return {
            "stocks": stocks,
            "vip_level": vip_level,
        }

    async def estimate_portfolio_dividends(
        self,
        user_id: str,
        max_companies: int = 15,
        include_vip_dilution: bool = True,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """
        一次統計玩家所有持股公司的本季預估總分紅與持股總市值。
        內建限速保護，避免觸發伺服器每分鐘 20 次的訂閱上限。
        """
        holdings, vip_map = await asyncio.gather(
            self.get_account_own_stocks(user_id, offset=0, limit=500, include_seal=False, use_cache=use_cache),
            self.get_all_account_vip_map(user_id, max_pages=5, use_cache=use_cache),
        )

        total_held_count = len(holdings)
        target_holdings = holdings[:max_companies]

        items: list[dict[str, Any]] = []
        failed_count = 0
        total_dividend = 0.0
        total_stock_value = 0

        for idx, h in enumerate(target_holdings):
            cid = h.get("companyId")
            qty = int(h.get("stocks") or 0)
            if not cid or qty <= 0:
                continue

            # 若查詢筆數超過 12 家，適度間隔避免觸發每分鐘 20 次訂閱限制
            if idx >= 12:
                await asyncio.sleep(3.2)

            try:
                company = await self.get_company_detail(cid, use_cache=use_cache)
                if not company:
                    failed_count += 1
                    continue

                vip_extra = 0.0
                if include_vip_dilution:
                    vip_extra = await self.get_company_vip_extra_shares(cid, use_cache=use_cache)

                my_vip = vip_map.get(cid, 0)
                pe = calculate_pe_ratios(
                    company,
                    vip_level=my_vip,
                    vip_extra_weighted_shares=vip_extra,
                )

                est_div = (qty * pe.vip_net_dps) if (pe.vip_net_dps is not None) else 0.0
                list_price = int(company.get("listPrice") or 0)
                stock_val = qty * list_price

                total_dividend += est_div
                total_stock_value += stock_val

                items.append(
                    {
                        "companyId": cid,
                        "companyName": company.get("companyName") or cid,
                        "stocks": qty,
                        "listPrice": list_price,
                        "stockValue": stock_val,
                        "vipLevel": my_vip,
                        "vipFactor": pe.vip_factor,
                        "estDividend": est_div,
                    }
                )
            except Exception:
                failed_count += 1

        items.sort(key=lambda x: x["estDividend"], reverse=True)
        return {
            "totalHeldCount": total_held_count,
            "calculatedCount": len(items),
            "failedCount": failed_count,
            "totalDividend": total_dividend,
            "totalStockValue": total_stock_value,
            "includeVipDilution": include_vip_dilution,
            "items": items,
        }

    async def get_system_variables(self, use_cache: bool = True) -> dict[str, Any]:
        """訂閱官方 variables 取得股價更新／高價釋股／低量釋股區間與高低價門檻。"""
        cache_key = "system:variables"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return dict(cached)
        data = await self._ddp_subscribe("variables", [], {"variables"})
        result = {
            str(doc["_id"]): doc.get("value")
            for doc in data["variables"]
            if doc.get("_id")
        }
        self._set_cached(cache_key, result, ttl=30.0)
        return dict(result)

    async def get_current_round(self, use_cache: bool = True) -> dict[str, Any] | None:
        """
        訂閱 currentRound 取得當前賽季資訊（_id, beginDate, endDate）。
        註：currentRound 伺服器端限速每分鐘最多 5 次，預設快取 10 分鐘。
        """
        cache_key = "currentRound"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe("currentRound", [], {"round", "variables"})
        rounds = sorted(
            data["round"],
            key=lambda r: _ejson_date_ms(r.get("beginDate")),
            reverse=True,
        )
        current_round = rounds[0] if rounds else None
        if current_round is None:
            for v in data["variables"]:
                if v.get("_id") == "currentRoundId" and v.get("value"):
                    current_round = {"_id": v["value"]}
                    break

        if current_round is not None:
            self._set_cached(cache_key, current_round, ttl=600.0)
        return current_round

    async def get_recent_seasons(self, use_cache: bool = True) -> list[dict[str, Any]]:
        cache_key = "currentSeason"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe("currentSeason", [], {"season", "variables"})
        seasons = sorted(
            data["season"],
            key=lambda s: _ejson_date_ms(s.get("beginDate")),
            reverse=True,
        )
        self._set_cached(cache_key, seasons, ttl=600.0)
        return seasons

    async def get_season_report(
        self,
        season_id: str,
        use_cache: bool = True,
    ) -> dict[str, list[dict[str, Any]]]:
        """
        一次訂閱 rankListBySeasonId 取得指定商業季度的完整五張季度報告排行榜：
        - price (rankCompanyPrice)
        - profit (rankCompanyProfit)
        - value (rankCompanyValue)
        - capital (rankCompanyCapital)
        - wealth (rankUserWealth)
        """
        cache_key = f"seasonReport:{season_id}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe(
            "rankListBySeasonId",
            [season_id],
            {
                "rankCompanyPrice",
                "rankCompanyProfit",
                "rankCompanyValue",
                "rankCompanyCapital",
                "rankUserWealth",
            },
        )

        report = {
            # rankCompanyPrice 實際欄位為 totalDealMoney / productProfit / totalDealAmount（熱門交易排行）
            "price": sorted(
                data["rankCompanyPrice"],
                key=lambda r: (
                    float(r.get("totalDealMoney") or 0) + float(r.get("productProfit") or 0),
                    float(r.get("productProfit") or 0),
                ),
                reverse=True,
            ),
            # rankCompanyProfit 實際欄位為 profit / totalRelease / avgPrice / priceToEarn
            "profit": sorted(
                data["rankCompanyProfit"],
                key=lambda r: (
                    float(r.get("priceToEarn") or 0),
                    float(r.get("profit") or 0),
                ),
                reverse=True,
            ),
            # rankCompanyValue 實際欄位為 lastPrice / totalRelease（總市值 = lastPrice * totalRelease）
            "value": sorted(
                data["rankCompanyValue"],
                key=lambda r: int(r.get("totalValue") or 0)
                or (int(r.get("lastPrice") or 0) * int(r.get("totalRelease") or 0)),
                reverse=True,
            ),
            "capital": sorted(
                data["rankCompanyCapital"],
                key=lambda r: int(r.get("capital") or 0),
                reverse=True,
            ),
            "wealth": sorted(
                data["rankUserWealth"],
                key=lambda r: int(r.get("money") or 0) + int(r.get("stocksValue") or 0),
                reverse=True,
            ),
        }
        self._set_cached(cache_key, report, ttl=600.0)
        return report

    async def get_latest_season_report(
        self,
        use_cache: bool = True,
    ) -> tuple[dict[str, Any] | None, dict[str, list[dict[str, Any]]]]:
        """自動找出最新一期已有結算資料的商業季度與完整五張排行榜。"""
        seasons = await self.get_recent_seasons(use_cache=use_cache)
        for s in seasons:
            sid = s.get("_id")
            if not sid:
                continue
            report = await self.get_season_report(sid, use_cache=use_cache)
            if any(report.values()):
                return s, report
        return (seasons[0] if seasons else None), {
            "price": [],
            "profit": [],
            "value": [],
            "capital": [],
            "wealth": [],
        }

    async def get_wealth_rank_list(
        self,
        season_id: str,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        cache_key = f"rankUserWealth:{season_id}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe(
            "rankListBySeasonId",
            [season_id],
            {"rankUserWealth"},
        )
        rows = data["rankUserWealth"]
        rows.sort(
            key=lambda r: int(r.get("money") or 0) + int(r.get("stocksValue") or 0),
            reverse=True,
        )
        self._set_cached(cache_key, rows, ttl=600.0)
        return rows

    async def get_latest_wealth_rank_users(
        self,
        limit: int = 100,
        use_cache: bool = True,
        current_round_only: bool = True,
    ) -> tuple[str | None, list[dict[str, Any]]]:
        """取得最新一期財富排行榜玩家清單。

        當 ``current_round_only=True``（預設）時，僅會搜尋開始時間落於當前賽季
        （``currentRound.beginDate`` 之後，容許 60 秒時間誤差）內的商業季度：
        - 同一賽季內新商業季度進行中時，仍會正常回退取用本賽季前一商業季度已結算排行榜。
        - 新賽季剛開服且本賽季尚無任何已結算商業季度時，不會誤取上一賽季舊排行榜，
          讓呼叫端能正確觸發季初活躍玩家備援同步。
        """
        round_begin_ms = 0
        if current_round_only:
            try:
                current_round = await self.get_current_round(use_cache=use_cache)
                round_begin_ms = _ejson_date_ms((current_round or {}).get("beginDate"))
            except Exception as exc:
                self._log.warning(
                    "取得當前賽季資訊失敗，略過排行榜同步以避免誤讀上一賽季資料: %s",
                    exc,
                )
                return None, []
            if round_begin_ms <= 0:
                self._log.warning(
                    "當前賽季缺少有效開始時間，略過排行榜同步以避免誤讀上一賽季資料。"
                )
                return None, []

        seasons = await self.get_recent_seasons(use_cache=use_cache)
        target_season_id: str | None = None
        rank_rows: list[dict[str, Any]] = []

        for s in seasons:
            sid = s.get("_id")
            if not sid:
                continue
            if current_round_only:
                season_begin_ms = _ejson_date_ms(s.get("beginDate"))
                if season_begin_ms <= 0 or season_begin_ms < round_begin_ms - 60_000:
                    continue
            rows = await self.get_wealth_rank_list(sid, use_cache=use_cache)
            if rows:
                target_season_id = sid
                rank_rows = rows[:limit]
                break

        if not rank_rows:
            return target_season_id, []

        sem = asyncio.Semaphore(8)

        async def resolve_one(idx: int, row: dict[str, Any]) -> dict[str, Any] | None:
            uid = row.get("userId")
            if not uid:
                return None
            total_wealth = int(row.get("money") or 0) + int(row.get("stocksValue") or 0)
            async with sem:
                info = await self.get_user_info_http(uid)
            name = (info or {}).get("name") or uid[:8]
            return {
                "userId": uid,
                "name": name,
                "totalWealth": total_wealth,
                "rank": idx,
            }

        resolved = await asyncio.gather(
            *(resolve_one(idx, row) for idx, row in enumerate(rank_rows, start=1))
        )
        return target_season_id, [r for r in resolved if r is not None]

    async def get_early_season_fallback_users(
        self,
        limit: int = 100,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """季初尚未產生財富排行榜時的備援探索：依序從新創計畫、上市公司與金管會彙整活躍玩家並以 HTTP /userInfo 補齊暱稱。"""
        max_users = max(1, int(limit))
        ordered_uids: list[str] = []
        seen: set[str] = set()

        def _add_uid(raw: Any) -> None:
            uid = str(raw or "").strip()
            if not uid or uid.startswith("!") or uid in seen:
                return
            seen.add(uid)
            ordered_uids.append(uid)

        # 1. 新創計畫（開季初期最活躍來源：創立人、經理人與依金額排序之出資者）
        try:
            foundations = await self.get_all_foundations("", use_cache=use_cache)
            for f in foundations:
                if not isinstance(f, dict):
                    continue
                _add_uid(f.get("founder"))
                _add_uid(f.get("manager"))
                invest_list = [i for i in (f.get("invest") or []) if isinstance(i, dict)]
                invest_list.sort(key=lambda i: int(i.get("amount") or 0), reverse=True)
                for inv in invest_list:
                    _add_uid(inv.get("userId"))
                    if len(ordered_uids) >= max_users:
                        break
                if len(ordered_uids) >= max_users:
                    break
        except Exception as exc:
            self._log.debug("季初備援探索新創計畫玩家失敗: %s", exc)

        # 2. 上市公司清單（董事長與經理人，依每頁 12 家完整分頁直到達上限或無更多公司）
        if len(ordered_uids) < max_users:
            try:
                company_page_size = 12
                max_company_pages = 25
                seen_company_ids: set[str] = set()
                for page_idx in range(max_company_pages):
                    if len(ordered_uids) >= max_users:
                        break
                    offset = page_idx * company_page_size
                    companies = await self.search_companies("", offset=offset, use_cache=use_cache)
                    if not companies:
                        break
                    page_has_any_id = False
                    page_has_new_id = False
                    for c in companies:
                        if not isinstance(c, dict):
                            continue
                        cid = str(c.get("_id") or "").strip()
                        if cid:
                            page_has_any_id = True
                            if cid not in seen_company_ids:
                                seen_company_ids.add(cid)
                                page_has_new_id = True
                        _add_uid(c.get("chairman"))
                        _add_uid(c.get("manager"))
                        if len(ordered_uids) >= max_users:
                            break
                    if len(companies) < company_page_size:
                        break
                    if page_has_any_id and not page_has_new_id:
                        break
            except Exception as exc:
                self._log.debug("季初備援探索上市公司經營團隊失敗: %s", exc)

        # 3. 金管會成員（1 小時快取，僅於尚未達上限時補充）
        if len(ordered_uids) < max_users:
            try:
                fsc_ids = await self.get_fsc_member_ids(use_cache=use_cache)
                for uid in sorted(fsc_ids):
                    _add_uid(uid)
                    if len(ordered_uids) >= max_users:
                        break
            except Exception as exc:
                self._log.debug("季初備援探索金管會成員失敗: %s", exc)

        target_uids = ordered_uids[:max_users]
        if not target_uids:
            return []

        sem = asyncio.Semaphore(8)

        async def _resolve_uid(uid: str) -> dict[str, Any]:
            info: dict[str, Any] | None = None
            async with sem:
                try:
                    info = await self.get_user_info_http(uid)
                except Exception as exc:
                    self._log.debug("季初備援查詢玩家暱稱失敗 (%s): %s", uid, exc)
            resolved_name = str((info or {}).get("name") or "").strip()
            return {
                "userId": uid,
                "name": resolved_name or uid[:8],
                "nameFallback": not bool(resolved_name),
            }

        resolved = await asyncio.gather(*(_resolve_uid(uid) for uid in target_uids))
        return list(resolved)

    async def get_account_chairman_titles(
        self,
        user_id: str,
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """查詢指定玩家擔任董事長的公司清單（對應 accountChairmanTitle publication）。"""
        cache_key = f"accountChairmanTitle:{user_id}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached
        try:
            data = await self._ddp_subscribe("accountChairmanTitle", [user_id, offset], {"companies"})
            items = [
                c
                for c in data["companies"]
                if str(c.get("chairman") or "") == user_id and not c.get("isSeal")
            ]
        except Exception:
            items = []
        self._set_cached(cache_key, items, ttl=60.0)
        return items

    async def get_account_manager_titles(
        self,
        user_id: str,
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """查詢指定玩家擔任經理人的公司清單（對應 accountManagerTitle publication）。"""
        cache_key = f"accountManagerTitle:{user_id}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached
        try:
            data = await self._ddp_subscribe("accountManagerTitle", [user_id, offset], {"companies"})
            items = [
                c
                for c in data["companies"]
                if str(c.get("manager") or "") == user_id and not c.get("isSeal")
            ]
        except Exception:
            items = []
        self._set_cached(cache_key, items, ttl=60.0)
        return items

    async def get_account_taxes(
        self,
        user_id: str,
        offset: int = 0,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """訂閱 accountInfoTax 取得玩家待繳稅單（股票稅、現金稅、殭屍稅、罰金、已繳與期限）。"""
        cache_key = f"accountInfoTax:{user_id}:{offset}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe("accountInfoTax", [user_id, offset], {"taxes"})
        taxes = data["taxes"]
        taxes.sort(key=lambda t: _ejson_date_ms(t.get("expireDate")))
        self._set_cached(cache_key, taxes, ttl=45.0)
        return taxes

    async def get_fsc_member_ids(self, use_cache: bool = True) -> set[str]:
        """訂閱 fscMembers 取得所有金管會成員的 userId 集合（快取 1 小時）。"""
        cache_key = "fscMembers"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return set(cached)

        data = await self._ddp_subscribe("fscMembers", [], {"users"})
        ids = {str(u["_id"]) for u in data["users"] if u.get("_id")}
        self._set_cached(cache_key, list(ids), ttl=3600.0)
        return ids

    async def get_account_info(self, user_id: str, use_cache: bool = True) -> dict[str, Any] | None:
        cache_key = f"accountInfo:{user_id}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe("accountInfo", [user_id], {"users"})
        user = data["users"][0] if data["users"] else None
        if user is not None:
            self._set_cached(cache_key, user, ttl=45.0)
        return user

    async def get_account_own_stocks(
        self,
        user_id: str,
        offset: int = 0,
        limit: int = 10,
        include_seal: bool = False,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        cache_key = f"accountOwnStocks:{user_id}:{offset}:{limit}:{include_seal}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        data = await self._ddp_subscribe(
            "accountOwnStocks",
            [user_id, offset, {"limit": limit, "includeSeal": include_seal}],
            {"directors"},
        )
        stocks = data["directors"]
        stocks.sort(key=lambda s: s.get("stocks", 0), reverse=True)
        self._set_cached(cache_key, stocks, ttl=45.0)
        return stocks

    async def get_user_vip_titles(
        self,
        user_id: str,
        max_pages: int = 5,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """
        透過公開 DDP 訂閱 accountVipTitle 取得玩家在所有公司的 VIP 等級與分數。
        每頁 10 筆，依 (level, score) 由高到低排序。
        """
        cache_key = f"accountVipTitle:merged:{user_id}:{max_pages}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        merged: dict[str, dict[str, Any]] = {}
        for page in range(max(1, max_pages)):
            offset = page * 10
            data = await self._ddp_subscribe("accountVipTitle", [user_id, offset], {"vips"})
            rows = data.get("vips") or []
            for r in rows:
                cid = str(r.get("companyId") or "")
                if cid:
                    merged[cid] = r
            if len(rows) < 10:
                break

        result = sorted(
            merged.values(),
            key=lambda v: (int(v.get("level") or 0), float(v.get("score") or 0)),
            reverse=True,
        )
        self._set_cached(cache_key, result, ttl=60.0)
        return result

    async def get_user_current_season_owned_products(
        self,
        user_id: str,
        season_id: str,
        max_pages: int = 12,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """
        透過公開 DDP 訂閱 userOwnedProducts 取得玩家在本商業季度的所有已購產品紀錄。
        因官方排序為 createdAt 升冪，先讀第 0 頁取得 totalCountOfUserOwnedProducts，
        再直接從尾端往前翻頁直到遇見非本季資料即停止（對應 dbUserOwnedProducts.js）。
        """
        cache_key = f"userOwnedProducts:{user_id}:{season_id}:{max_pages}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        page_size = 10
        first = await self._ddp_subscribe(
            "userOwnedProducts",
            [{"userId": user_id, "offset": 0}],
            {"userOwnedProducts", "variables"},
        )
        total_count = 0
        for v in first.get("variables") or []:
            if v.get("_id") == "totalCountOfUserOwnedProducts":
                total_count = int(v.get("value") or 0)
                break

        season_docs: dict[str, dict[str, Any]] = {}
        truncated = False

        def _collect(rows: list[dict[str, Any]]) -> bool:
            hit_older = False
            for r in rows:
                sid = str(r.get("seasonId") or "")
                if sid == season_id:
                    doc_id = str(r.get("_id") or f"{r.get('companyId')}:{r.get('productId')}")
                    season_docs[doc_id] = r
                else:
                    hit_older = True
            return hit_older

        first_rows = first.get("userOwnedProducts") or []
        if total_count <= page_size or len(first_rows) < page_size:
            _collect(first_rows)
        else:
            # 從尾端往前翻，迅速取得最新一季的所有已購產品
            pages_fetched = 0
            offset = max(0, total_count - page_size)
            while pages_fetched < max(1, max_pages):
                if offset == 0:
                    _collect(first_rows)
                    break
                data = await self._ddp_subscribe(
                    "userOwnedProducts",
                    [{"userId": user_id, "offset": offset}],
                    {"userOwnedProducts"},
                )
                rows = data.get("userOwnedProducts") or []
                pages_fetched += 1
                hit_older = _collect(rows)
                if hit_older or not rows:
                    break
                next_offset = max(0, offset - page_size)
                if next_offset == offset:
                    break
                offset = next_offset
            else:
                truncated = True

        by_company: dict[str, dict[str, Any]] = {}
        total_spent = 0
        total_amount = 0
        items = sorted(
            season_docs.values(),
            key=lambda r: _ejson_date_ms(r.get("createdAt")),
            reverse=True,
        )
        for r in items:
            cid = str(r.get("companyId") or "")
            if not cid:
                continue
            price = int(r.get("price") or 0)
            amount = int(r.get("amount") or 0)
            cost = price * amount
            total_spent += cost
            total_amount += amount
            entry = by_company.setdefault(
                cid,
                {
                    "companyId": cid,
                    "spent": 0,
                    "totalAmount": 0,
                    "productCount": 0,
                    "products": [],
                },
            )
            entry["spent"] += cost
            entry["totalAmount"] += amount
            entry["productCount"] += 1
            entry["products"].append(
                {
                    "productId": str(r.get("productId") or ""),
                    "price": price,
                    "amount": amount,
                    "cost": cost,
                    "createdAtMs": _ejson_date_ms(r.get("createdAt")),
                }
            )

        result = {
            "seasonId": season_id,
            "items": items,
            "byCompany": by_company,
            "totalSpent": total_spent,
            "totalAmount": total_amount,
            "totalOwnedCount": total_count,
            "truncated": truncated,
        }
        self._set_cached(cache_key, result, ttl=60.0)
        return result

    async def get_user_current_season_product_logs(
        self,
        user_id: str,
        season_begin_ms: int,
        max_pages: int = 6,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """
        透過公開 DDP 訂閱 accountInfoLog（products 分類，新到舊每頁 30 筆）取得玩家
        本季「購買產品」紀錄，提供消費券（voucherCost）與現金（moneyCost）分拆明細。
        """
        cache_key = f"accountProductLogs:{user_id}:{season_begin_ms}:{max_pages}"
        if use_cache:
            cached = self._get_cached(cache_key)
            if cached is not None:
                return cached

        page_size = 30
        seen_ids: set[str] = set()
        purchase_logs: list[dict[str, Any]] = []
        truncated = False

        for page in range(max(1, max_pages)):
            offset = page * page_size
            data = await self._ddp_subscribe(
                "accountInfoLog",
                [{"userId": user_id, "logTypeGroups": ["products"], "offset": offset}],
                {"log"},
            )
            rows = sorted(
                data.get("log") or [],
                key=lambda x: _ejson_date_ms(x.get("createdAt")),
                reverse=True,
            )
            if not rows:
                break

            reached_older = False
            for r in rows:
                ts_ms = _ejson_date_ms(r.get("createdAt"))
                if season_begin_ms > 0 and ts_ms < season_begin_ms:
                    reached_older = True
                    continue
                if r.get("logType") != "購買產品":
                    continue
                lid = str(r.get("_id") or f"{ts_ms}:{r.get('companyId')}")
                if lid in seen_ids:
                    continue
                seen_ids.add(lid)
                ldata = r.get("data") or {}
                v_cost = int(ldata.get("voucherCost") or 0)
                m_cost = int(ldata.get("moneyCost") or 0)
                amt = int(ldata.get("amount") or 0)
                purchase_logs.append(
                    {
                        "companyId": str(r.get("companyId") or ""),
                        "productId": str(ldata.get("productId") or ""),
                        "amount": amt,
                        "voucherCost": v_cost,
                        "moneyCost": m_cost,
                        "totalCost": v_cost + m_cost,
                        "createdAtMs": ts_ms,
                    }
                )

            if reached_older or len(rows) < page_size:
                break
        else:
            truncated = True

        purchase_logs.sort(key=lambda x: x["createdAtMs"], reverse=True)
        by_company: dict[str, dict[str, int]] = {}
        total_voucher = 0
        total_money = 0
        for item in purchase_logs:
            cid = item["companyId"]
            total_voucher += item["voucherCost"]
            total_money += item["moneyCost"]
            if cid:
                c_agg = by_company.setdefault(
                    cid,
                    {"voucherCost": 0, "moneyCost": 0, "totalCost": 0, "purchaseCount": 0, "totalAmount": 0},
                )
                c_agg["voucherCost"] += item["voucherCost"]
                c_agg["moneyCost"] += item["moneyCost"]
                c_agg["totalCost"] += item["totalCost"]
                c_agg["purchaseCount"] += 1
                c_agg["totalAmount"] += item["amount"]

        result = {
            "logs": purchase_logs,
            "byCompany": by_company,
            "totalVoucherCost": total_voucher,
            "totalMoneyCost": total_money,
            "totalCost": total_voucher + total_money,
            "purchaseCount": len(purchase_logs),
            "truncated": truncated,
        }
        self._set_cached(cache_key, result, ttl=60.0)
        return result

    async def get_user_info_http(self, user_id: str) -> dict[str, Any] | None:
        cache_key = f"http:userInfo:{user_id}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached

        session = await self._get_http()
        async with session.get(f"{BASE_URL}/userInfo", params={"id": user_id}) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            self._set_cached(cache_key, data, ttl=3600.0)
            return data

    async def get_company_info_http(self, company_id: str) -> dict[str, Any] | None:
        cache_key = f"http:companyInfo:{company_id}"
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached

        session = await self._get_http()
        async with session.get(f"{BASE_URL}/companyInfo", params={"id": company_id}) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            self._set_cached(cache_key, data, ttl=3600.0)
            return data

    @staticmethod
    def _parse_museum_sites_ts(text: str) -> list[dict[str, Any]]:
        """解析博物館 sites.ts 中的有效歷史賽季清單（過濾 disabled: true，由新到舊排序）。"""
        pattern = re.compile(
            r"(round\d+)\s*:\s*\{([\s\S]*?)\n\s*\},",
            re.MULTILINE,
        )
        rounds: list[dict[str, Any]] = []
        for m in pattern.finditer(text):
            rkey = m.group(1)
            body = m.group(2)
            if re.search(r"disabled\s*:\s*true", body):
                continue
            title_m = re.search(r"title\s*:\s*['\"]([^'\"]+)['\"]", body)
            year_m = re.search(r"year\s*:\s*(\d+)", body)
            if not title_m:
                continue
            rnum = int(rkey.replace("round", ""))
            rounds.append(
                {
                    "round": rkey,
                    "num": rnum,
                    "year": int(year_m.group(1)) if year_m else 0,
                    "title": normalize_museum_round_title(title_m.group(1), rnum),
                }
            )

        rounds.sort(key=lambda r: r["num"], reverse=True)
        return rounds

    async def check_museum_sites_update(self, *, etag: str = "") -> dict[str, Any]:
        """以 If-None-Match (ETag) 輕量檢查博物館 sites.ts 是否有更新，回傳狀態、ETag 與賽季清單。"""
        allowed_hosts = ("raw.githubusercontent.com",)
        current = validate_museum_url(MUSEUM_SITES_TS_URL, allowed_hosts=allowed_hosts)
        if not current:
            raise RuntimeError("博物館 sites.ts 網址未通過安全驗證")

        headers: dict[str, str] = {}
        clean_etag = str(etag or "").strip()
        if clean_etag:
            headers["If-None-Match"] = clean_etag

        session = await self._get_http()
        limit_bytes = 10 * 1024 * 1024
        for _ in range(6):
            async with session.get(current, headers=headers, allow_redirects=False) as resp:
                resp_etag = str(resp.headers.get("ETag") or "").strip() if hasattr(resp, "headers") else ""
                if resp.status == 304:
                    return {
                        "status": "not_modified",
                        "etag": resp_etag or clean_etag,
                        "rounds": None,
                    }
                if resp.status == 200:
                    cl_header = resp.headers.get("Content-Length") if hasattr(resp, "headers") else None
                    if cl_header and str(cl_header).strip().isdigit() and int(str(cl_header).strip()) > limit_bytes:
                        raise RuntimeError("博物館 sites.ts 回應大小超過上限")
                    content_stream = getattr(resp, "content", None)
                    if content_stream is not None and hasattr(content_stream, "read"):
                        chunks = bytearray()
                        while True:
                            remaining = (limit_bytes + 1) - len(chunks)
                            chunk = await content_stream.read(min(65536, remaining))
                            if not chunk:
                                break
                            chunks.extend(chunk)
                            if len(chunks) > limit_bytes:
                                raise RuntimeError("博物館 sites.ts 實際內容超過上限")
                        text = bytes(chunks).decode("utf-8", errors="replace")
                    else:
                        text = await resp.text()
                        if len(text.encode("utf-8", errors="ignore")) > limit_bytes:
                            raise RuntimeError("博物館 sites.ts 文字內容超過上限")

                    rounds = self._parse_museum_sites_ts(text)
                    return {
                        "status": "ok",
                        "etag": resp_etag,
                        "rounds": rounds,
                    }
                if resp.status in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location", "") if hasattr(resp, "headers") else ""
                    nxt = validate_museum_url(loc, base_url=current, allowed_hosts=allowed_hosts)
                    if not nxt:
                        raise RuntimeError("拒絕不安全的博物館 sites.ts 重導向")
                    current = nxt
                    continue
                raise RuntimeError(f"博物館 sites.ts 檢查失敗 (HTTP {resp.status})")
        raise RuntimeError("博物館 sites.ts 重導向次數過多")

    async def get_museum_rounds(self, use_cache: bool = True) -> list[dict[str, Any]]:
        """
        從 ACGN 股市歷史博物館設定檔 (sites.ts) 取得所有有效歷史賽季清單（由新到舊）。
        """
        cache_key = "museum:rounds"
        if use_cache:
            cached = await self._get_museum_cached(cache_key, ttl=21600.0, disk_max_age=86400.0)
            if cached is not None:
                for r in cached:
                    if isinstance(r, dict) and r.get("title"):
                        r["title"] = normalize_museum_round_title(str(r["title"]), r.get("num"))
                return cached

        session = await self._get_http()
        text, _ = await self._fetch_museum_text_safe(
            session,
            MUSEUM_SITES_TS_URL,
            allowed_hosts=("raw.githubusercontent.com",),
        )
        if text is None:
            raise RuntimeError("無法安全讀取博物館賽季清單")

        rounds = self._parse_museum_sites_ts(text)
        await self._set_museum_cached(cache_key, rounds, ttl=21600.0)
        return rounds

    async def get_museum_round_companies(
        self,
        round_key: str,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """
        從 museum.acgn-stock.com/<round>/json/company-list-data.js 取得該歷史賽季完整公司清單。
        """
        cache_key = f"museum:companies:{round_key}"
        if use_cache:
            cached = await self._get_museum_cached(cache_key, ttl=21600.0)
            if cached is not None:
                return cached

        session = await self._get_http()
        url = f"{MUSEUM_BASE_URL}/{round_key}/json/company-list-data.js"
        raw_text, _ = await self._fetch_museum_text_safe(session, url)
        if raw_text is None:
            raise RuntimeError(f"無法安全讀取博物館賽季資料 {round_key}")
        raw = raw_text.strip()

        # 移除 JS 模組前綴 `export const data = ` 與結尾分號
        eq_idx = raw.find("=")
        if eq_idx == -1:
            raise RuntimeError(f"博物館資料格式異常 ({round_key})")
        payload = raw[eq_idx + 1 :].strip().rstrip(";")
        companies = json.loads(payload)
        if not isinstance(companies, list):
            raise RuntimeError(f"博物館資料非清單格式 ({round_key})")

        await self._set_museum_cached(cache_key, companies, ttl=21600.0)
        return companies

    async def get_museum_round_users(
        self,
        round_key: str,
        use_cache: bool = True,
        *,
        raise_on_error: bool = False,
    ) -> dict[str, str]:
        """
        從 museum.acgn-stock.com/<round>/json/user-data.js 取得該歷史賽季玩家 ID → 名稱對照表。
        官方 JSON 欄位採精簡鍵名：i = _id, n = name。
        當 raise_on_error=True 時，請求或解析失敗會拋出 RuntimeError 而非回傳空表。
        """
        cache_key = f"museum:users:v2:{round_key}"
        if use_cache:
            cached = await self._get_museum_cached(cache_key, ttl=21600.0)
            if isinstance(cached, dict) and all(
                isinstance(k, str) and k and isinstance(v, str) and v for k, v in cached.items()
            ):
                return cached

        session = await self._get_http()
        url = f"{MUSEUM_BASE_URL}/{round_key}/json/user-data.js"
        try:
            raw_text, _ = await self._fetch_museum_text_safe(session, url)
            if raw_text is None:
                if raise_on_error:
                    raise RuntimeError(f"無法安全讀取博物館賽季玩家名冊 {round_key}")
                return {}
            raw = raw_text.strip()
            eq_idx = raw.find("=")
            if eq_idx == -1:
                if raise_on_error:
                    raise RuntimeError(f"博物館玩家名冊格式異常 ({round_key})")
                return {}
            payload = raw[eq_idx + 1 :].strip().rstrip(";")
            items = json.loads(payload)
            if not isinstance(items, list):
                if raise_on_error:
                    raise RuntimeError(f"博物館玩家名冊非清單格式 ({round_key})")
                return {}
            mapping: dict[str, str] = {}
            malformed_count = 0
            for u in items:
                if isinstance(u, dict) and u.get("i") and u.get("n"):
                    mapping[str(u.get("i"))] = str(u.get("n"))
                else:
                    malformed_count += 1
            if malformed_count > 0:
                if raise_on_error:
                    raise RuntimeError(
                        f"博物館玩家名冊包含 {malformed_count} 筆格式異常項目 ({round_key})"
                    )
                return mapping
            await self._set_museum_cached(cache_key, mapping, ttl=21600.0)
            return mapping
        except Exception:
            if raise_on_error:
                raise
            return {}

    async def get_museum_round_users_strict(
        self,
        round_key: str,
        use_cache: bool = True,
    ) -> dict[str, str]:
        """嚴格版賽季玩家名冊查詢：請求或解析失敗時拋出例外，供需區分失敗與空結果的統計使用。"""
        return await self.get_museum_round_users(round_key, use_cache=use_cache, raise_on_error=True)

    async def _fetch_museum_text_safe(
        self,
        session: aiohttp.ClientSession,
        url: str,
        *,
        max_redirects: int = 5,
        allowed_hosts: tuple[str, ...] = (MUSEUM_ALLOWED_HOST,),
        max_bytes: int = 10 * 1024 * 1024,
        raise_on_404: bool = False,
    ) -> tuple[str | None, str | None]:
        """僅允許向白名單 HTTPS 主機請求、逐跳驗證 HTTP 重導向目的地並限制最大回應大小。"""
        current = validate_museum_url(url, allowed_hosts=allowed_hosts)
        if not current:
            self._log.warning("拒絕不安全的博物館請求網址: %r", url)
            return (None, None)
        limit_bytes = max(1024, int(max_bytes))
        for _ in range(max_redirects + 1):
            async with session.get(current, allow_redirects=False) as resp:
                if resp.status == 200:
                    cl_header = resp.headers.get("Content-Length") if hasattr(resp, "headers") else None
                    if cl_header and str(cl_header).strip().isdigit() and int(str(cl_header).strip()) > limit_bytes:
                        self._log.warning("博物館回應標頭大小超過上限 (%s > %d bytes): %s", cl_header, limit_bytes, current)
                        return (None, None)
                    content_stream = getattr(resp, "content", None)
                    if content_stream is not None and hasattr(content_stream, "read"):
                        chunks = bytearray()
                        while True:
                            remaining = (limit_bytes + 1) - len(chunks)
                            chunk = await content_stream.read(min(65536, remaining))
                            if not chunk:
                                break
                            chunks.extend(chunk)
                            if len(chunks) > limit_bytes:
                                self._log.warning("博物館回應實際內容超過上限 (> %d bytes): %s", limit_bytes, current)
                                return (None, None)
                        return (bytes(chunks).decode("utf-8", errors="replace"), current)
                    text = await resp.text()
                    if len(text.encode("utf-8", errors="ignore")) > limit_bytes:
                        self._log.warning("博物館回應文字大小超過上限 (> %d bytes): %s", limit_bytes, current)
                        return (None, None)
                    return (text, current)
                if resp.status in (301, 302, 303, 307, 308):
                    loc = resp.headers.get("Location", "")
                    nxt = validate_museum_url(loc, base_url=current, allowed_hosts=allowed_hosts)
                    if not nxt:
                        self._log.warning("拒絕不安全的博物館重導向 Location: %r (from %s)", loc, current)
                        return (None, None)
                    current = nxt
                    continue
                if resp.status == 404 and raise_on_404:
                    raise _MuseumNotFoundError(current)
                return (None, None)
        self._log.warning("博物館請求重導向次數過多，已中止: %s", url)
        return (None, None)

    async def get_museum_round_wealth_rank(
        self,
        round_key: str,
        use_cache: bool = True,
        *,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """
        從 museum.acgn-stock.com/<round>/seasonalReport/ 取得該歷史賽季最終季報的玩家財富排行（大富翁榜）。
        回傳 {"seasonId": str, "url": str, "rows": list[dict]}。
        當 raise_on_error=True 時，請求、重導向或解析失敗會拋出 RuntimeError 而非回傳空哨兵。
        """
        cache_key = f"museum:wealth:v2:{round_key}"
        if use_cache:
            cached = await self._get_museum_cached(cache_key, ttl=21600.0)
            if (
                isinstance(cached, dict)
                and isinstance(cached.get("rows"), list)
                and all(
                    isinstance(r, dict) and bool(str(r.get("userId") or "").strip())
                    for r in cached["rows"]
                )
            ):
                return cached

        base_report_url = f"{MUSEUM_BASE_URL}/{round_key}/seasonalReport/"
        empty = {"seasonId": "", "url": base_report_url, "rows": []}
        session = await self._get_http()
        try:
            index_html, final_index_url = await self._fetch_museum_text_safe(session, base_report_url)
            if not index_html or not final_index_url:
                if raise_on_error:
                    raise RuntimeError(f"無法安全讀取博物館季報索引頁 {round_key}")
                return empty

            m = re.search(r'url=([^"\']+)', index_html, re.IGNORECASE)
            if not m:
                m = re.search(
                    r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']',
                    index_html,
                    re.IGNORECASE,
                )
            if not m:
                if raise_on_error:
                    raise RuntimeError(f"博物館季報索引頁缺少重導向目標 ({round_key})")
                return empty
            raw_target = m.group(1).strip()
            target_url = validate_museum_url(raw_target, base_url=final_index_url)
            if not target_url:
                self._log.warning("略過不安全的博物館重導向目標網址: %r", raw_target)
                if raise_on_error:
                    raise RuntimeError(f"博物館季報重導向目標不安全 ({round_key})")
                return empty

            page_html, resolved_target_url = await self._fetch_museum_text_safe(session, target_url)
            if not page_html or not resolved_target_url:
                if raise_on_error:
                    raise RuntimeError(f"無法安全讀取博物館季報頁面 {round_key}")
                return empty
            target_url = resolved_target_url

            rows: list[dict[str, Any]] = []
            season_id = ""
            found_wealth_island = False
            malformed_rows = 0
            for raw_props in re.findall(r'props="([^"]+)"', page_html):
                decoded_str = html.unescape(raw_props)
                if "rankUserWealthData" not in decoded_str:
                    continue
                obj = _decode_astro_props(json.loads(decoded_str))
                wealth_list = obj.get("rankUserWealthData")
                if isinstance(wealth_list, list):
                    found_wealth_island = True

                    def _is_valid_wealth_row(r: Any) -> bool:
                        if not isinstance(r, dict):
                            return False
                        if not str(r.get("userId") or "").strip():
                            return False
                        has_num = False
                        for fk in ("totalWealth", "money", "stocksValue"):
                            raw_v = r.get(fk)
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
                            has_num = True
                        return has_num

                    valid_rows = [r for r in wealth_list if _is_valid_wealth_row(r)]
                    malformed_rows = len(wealth_list) - len(valid_rows)

                    def _effective_wealth(r: dict[str, Any]) -> float:
                        if r.get("totalWealth") is not None:
                            return float(r["totalWealth"])
                        return float(r.get("money") or 0) + float(r.get("stocksValue") or 0)

                    rows = sorted(
                        valid_rows,
                        key=_effective_wealth,
                        reverse=True,
                    )
                    if rows:
                        season_id = str(rows[0].get("seasonId") or "")
                    break

            if not found_wealth_island:
                if raise_on_error:
                    raise RuntimeError(f"博物館季報頁面缺少可辨認的 rankUserWealthData 結構 ({round_key})")
                return empty
            if malformed_rows > 0:
                if raise_on_error:
                    raise RuntimeError(
                        f"博物館季報大富翁排行包含 {malformed_rows} 筆格式異常項目 ({round_key})"
                    )
                return {"seasonId": season_id, "url": target_url, "rows": rows}

            result = {"seasonId": season_id, "url": target_url, "rows": rows}
            await self._set_museum_cached(cache_key, result, ttl=21600.0)
            return result
        except Exception:
            if raise_on_error:
                raise
            return empty

    async def get_museum_round_wealth_rank_strict(
        self,
        round_key: str,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """嚴格版賽季大富翁排行查詢：請求、重導向或解析失敗時拋出例外，供需區分失敗與空結果的統計使用。"""
        return await self.get_museum_round_wealth_rank(round_key, use_cache=use_cache, raise_on_error=True)

    async def get_museum_player_detail(
        self,
        round_key: str,
        user_id: str,
        use_cache: bool = True,
        *,
        raise_on_error: bool = False,
    ) -> dict[str, Any]:
        """
        從 museum.acgn-stock.com/<round>/accountInfo/<userId>/ 一次解析：
        - wealth: 賽季結算現金餘額、上季度財富統計、渡假狀態（isInVacation / isEndingVacation）等（BasicInfo.astro）
        - stocks: 完整持股清單（StockList Astro island: companyId, companyName, stocks, isSeal）
        共用 museum:player_stocks:{round}:{userId} 快取鍵，若遇舊版純 list 快取會自動重抓升級。
        當 raise_on_error=True 時，請求或解析失敗會拋出 RuntimeError 而非回傳空哨兵。
        """
        cache_key = f"museum:player_stocks:v2:{round_key}:{user_id}"
        if use_cache:
            cached = await self._get_museum_cached(cache_key, ttl=10800.0)
            if isinstance(cached, dict) and cached.get("not_found") is True:
                return {"stocks": [], "wealth": {}, "not_found": True}
            if (
                isinstance(cached, dict)
                and isinstance(cached.get("stocks"), list)
                and isinstance(cached.get("wealth"), dict)
                and "isInVacation" in cached["wealth"]
                and (
                    cached["wealth"].get("money") is not None
                    or cached["wealth"].get("lastSeasonTotalWealth") is not None
                )
            ):
                return cached

        url = f"{MUSEUM_BASE_URL}/{round_key}/accountInfo/{user_id}/"
        empty: dict[str, Any] = {"stocks": [], "wealth": {}}
        session = await self._get_http()
        stocks: list[dict[str, Any]] = []
        wealth: dict[str, Any] = {}
        try:
            try:
                page_html, _ = await self._fetch_museum_text_safe(session, url, raise_on_404=True)
            except _MuseumNotFoundError:
                not_found_res: dict[str, Any] = {"stocks": [], "wealth": {}, "not_found": True}
                if hasattr(self, "_set_cached"):
                    self._set_cached(cache_key, not_found_res, ttl=21600.0)
                return not_found_res
            if page_html is None or not page_html.strip():
                if raise_on_error:
                    raise RuntimeError(f"無法安全讀取博物館玩家詳情頁或回應為空 {round_key}/{user_id}")
                return empty

            # 1. 解析 BasicInfo.astro 的財富統計欄位
            def _extract_int(label: str) -> int | None:
                m = re.search(rf"{re.escape(label)}：\s*\$?\s*(-?[\d,]+)", page_html)
                if not m:
                    return None
                try:
                    return int(m.group(1).replace(",", ""))
                except ValueError:
                    return None

            for field_key, label in (
                ("lastSeasonTotalWealth", "上季度財富統計"),
                ("money", "帳號當前餘額"),
                ("vouchers", "帳號剩餘消費券"),
                ("voteTickets", "帳號剩餘推薦票"),
            ):
                val = _extract_int(label)
                if val is not None:
                    wealth[field_key] = val
            wealth["isInVacation"] = "目前正在渡假中" in page_html
            wealth["isEndingVacation"] = "將於本商業季度結束渡假" in page_html

            # 2. 解析 StockList Astro island 持股清單（區分合法空清單與缺少結構）
            island_matches = re.findall(
                r'<astro-island[^>]*component-url="([^"]*)"[^>]*props="([^"]+)"',
                page_html,
            )
            stocklist_props: list[str] = [
                props_raw for comp_url, props_raw in island_matches if "stocklist" in comp_url.lower()
            ]
            has_explicit_stocklist = bool(stocklist_props)
            candidates: list[str] = stocklist_props if has_explicit_stocklist else re.findall(r'props="([^"]+)"', page_html)

            found_stock_island = False
            malformed_stocks = 0
            for raw_props in candidates:
                decoded_str = html.unescape(raw_props)
                if not has_explicit_stocklist and ('"stocks"' not in decoded_str or '"companyId"' not in decoded_str):
                    continue
                obj = _decode_astro_props(json.loads(decoded_str))
                data_list = obj.get("data") if isinstance(obj, dict) else None
                if not isinstance(data_list, list):
                    continue
                found_stock_island = True
                parsed: list[dict[str, Any]] = []
                for item in data_list:
                    if not isinstance(item, dict) or not item.get("companyId"):
                        malformed_stocks += 1
                        continue
                    qty = int(item.get("stocks") or 0)
                    if qty <= 0:
                        continue
                    parsed.append(
                        {
                            "companyId": str(item.get("companyId") or ""),
                            "companyName": str(item.get("companyName") or item.get("companyId") or ""),
                            "stocks": qty,
                            "isSeal": bool(item.get("isSeal", False)),
                        }
                    )
                stocks = parsed
                break

            has_basic_wealth = (
                wealth.get("money") is not None
                or wealth.get("lastSeasonTotalWealth") is not None
            )
            if not found_stock_island:
                if raise_on_error:
                    raise RuntimeError(f"博物館玩家詳情頁缺少可辨認的 StockList 結構 ({round_key}/{user_id})")
                return empty
            if not has_basic_wealth:
                if raise_on_error:
                    raise RuntimeError(f"博物館玩家詳情頁缺少 BasicInfo 財富欄位 ({round_key}/{user_id})")
                return {"stocks": stocks, "wealth": wealth}
            if malformed_stocks > 0:
                if raise_on_error:
                    raise RuntimeError(
                        f"博物館玩家持股清單包含 {malformed_stocks} 筆格式異常項目 ({round_key}/{user_id})"
                    )
                return {"stocks": stocks, "wealth": wealth}

            result: dict[str, Any] = {"stocks": stocks, "wealth": wealth}
            await self._set_museum_cached(cache_key, result, ttl=10800.0)
            return result
        except Exception:
            if raise_on_error:
                raise
            return empty

    async def get_museum_player_detail_strict(
        self,
        round_key: str,
        user_id: str,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """嚴格版玩家詳情查詢：請求或解析失敗時拋出例外，供需區分失敗與空結果的統計使用。"""
        return await self.get_museum_player_detail(
            round_key,
            user_id,
            use_cache=use_cache,
            raise_on_error=True,
        )

    async def get_museum_player_stocks(
        self,
        round_key: str,
        user_id: str,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """相容包裝：回傳歷史博物館玩家的完整持股清單。"""
        detail = await self.get_museum_player_detail(round_key, user_id, use_cache=use_cache)
        return detail.get("stocks") or []

    async def get_museum_company_profile(
        self,
        round_key: str,
        company_id: str,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """
        從 museum.acgn-stock.com/<round>/company/detail/<companyId>/ 擷取完整角色簡介、大圖網址與股東持股名單（DirectorList）。
        回傳 {"description": str, "pictureBig": str, "directors": list[dict]}。
        """
        cache_key = f"museum:profile:{round_key}:{company_id}"
        if use_cache:
            cached = await self._get_museum_cached(cache_key, ttl=21600.0)
            if (
                cached is not None
                and "directors" in cached
                and not re.search(r"\[https?://[^\]]+\]\(https?://", str(cached.get("description") or ""))
            ):
                return cached

        url = f"{MUSEUM_BASE_URL}/{round_key}/company/detail/{company_id}/"
        empty: dict[str, Any] = {"description": "", "pictureBig": "", "directors": []}
        session = await self._get_http()
        try:
            page, _ = await self._fetch_museum_text_safe(session, url)
            if page is None:
                return empty

            pic_big = ""
            intro_pos = page.find("角色簡介")
            if intro_pos != -1:
                head_chunk = page[max(0, intro_pos - 1200) : intro_pos]
                imgs = re.findall(r'<img[^>]+src="([^"]+)"', head_chunk, re.IGNORECASE)
                if imgs:
                    pic_big = html.unescape(imgs[-1]).strip()

            description = ""
            m_desc = re.search(
                r'角色簡介</h2>\s*<div[^>]*class="[^"]*markdown-container[^"]*"[^>]*>(.*?)</div>\s*</div>',
                page,
                re.IGNORECASE | re.DOTALL,
            )
            if not m_desc:
                m_desc = re.search(
                    r'<div[^>]*class="[^"]*markdown-container[^"]*"[^>]*>(.*?)</div>',
                    page[max(0, intro_pos) :] if intro_pos != -1 else page,
                    re.IGNORECASE | re.DOTALL,
                )
            if m_desc:
                description = _html_to_discord_markdown(m_desc.group(1))
            else:
                m_og = re.search(
                    r'<meta[^>]+property="og:description"[^>]+content="([^"]*)"',
                    page,
                    re.IGNORECASE,
                )
                if m_og:
                    description = html.unescape(m_og.group(1)).strip()

            # 解析頁面中 DirectorList Astro island 的歷史股東持股清單
            directors: list[dict[str, Any]] = []
            island_matches = re.findall(
                r'<astro-island[^>]*component-url="([^"]*)"[^>]*props="([^"]+)"',
                page,
            )
            dir_candidates: list[str] = [
                props_raw for comp_url, props_raw in island_matches if "directorlist" in comp_url.lower()
            ]
            if not dir_candidates:
                dir_candidates = re.findall(r'props="([^"]+)"', page)

            for raw_props in dir_candidates:
                decoded_str = html.unescape(raw_props)
                if '"userId"' not in decoded_str or '"stocks"' not in decoded_str:
                    continue
                try:
                    obj = _decode_astro_props(json.loads(decoded_str))
                except Exception:
                    continue
                data_list = obj.get("data")
                if not isinstance(data_list, list):
                    continue
                parsed_dirs: list[dict[str, Any]] = []
                for item in data_list:
                    if not isinstance(item, dict) or not item.get("userId"):
                        continue
                    qty = int(item.get("stocks") or 0)
                    if qty <= 0:
                        continue
                    parsed_dirs.append(
                        {
                            "userId": str(item.get("userId") or ""),
                            "stocks": qty,
                            "message": str(item.get("message") or "").strip(),
                        }
                    )
                if parsed_dirs:
                    parsed_dirs.sort(key=lambda d: d["stocks"], reverse=True)
                    directors = parsed_dirs
                    break

            result: dict[str, Any] = {
                "description": description,
                "pictureBig": pic_big,
                "directors": directors,
            }
            await self._set_museum_cached(cache_key, result, ttl=21600.0)
            return result
        except Exception:
            return empty


class DDPRealtimeWatcher:
    """
    單一常駐 Meteor DDP WebSocket 長連線監控器：
    - 啟動與變更訂閱時只發送 1 次 sub，之後不 unsub，平常每分鐘消耗 0 次訂閱額度
    - 伺服器主動推送 added / changed / removed 時立即觸發回呼（秒級通知）
    - 斷線時自動指數退避重連並恢復所有訂閱
    """

    def __init__(
        self,
        on_company_changed: Callable[[dict[str, Any], int | None, int | None], Awaitable[None]] | None = None,
        on_order_added: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_order_cancelled: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_foundation_added: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_foundation_changed: Callable[[dict[str, Any], list[dict[str, Any]]], Awaitable[None]] | None = None,
        on_trade_added: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        on_variable_changed: Callable[[str, Any, Any, dict[str, Any]], Awaitable[None]] | None = None,
        on_log_ready: Callable[[str, list[dict[str, Any]]], Awaitable[None]] | None = None,
        on_connection_state: Callable[[str, str | None, float], Awaitable[None]] | None = None,
        on_rate_limited: Callable[[str, str, str, float], Awaitable[None]] | None = None,
    ) -> None:
        self.on_company_changed = on_company_changed
        self.on_order_added = on_order_added
        self.on_order_cancelled = on_order_cancelled
        self.on_foundation_added = on_foundation_added
        self.on_foundation_changed = on_foundation_changed
        self.on_trade_added = on_trade_added
        self.on_variable_changed = on_variable_changed
        self.on_log_ready = on_log_ready
        self.on_connection_state = on_connection_state
        self.on_rate_limited = on_rate_limited
        self._has_connected_once: bool = False
        self._disconnected_at: float | None = None
        self._log = logging.getLogger("acgn-ddp-realtime")

        # desired_subs: logical_key -> (pub_name, params)
        self._desired_subs: dict[str, tuple[str, list[Any]]] = {}
        # active_subs: logical_key -> sub_id (目前這條連線已發送的訂閱)
        self._active_subs: dict[str, str] = {}
        # sub_id -> logical_key
        self._id_to_key: dict[str, str] = {}
        # 已收到 ready 的 logical_key 集合（ready 之前的 added 屬於初始快照，不視為新單）
        self._ready_keys: set[str] = set()
        # logical_key -> monotonic 送出時間（監控單項訂閱 READY ACK 超時）
        self._sub_sent_at: dict[str, float] = {}
        self._sub_ready_timeout_sec: float = 45.0

        # 本地即時資料鏡像：collection -> {doc_id: doc_dict}
        # 斷線重連前的新創 invest 快照，用於重新訂閱 ready 後補發斷線期間的新增／加碼異動
        self._foundation_prev_invest: dict[str, list[dict[str, Any]]] = {}
        self.docs: dict[str, dict[str, dict[str, Any]]] = {
            "companies": {},
            "orders": {},
            "foundations": {},
            "log": {},
            "variables": {},
        }

        self._ws: Any = None
        self._connected: bool = False
        self._resub_state: str = "idle"
        self._failed_subs: dict[str, str] = {}
        self._compensation_task: asyncio.Task[None] | None = None
        self._running: bool = False
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._state_event_seq: int = 0
        self._task: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._callback_worker_count: int = 10
        self._callback_queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=256)
        self._callback_workers: list[asyncio.Task[Any]] = []
        # 與短連線查詢共用滑動視窗節流（每 60 秒最多 18 次，低於伺服器 20 次／分上限）與退避計數
        self._sub_rate_limiter: DDPSubRateLimiter = _SHARED_DDP_SUB_LIMITER
        self._sub_sync_lock: asyncio.Lock = asyncio.Lock()
        self._sub_retry_attempts: dict[str, int] = {}
        self._sub_key_generations: dict[str, int] = {}
        self._pending_retry_counts: dict[str, int] = {}

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def active_sub_count(self) -> int:
        return len(self._active_subs)

    @property
    def desired_sub_count(self) -> int:
        return len(self._desired_subs)

    @property
    def resub_state(self) -> str:
        return self._resub_state

    @property
    def ready_sub_count(self) -> int:
        return sum(1 for k in self._desired_subs if k in self._ready_keys)

    @property
    def failed_sub_count(self) -> int:
        return sum(1 for k in self._desired_subs if k in self._failed_subs)

    @property
    def failed_subs(self) -> dict[str, str]:
        return {k: v for k, v in self._failed_subs.items() if k in self._desired_subs}

    @property
    def is_subscriptions_synced(self) -> bool:
        if not self._connected:
            return False
        if not self._desired_subs:
            return True
        return not any(k in self._failed_subs for k in self._desired_subs) and all(
            k in self._ready_keys for k in self._desired_subs
        )

    def _refresh_resub_state(self) -> str:
        """依連線狀態、伺服器 ready 確認與永久失敗紀錄重新計算訂閱同步狀態。"""
        prev = self._resub_state
        if not self._connected:
            self._resub_state = "idle"
            return self._resub_state
        desired_keys = set(self._desired_subs.keys())
        for k in list(self._failed_subs.keys()):
            if k not in desired_keys:
                self._failed_subs.pop(k, None)
        if not desired_keys:
            self._resub_state = "synced"
        elif self._failed_subs:
            self._resub_state = "partial_failure"
        elif all(k in self._ready_keys for k in desired_keys):
            self._resub_state = "synced"
        elif self._resub_state != "degraded":
            self._resub_state = "syncing"
        if self._resub_state != prev and self._resub_state in ("synced", "partial_failure"):
            self._emit_connection_state(self._resub_state, None, 0.0)
        return self._resub_state

    def _ensure_compensation_task(self) -> None:
        """正常連線期間增量訂閱失敗時，啟動去重背景補償工作重試缺失訂閱。"""
        if not self._running or not self._connected or self._ws is None:
            return
        if self._compensation_task is not None and not self._compensation_task.done():
            return
        ws = self._ws

        async def _compensate_missing() -> None:
            delay = 5.0
            while self._running and self._connected and self._ws is ws:
                await asyncio.sleep(delay)
                if not (self._running and self._connected and self._ws is ws):
                    return
                async with self._sub_sync_lock:
                    missing = [
                        k
                        for k in self._desired_subs.keys()
                        if k not in self._active_subs and k not in self._failed_subs
                    ]
                if not missing:
                    self._refresh_resub_state()
                    return
                had_err = False
                for idx, key in enumerate(missing):
                    if not (self._running and self._connected and self._ws is ws):
                        return
                    try:
                        sent = await self._send_sub_if_desired(key, require_running=True)
                        if sent and idx < len(missing) - 1:
                            await asyncio.sleep(0.35)
                    except Exception as comp_exc:
                        had_err = True
                        self._resub_state = "degraded"
                        self._log.warning("DDP 增量訂閱補償送出失敗 (%s): %s", key, comp_exc)
                        break
                if not had_err:
                    self._refresh_resub_state()
                    return
                delay = min(30.0, delay * 2.0)

        self._compensation_task = asyncio.create_task(_compensate_missing())

    def get_company_snapshot(self, company_id: str) -> dict[str, Any] | None:
        doc = self.docs["companies"].get(company_id)
        return dict(doc) if doc else None

    def get_variables_snapshot(self) -> dict[str, Any]:
        return {
            str(k): v.get("value")
            for k, v in self.docs["variables"].items()
        }

    def _ensure_callback_workers(self) -> None:
        self._callback_workers = [t for t in self._callback_workers if not t.done()]
        while len(self._callback_workers) < self._callback_worker_count:
            self._callback_workers.append(asyncio.create_task(self._callback_worker_loop()))

    async def _callback_worker_loop(self) -> None:
        """固定數量的事件回呼 Worker，搭配有界 Queue 提供背壓保護。"""
        while True:
            coro = await self._callback_queue.get()
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._log.warning("DDP 事件回呼執行失敗: %s", exc)
            finally:
                self._callback_queue.task_done()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._ensure_callback_workers()
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._running = False
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        workers = [t for t in self._callback_workers if not t.done()]
        for t in workers:
            t.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        self._callback_workers.clear()
        while not self._callback_queue.empty():
            try:
                coro = self._callback_queue.get_nowait()
                if hasattr(coro, "close"):
                    coro.close()
                self._callback_queue.task_done()
            except asyncio.QueueEmpty:
                break
        pending_bg = [t for t in list(getattr(self, "_bg_tasks", set())) if not t.done()]
        if pending_bg:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*pending_bg, return_exceptions=True),
                    timeout=3.0,
                )
            except asyncio.TimeoutError:
                for t in pending_bg:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*pending_bg, return_exceptions=True)

    async def _enqueue_callback(self, coro: Any) -> None:
        """將事件回呼排入有界佇列（上限 256）由固定 10 個 Worker 消費；佇列滿時自然背壓等待而不丟棄事件。"""
        self._ensure_callback_workers()
        await self._callback_queue.put(coro)

    async def _send_json(self, payload: dict[str, Any]) -> None:
        ws = self._ws
        if ws is None:
            return
        async with self._send_lock:
            await ws.send(json.dumps(payload))

    async def sync_subscriptions(
        self,
        company_ids: set[str],
        order_watches: dict[str, set[str]],
        watch_foundations: bool,
        trade_company_ids: set[str] | None = None,
    ) -> None:
        """
        依目前 SQLite 訂閱狀態差量同步長連線訂閱（只 sub 新增的、只 unsub 移除的）。
        order_watches: {company_id: {"buy", "sell"}}
        """
        desired: dict[str, tuple[str, list[Any]]] = {}
        for cid in sorted(company_ids):
            desired[f"company:{cid}"] = ("companyDetail", [cid])
        for cid, types in sorted(order_watches.items()):
            for t in sorted(types):
                if t in ("buy", "sell"):
                    desired[f"orders:{cid}:{t}"] = (
                        "companyOrders",
                        [{"companyId": cid, "type": t, "offset": 0}],
                    )
        if watch_foundations:
            desired["foundations"] = (
                "foundationList",
                [{"keyword": "", "matchType": "fuzzy", "offset": 0}],
            )
        # 掛單追蹤與成交追蹤共用同一條 companyLog 訂閱（涵蓋第 11 價位以後的新單與秒成交單）
        log_company_ids = set(trade_company_ids or set()) | set(order_watches.keys())
        for cid in sorted(log_company_ids):
            desired[f"log:{cid}"] = ("companyLog", [cid, False, 0])
        # 常駐訂閱系統變數（股價更新／高價釋股／低量釋股區間與門檻，單一連線 0 次/分）
        desired["variables"] = ("variables", [])

        # 在同步鎖內原子更新 _desired_subs 並取消不再需要的訂閱，避免並發 sync_subscriptions 交錯誤退
        async with self._sub_sync_lock:
            self._desired_subs = desired
            tracked_keys = (
                set(self._active_subs.keys())
                | set(self._ready_keys)
                | set(self._sub_sent_at.keys())
                | set(self._sub_retry_attempts.keys())
                | set(self._failed_subs.keys())
                | set(self._pending_retry_counts.keys())
            )
            to_remove = [k for k in tracked_keys if k not in self._desired_subs]
            for key in to_remove:
                sub_id = self._active_subs.pop(key, None)
                self._ready_keys.discard(key)
                self._sub_sent_at.pop(key, None)
                self._sub_retry_attempts.pop(key, None)
                self._failed_subs.pop(key, None)
                if self._pending_retry_counts.get(key, 0) > 0:
                    self._bump_sub_generation(key)
                else:
                    self._sub_key_generations.pop(key, None)
                    self._pending_retry_counts.pop(key, None)
                if sub_id:
                    self._id_to_key.pop(sub_id, None)
                    if self._connected and self._ws is not None:
                        try:
                            await self._send_json({"msg": "unsub", "id": sub_id})
                        except Exception:
                            pass
            if not self._connected or self._ws is None:
                return
            to_add = [k for k in self._desired_subs.keys() if k not in self._active_subs]

        if to_add:
            self._resub_state = "syncing"
        # 新增尚未訂閱的項目（先取得限流額度，再二次確認仍於 desired 才註冊與送出）
        for idx, key in enumerate(to_add):
            try:
                sent = await self._send_sub_if_desired(key)
            except Exception as sync_exc:
                self._resub_state = "degraded"
                self._log.warning("增量同步 DDP 訂閱失敗 (%s)，已排程背景補償重試: %s", key, sync_exc)
                self._ensure_compensation_task()
                break
            if sent and idx < len(to_add) - 1:
                await asyncio.sleep(0.35)
        self._refresh_resub_state()

    async def _send_sub_if_desired(self, key: str, *, require_running: bool = False) -> bool:
        """先等待滑動視窗限流，再在同步鎖內確認訂閱仍於 _desired_subs 且尚未啟用後才註冊與送出 sub。"""
        if key not in self._desired_subs or key in self._active_subs:
            return False
        await self._acquire_sub_slot()
        async with self._sub_sync_lock:
            if require_running and not self._running:
                return False
            if not self._connected or self._ws is None:
                return False
            if key not in self._desired_subs or key in self._active_subs:
                return False
            pub_name, params = self._desired_subs[key]
            sub_id = str(uuid.uuid4())
            self._active_subs[key] = sub_id
            self._id_to_key[sub_id] = key
            self._sub_sent_at[key] = time.monotonic()
            try:
                await self._send_json(
                    {"msg": "sub", "id": sub_id, "name": pub_name, "params": params}
                )
            except Exception:
                self._active_subs.pop(key, None)
                self._id_to_key.pop(sub_id, None)
                self._sub_sent_at.pop(key, None)
                raise
            return True

    async def _acquire_sub_slot(self) -> None:
        """滑動時間視窗限流：透過共用限流器確保長短連線合計每分鐘 sub 請求不超過伺服器上限。"""
        await self._sub_rate_limiter.acquire()

    def _bump_sub_generation(self, key: str) -> int:
        """遞增單一訂閱鍵的世代編號，使先前已排程但尚未執行的延遲重試工作自動失效。"""
        gen = self._sub_key_generations.get(key, 0) + 1
        self._sub_key_generations[key] = gen
        return gen

    def _prune_generation_if_idle(self, key: str) -> None:
        """若訂閱鍵已無待執行重試且不在任何活躍／追蹤集合中，清除其世代紀錄以防長期累積。"""
        if self._pending_retry_counts.get(key, 0) > 0:
            return
        self._pending_retry_counts.pop(key, None)
        if (
            key not in self._desired_subs
            and key not in self._active_subs
            and key not in self._sub_retry_attempts
            and key not in self._failed_subs
            and key not in self._ready_keys
            and key not in self._sub_sent_at
        ):
            self._sub_key_generations.pop(key, None)

    def _bump_all_sub_generations(self) -> None:
        """連線重建或中斷時遞增仍有待執行重試之訂閱鍵世代，並清理閒置鍵避免字典無限增長。"""
        pending_keys = {k for k, cnt in self._pending_retry_counts.items() if cnt > 0}
        for key in pending_keys:
            self._sub_key_generations[key] = self._sub_key_generations.get(key, 0) + 1
        for key in list(self._sub_key_generations.keys()):
            if key not in pending_keys and key not in self._desired_subs:
                self._sub_key_generations.pop(key, None)

    def _schedule_sub_retry(self, key: str, delay: float) -> asyncio.Task:
        """排程單筆延遲重試工作，並綁定排程當下的 generation token 與生命週期計數。"""
        expected_gen = self._sub_key_generations.get(key, 0)
        self._pending_retry_counts[key] = self._pending_retry_counts.get(key, 0) + 1

        async def _runner() -> None:
            try:
                if self._sub_key_generations.get(key, 0) != expected_gen:
                    return
                await self._retry_single_sub(key, delay=delay)
            finally:
                rem = self._pending_retry_counts.get(key, 0) - 1
                if rem > 0:
                    self._pending_retry_counts[key] = rem
                else:
                    self._pending_retry_counts.pop(key, None)
                self._prune_generation_if_idle(key)

        return asyncio.create_task(_runner())

    async def _retry_single_sub(self, key: str, delay: float = 20.0) -> None:
        """若長連線訂閱因伺服器限流或暫時錯誤遭拒（nosub／timeout），經指數退避後自動補訂。"""
        expected_gen = self._sub_key_generations.get(key, 0)
        self._pending_retry_counts[key] = self._pending_retry_counts.get(key, 0) + 1
        try:
            await asyncio.sleep(delay)
            if self._sub_key_generations.get(key, 0) != expected_gen:
                return
            if not self._running or not self._connected or self._ws is None:
                return
            try:
                if await self._send_sub_if_desired(key, require_running=True):
                    self._log.info("已自動重試補訂長連線：%s", key)
            except Exception:
                pass
        finally:
            rem = self._pending_retry_counts.get(key, 0) - 1
            if rem > 0:
                self._pending_retry_counts[key] = rem
            else:
                self._pending_retry_counts.pop(key, None)
            self._prune_generation_if_idle(key)

    def seed_foundation_invest_snapshots(
        self,
        snapshots: dict[str, list[dict]],
        *,
        only_if_unready: bool = False,
    ) -> None:
        """預載新創投資基準快照至 _foundation_prev_invest，供下次 foundations ready 比對補發異動。"""
        for fid, invest_list in (snapshots or {}).items():
            fid_str = str(fid or "").strip()
            if not fid_str or not isinstance(invest_list, list):
                continue
            if only_if_unready and ("foundations" in self._ready_keys) and (fid_str in self.docs["foundations"]):
                continue
            self._foundation_prev_invest.setdefault(
                fid_str,
                [dict(i) for i in invest_list if isinstance(i, dict)],
            )

    async def _resubscribe_all(self) -> None:
        async with self._sub_sync_lock:
            self._active_subs.clear()
            self._id_to_key.clear()
            self._ready_keys.clear()
            self._sub_sent_at.clear()
            self._sub_retry_attempts.clear()
            self._bump_all_sub_generations()
            for fid, fdoc in self.docs["foundations"].items():
                if isinstance(fdoc, dict):
                    self._foundation_prev_invest.setdefault(
                        str(fid),
                        [dict(i) for i in (fdoc.get("invest") or []) if isinstance(i, dict)],
                    )
            self.docs["foundations"].clear()
            self.docs["log"].clear()
            keys = list(self._desired_subs.keys())
        for idx, key in enumerate(keys):
            sent = await self._send_sub_if_desired(key)
            if sent and idx < len(keys) - 1:
                await asyncio.sleep(0.35)

    async def _check_sub_ready_timeouts(self) -> int:
        """檢查已送出 sub 但超過 _sub_ready_timeout_sec 仍未收到 ready/nosub 的訂閱，執行 unsub 並有限次補償重試。"""
        if not self._connected or self._ws is None:
            return 0
        now_mono = time.monotonic()
        timed_out: list[tuple[str, str]] = []
        async with self._sub_sync_lock:
            for key, sub_id in list(self._active_subs.items()):
                if key in self._ready_keys:
                    self._sub_sent_at.pop(key, None)
                    continue
                sent_ts = self._sub_sent_at.get(key)
                if sent_ts is not None and (now_mono - sent_ts) >= self._sub_ready_timeout_sec:
                    self._active_subs.pop(key, None)
                    self._id_to_key.pop(sub_id, None)
                    self._sub_sent_at.pop(key, None)
                    timed_out.append((key, sub_id))
        if not timed_out:
            return 0
        for key, sub_id in timed_out:
            try:
                await self._send_json({"msg": "unsub", "id": sub_id})
            except Exception:
                pass
            if key not in self._desired_subs:
                continue
            attempt = self._sub_retry_attempts.get(key, 0) + 1
            if attempt <= 3 and self._running:
                self._sub_retry_attempts[key] = attempt
                self._resub_state = "degraded"
                retry_delay = min(30.0, 5.0 * (2 ** (attempt - 1)))
                self._log.warning(
                    "DDP 訂閱等待 READY ACK 超時 (%s)，第 %d/3 次將於 %.0f 秒後重試",
                    key,
                    attempt,
                    retry_delay,
                )
                self._schedule_sub_retry(key, delay=retry_delay)
            else:
                self._sub_retry_attempts.pop(key, None)
                self._failed_subs[key] = "READY ACK timeout"
                self._log.warning("DDP 訂閱多次等待 READY ACK 超時，標記為失敗: %s", key)
        self._refresh_resub_state()
        return len(timed_out)

    async def _handle_message(self, msg: dict[str, Any]) -> None:
        mtype = msg.get("msg")

        if mtype == "ping":
            await self._send_json({"msg": "pong", "id": msg.get("id")})
            return
        if mtype == "pong":
            return

        if mtype == "ready":
            ready_added = False
            for sid in msg.get("subs", []):
                key = self._id_to_key.get(sid)
                if key:
                    if key not in self._ready_keys:
                        ready_added = True
                    self._ready_keys.add(key)
                    self._sub_sent_at.pop(key, None)
                    self._failed_subs.pop(key, None)
                    self._sub_retry_attempts.pop(key, None)
                    if key == "variables" and self.on_variable_changed:
                        await self._enqueue_callback(
                            self.on_variable_changed("__ready__", None, None, self.get_variables_snapshot())
                        )
                    elif key == "foundations" and self._foundation_prev_invest:
                        prev_map = dict(self._foundation_prev_invest)
                        self._foundation_prev_invest.clear()
                        if self.on_foundation_changed:
                            for fid, old_invest in prev_map.items():
                                cur_doc = self.docs["foundations"].get(fid)
                                if not isinstance(cur_doc, dict):
                                    continue
                                new_invest = [
                                    dict(i) for i in (cur_doc.get("invest") or []) if isinstance(i, dict)
                                ]
                                if new_invest != old_invest:
                                    snap = dict(cur_doc)
                                    snap["invest"] = new_invest
                                    await self._enqueue_callback(self.on_foundation_changed(snap, old_invest))
                    elif key.startswith("log:") and self.on_log_ready:
                        cid = key[4:]
                        company_logs = [
                            dict(d)
                            for d in self.docs["log"].values()
                            if str(d.get("companyId") or "") == cid
                        ]
                        company_logs.sort(key=lambda d: _ejson_date_ms(d.get("createdAt")))
                        await self._enqueue_callback(self.on_log_ready(cid, company_logs))
            prev_state = self._resub_state
            new_state = self._refresh_resub_state()
            if ready_added and not (new_state != prev_state and new_state in ("synced", "partial_failure")):
                self._emit_connection_state("sync_progress", None, 0.0)
            return

        if mtype == "nosub":
            sid = msg.get("id")
            key = self._id_to_key.pop(sid, None) if sid else None
            if key:
                self._active_subs.pop(key, None)
                self._ready_keys.discard(key)
                self._sub_sent_at.pop(key, None)
            err = msg.get("error")
            if err:
                self._log.warning("長連線訂閱被拒 (%s): %s", key, err)
                reason_txt = (
                    str(err.get("reason") or err.get("error") or err)
                    if isinstance(err, dict)
                    else str(err)
                )
                if _is_rate_limit_error(err):
                    self._resub_state = "degraded"
                    attempt = self._sub_retry_attempts.get(str(key), 0) + 1
                    if key:
                        self._sub_retry_attempts[key] = attempt
                    retry_delay = min(120.0, 20.0 * (2 ** min(attempt - 1, 3))) + random.uniform(0.5, 5.0)
                    if self.on_rate_limited:
                        await self._enqueue_callback(
                            self.on_rate_limited("ddp_realtime", str(key or "unknown"), reason_txt, retry_delay)
                        )
                    if key in self._desired_subs and self._running:
                        self._schedule_sub_retry(key, delay=retry_delay)
                elif _is_permanent_nosub_error(err):
                    if key:
                        self._sub_retry_attempts.pop(key, None)
                        if key in self._desired_subs:
                            self._failed_subs[key] = reason_txt
                else:
                    # 5xx／暫時性／未知錯誤：允許有限次（最多 3 次）指數退避重試，超過上限才標記為 partial_failure
                    if key and key in self._desired_subs:
                        attempt = self._sub_retry_attempts.get(key, 0) + 1
                        if attempt <= 3 and self._running:
                            self._sub_retry_attempts[key] = attempt
                            self._resub_state = "degraded"
                            retry_delay = min(30.0, 5.0 * (2 ** (attempt - 1)))
                            self._log.warning(
                                "長連線訂閱暫時失敗 (%s)，第 %d/3 次將於 %.0f 秒後重試: %s",
                                key,
                                attempt,
                                retry_delay,
                                reason_txt,
                            )
                            self._schedule_sub_retry(key, delay=retry_delay)
                        else:
                            self._sub_retry_attempts.pop(key, None)
                            self._failed_subs[key] = reason_txt
                self._refresh_resub_state()
            return

        col = msg.get("collection")
        doc_id = msg.get("id")
        if col not in self.docs or not doc_id:
            return

        if mtype == "added":
            fields = dict(msg.get("fields", {}))
            fields["_id"] = doc_id
            if (
                col == "foundations"
                and "foundations" not in self._ready_keys
                and doc_id in self.docs["foundations"]
                and doc_id not in self._foundation_prev_invest
            ):
                prev_doc = self.docs["foundations"].get(doc_id)
                if isinstance(prev_doc, dict):
                    self._foundation_prev_invest[str(doc_id)] = [
                        dict(i) for i in (prev_doc.get("invest") or []) if isinstance(i, dict)
                    ]
            self.docs[col][doc_id] = fields

            if col == "orders" and self.on_order_added:
                cid = fields.get("companyId", "")
                otype_raw = fields.get("orderType", "")
                t_key = "buy" if otype_raw == "購入" else ("sell" if otype_raw == "賣出" else "")
                if f"orders:{cid}:{t_key}" in self._ready_keys:
                    await self._enqueue_callback(self.on_order_added(dict(fields)))

            elif col == "foundations" and self.on_foundation_added:
                if "foundations" in self._ready_keys:
                    await self._enqueue_callback(self.on_foundation_added(dict(fields)))

            elif col == "log":
                cid = str(fields.get("companyId") or "")
                if f"log:{cid}" in self._ready_keys:
                    ltype = fields.get("logType")
                    if ltype == "交易紀錄" and self.on_trade_added:
                        await self._enqueue_callback(self.on_trade_added(dict(fields)))
                    elif ltype in ("購買下單", "販賣下單", "公司釋股") and self.on_order_added:
                        if ltype == "公司釋股":
                            uid = "!system"
                        else:
                            raw_uids = fields.get("userId")
                            uid = raw_uids[0] if isinstance(raw_uids, list) and raw_uids else (str(raw_uids or ""))
                        data = fields.get("data") or {}
                        synth_order = {
                            "_id": f"log:{doc_id}",
                            "companyId": cid,
                            "orderType": "購入" if ltype == "購買下單" else "賣出",
                            "userId": str(uid),
                            "unitPrice": data.get("price"),
                            "amount": data.get("amount", 0),
                            "done": 0,
                            "createdAt": fields.get("createdAt"),
                            "_source": "log",
                        }
                        await self._enqueue_callback(self.on_order_added(synth_order))
                    elif ltype == "取消下單" and self.on_order_cancelled:
                        await self._enqueue_callback(self.on_order_cancelled(dict(fields)))

            elif col == "companies" and self.on_company_changed:
                # 首次 added 也觸發一次比對（用來補通知斷線期間發生的股價變動或達標）
                await self._enqueue_callback(self.on_company_changed(dict(fields), None, None))

            elif col == "variables" and self.on_variable_changed:
                if "variables" in self._ready_keys:
                    await self._enqueue_callback(
                        self.on_variable_changed(str(doc_id), None, fields.get("value"), self.get_variables_snapshot())
                    )

        elif mtype == "changed":
            existing = self.docs[col].get(doc_id)
            if existing is None:
                existing = {"_id": doc_id}
                self.docs[col][doc_id] = existing

            old_last = existing.get("lastPrice")
            old_list = existing.get("listPrice")
            old_val = existing.get("value")
            old_invest = (
                [dict(x) for x in (existing.get("invest") or []) if isinstance(x, dict)]
                if col == "foundations"
                else []
            )
            changed_fields = msg.get("fields") or {}
            cleared_fields = msg.get("cleared") or []

            for k, v in changed_fields.items():
                existing[k] = v
            for k in cleared_fields:
                existing.pop(k, None)

            if col == "companies" and self.on_company_changed:
                new_last = existing.get("lastPrice")
                new_list = existing.get("listPrice")
                if new_last != old_last or new_list != old_list:
                    await self._enqueue_callback(self.on_company_changed(dict(existing), old_last, old_list))
            elif col == "foundations" and self.on_foundation_changed:
                if "foundations" in self._ready_keys and (
                    "invest" in changed_fields or "invest" in cleared_fields
                ):
                    snap = dict(existing)
                    snap["invest"] = [
                        dict(x) for x in (existing.get("invest") or []) if isinstance(x, dict)
                    ]
                    await self._enqueue_callback(self.on_foundation_changed(snap, old_invest))
            elif col == "variables" and self.on_variable_changed:
                new_val = existing.get("value")
                if new_val != old_val:
                    await self._enqueue_callback(
                        self.on_variable_changed(str(doc_id), old_val, new_val, self.get_variables_snapshot())
                    )

        elif mtype == "removed":
            self.docs[col].pop(doc_id, None)

    _PF_INVALIDATING_STATES = frozenset({"synced", "connected", "reconnected", "disconnected"})

    def _emit_connection_state(self, state: str, reason: str | None, metric_sec: float) -> None:
        if state in self._PF_INVALIDATING_STATES:
            self._state_event_seq = int(getattr(self, "_state_event_seq", 0)) + 1
        event_seq = int(getattr(self, "_state_event_seq", 0))
        if not self.on_connection_state:
            return
        cb = self.on_connection_state

        async def _runner() -> None:
            if state == "partial_failure" and int(getattr(self, "_state_event_seq", 0)) != event_seq:
                return
            try:
                await cb(state, reason, metric_sec)
            except Exception as cb_exc:
                self._log.warning("執行 DDP 連線狀態回呼 (%s) 失敗: %s", state, cb_exc)

        _t = asyncio.create_task(_runner())
        self._bg_tasks.add(_t)
        _t.add_done_callback(self._bg_tasks.discard)

    async def _run_loop(self) -> None:
        backoff = 1.0
        while self._running:
            keepalive_task: asyncio.Task[None] | None = None
            resub_task: asyncio.Task[None] | None = None
            try:
                async with websockets.connect(
                    DDP_URL,
                    origin=BASE_URL,
                    user_agent_header=DDP_WS_USER_AGENT,
                    open_timeout=15.0,
                    ping_interval=20.0,
                    ping_timeout=15.0,
                ) as ws:
                    self._ws = ws
                    await self._send_json({"msg": "connect", "version": "1", "support": ["1"]})

                    while True:
                        raw = await asyncio.wait_for(ws.recv(), timeout=15.0)
                        msg = json.loads(raw)
                        if msg.get("msg") == "connected":
                            break
                        if msg.get("msg") == "ping":
                            await self._send_json({"msg": "pong", "id": msg.get("id")})

                    self._connected = True
                    backoff = 1.0
                    # 只要曾經建立過連線，或先前已觸發過斷線紀錄，本次恢復都應視為 reconnected
                    was_disconnected = self._has_connected_once or (self._disconnected_at is not None)
                    self._has_connected_once = True
                    self._log.info("Meteor DDP 常駐長連線已建立，開始背景同步 %d 項訂閱。", len(self._desired_subs))

                    # 先在背景啟動重訂與心跳，避免限流等待阻塞 WebSocket 讀取迴圈與伺服器 ping/pong 回應
                    async def _run_resubscribe() -> None:
                        retry_delay = 5.0
                        first_pass = True
                        while self._running and self._connected and self._ws is ws:
                            self._resub_state = "syncing"
                            try:
                                if first_pass:
                                    await self._resubscribe_all()
                                    first_pass = False
                                else:
                                    # 補償重試僅補送尚未啟用的訂閱，避免清除已恢復項目
                                    async with self._sub_sync_lock:
                                        missing_keys = [
                                            k for k in self._desired_subs.keys() if k not in self._active_subs
                                        ]
                                    for idx, key in enumerate(missing_keys):
                                        if not (self._running and self._connected and self._ws is ws):
                                            return
                                        sent = await self._send_sub_if_desired(key, require_running=True)
                                        if sent and idx < len(missing_keys) - 1:
                                            await asyncio.sleep(0.35)
                                # 所有請求均已送出後交由 _refresh_resub_state() 依伺服器 ready 回覆判定是否 synced
                                if all(k in self._active_subs or k in self._failed_subs for k in self._desired_subs):
                                    self._refresh_resub_state()
                                    return
                                self._resub_state = "degraded"
                            except asyncio.CancelledError:
                                raise
                            except Exception as resub_exc:
                                self._resub_state = "degraded"
                                self._log.warning(
                                    "背景重訂 DDP 訂閱失敗，%.0f 秒後補償重試: %s",
                                    retry_delay,
                                    resub_exc,
                                )
                            if not (self._running and self._connected and self._ws is ws):
                                return
                            await asyncio.sleep(retry_delay)
                            retry_delay = min(30.0, retry_delay * 2.0)

                    resub_task = asyncio.create_task(_run_resubscribe())

                    # 每 15 秒檢查單項訂閱 READY ACK 超時，並維持約每 25 秒發送 Meteor DDP 應用層文字心跳
                    async def _ddp_keepalive_loop() -> None:
                        seq = 0
                        last_ping = time.monotonic()
                        while self._running and self._connected and self._ws is ws:
                            await asyncio.sleep(15.0)
                            if not (self._running and self._connected and self._ws is ws):
                                break
                            try:
                                await self._check_sub_ready_timeouts()
                            except Exception as to_exc:
                                self._log.debug("檢查 DDP READY ACK 超時失敗: %s", to_exc)
                            if (time.monotonic() - last_ping) >= 25.0:
                                seq += 1
                                last_ping = time.monotonic()
                                try:
                                    await self._send_json({"msg": "ping", "id": f"ka-{seq}"})
                                except Exception:
                                    break

                    keepalive_task = asyncio.create_task(_ddp_keepalive_loop())

                    if was_disconnected:
                        downtime = max(0.0, time.time() - (self._disconnected_at or time.time()))
                        self._disconnected_at = None
                        self._emit_connection_state("reconnected", None, downtime)
                    else:
                        self._emit_connection_state("connected", None, 0.0)

                    async for raw in ws:
                        if not self._running:
                            break
                        try:
                            msg = json.loads(raw)
                            await self._handle_message(msg)
                        except Exception as msg_exc:
                            self._log.warning("處理 DDP 推送封包失敗: %s", msg_exc)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._log.warning("DDP 常駐長連線中斷，%.0f 秒後自動重連: %s", backoff, exc)
                if self._disconnected_at is None:
                    self._disconnected_at = time.time()
                if self._running:
                    self._emit_connection_state("disconnected", str(exc), backoff)
            finally:
                for bg_task in (resub_task, keepalive_task, self._compensation_task):
                    if bg_task is not None and not bg_task.done():
                        bg_task.cancel()
                        try:
                            await bg_task
                        except asyncio.CancelledError:
                            pass
                self._compensation_task = None
                self._connected = False
                self._resub_state = "idle"
                self._ws = None
                self._active_subs.clear()
                self._id_to_key.clear()
                self._ready_keys.clear()
                self._sub_sent_at.clear()
                self._failed_subs.clear()
                self._sub_retry_attempts.clear()
                self._bump_all_sub_generations()

            if self._running:
                await asyncio.sleep(backoff)
                backoff = min(30.0, backoff * 2.0)