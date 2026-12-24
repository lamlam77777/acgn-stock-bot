"""VIP 升級通知、Lv.5 名單異動監察與第 7 名專屬全數 Lv.4 威脅提醒模組。

遵循單向依賴規範（嚴禁執行期 import bot），透過顯式 install(bot=...) 注入執行期相依，
並將所有 SQLite 存取透過 await bot._run_db(...) 離線執行以避免阻塞 asyncio 事件迴圈。
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from collections import defaultdict
from typing import TYPE_CHECKING, Any, cast

import discord

from acgnbot.config import (
    VIP_LV5_MAX_SLOTS,
    VIP_PAGINATION_MAX_PAGES,
    VIP_POLL_CONCURRENCY,
)
from acgnbot.formatting import (
    _build_push_content,
    build_allowed_mentions,
    _ejson_unix_ms,
    _set_timed_footer,
    format_mentions,
    is_special_account_id,
)
from acgnbot.logsetup import log
from ddp_client import BASE_URL, get_vip_thresholds, round_vip_score

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)
_vip_cycle_lock: asyncio.Lock | None = None


def install(*, bot: ACGNStockBot) -> None:
    """由 bot.py 啟動階段顯式注入 ACGNStockBot 實例。"""
    globals().update(bot=bot)


def _get_vip_cycle_lock() -> asyncio.Lock:
    """取得模組層級輪詢互斥鎖，防止多輪排程重疊競爭。"""
    global _vip_cycle_lock
    if _vip_cycle_lock is None:
        _vip_cycle_lock = asyncio.Lock()
    return _vip_cycle_lock


def _fmt_vip_score(score: float) -> str:
    """格式化 VIP 分數（千分位＋最多小數 3 位，去除尾端多餘 0）。"""
    val = round_vip_score(float(score or 0.0))
    txt = f"{val:,.3f}".rstrip("0").rstrip(".")
    return txt if txt and txt != "-0" else "0"


_empty_confirm_streak: dict[str, int] = {}


def _escape_md_link_text(text: str) -> str:
    """跳脫文字中的 Markdown 連結括號與反斜線，避免 Embed 內遭注入可點擊連結。"""
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _format_player_link(user_id: str, display_name: str) -> str:
    """產生玩家名稱與主站個人頁 Markdown 連結（跳脫名稱中的連結括號字元）。"""
    uid = str(user_id or "").strip()
    raw_name = (display_name or uid[:8] or "未知玩家").strip()
    safe_name = _escape_md_link_text(raw_name)
    if not uid or is_special_account_id(uid):
        return safe_name
    return f"[{safe_name}]({BASE_URL}/accountInfo/{uid})"


def _join_embed_lines_within_limit(
    lines: list[str],
    *,
    total_count: int,
    overflow_fmt: str = "…另有 `{rem}` 位",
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


def normalize_lv5_entries(vips: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """將 companyVips(level=5) 依官方排名規則 (-score, createdAtMs, userId) 正規化並附帶 1-based 名次。"""
    dedup: dict[str, dict[str, Any]] = {}
    for row in vips or []:
        if not isinstance(row, dict):
            continue
        uid = str(row.get("userId") or "").strip()
        if not uid:
            continue
        score = round_vip_score(float(row.get("score") or 0.0))
        created_ms = _ejson_unix_ms(row.get("createdAt")) or 0
        prev = dedup.get(uid)
        if prev is None or (score, -created_ms) > (float(prev["score"]), -int(prev["createdAtMs"])):
            dedup[uid] = {
                "userId": uid,
                "score": score,
                "createdAtMs": created_ms,
            }

    ordered = sorted(
        dedup.values(),
        key=lambda item: (-float(item["score"]), int(item["createdAtMs"]), str(item["userId"])),
    )
    result: list[dict[str, Any]] = []
    for idx, item in enumerate(ordered, start=1):
        result.append(
            {
                "userId": str(item["userId"]),
                "score": float(item["score"]),
                "createdAtMs": int(item["createdAtMs"]),
                "rank": idx,
            }
        )
    return result


def normalize_lv4_score_map(vips: list[dict[str, Any]] | None) -> dict[str, float]:
    """將 companyVips(level=4) 轉為 {userId: score} 對照表。"""
    scores: dict[str, float] = {}
    for row in vips or []:
        if not isinstance(row, dict):
            continue
        uid = str(row.get("userId") or "").strip()
        if not uid:
            continue
        score = round_vip_score(float(row.get("score") or 0.0))
        prev = scores.get(uid)
        if prev is None or score > prev:
            scores[uid] = score
    return scores


def compute_personal_vip_changes(
    old_levels: dict[str, tuple[int, float]],
    new_levels: dict[str, tuple[int, float]],
    target_company_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """
    比對單一玩家個人 VIP 等級異動：
    - 實際升級（new_level > old_level，含 Lv.0->1、Lv.2->3、Lv.4->5）一律通知。
    - 降級僅通知 Lv.5 降級（old_level == 5 且 new_level < 5）。
    - 一般降級（例如換季導致 Lv.3->Lv.2）一律忽略不通知。
    """
    candidate_cids = set(old_levels.keys()) | set(new_levels.keys())
    if target_company_ids is not None:
        candidate_cids &= target_company_ids

    changes: list[dict[str, Any]] = []
    for cid in sorted(candidate_cids):
        if not cid:
            continue
        old_lvl, old_score = old_levels.get(cid, (0, 0.0))
        new_lvl, new_score = new_levels.get(cid, (0, 0.0))
        old_lvl_i = max(0, min(5, int(old_lvl)))
        new_lvl_i = max(0, min(5, int(new_lvl)))
        old_sc = round_vip_score(float(old_score or 0.0))
        new_sc = round_vip_score(float(new_score or 0.0))

        if new_lvl_i > old_lvl_i:
            changes.append(
                {
                    "kind": "upgrade",
                    "company_id": cid,
                    "old_level": old_lvl_i,
                    "new_level": new_lvl_i,
                    "old_score": old_sc,
                    "new_score": new_sc,
                }
            )
        elif old_lvl_i == 5 and new_lvl_i < 5:
            changes.append(
                {
                    "kind": "lv5_downgrade",
                    "company_id": cid,
                    "old_level": old_lvl_i,
                    "new_level": new_lvl_i,
                    "old_score": old_sc,
                    "new_score": new_sc,
                }
            )
    return changes


def compute_lv5_roster_diff(
    old_entries: list[dict[str, Any]],
    new_entries: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """比對公司 Lv.5 名單進出異動；若成員集合完全未變動則回傳 None。"""
    old_by_uid = {
        str(entry["userId"]): entry
        for entry in old_entries
        if isinstance(entry, dict) and entry.get("userId")
    }
    new_by_uid = {
        str(entry["userId"]): entry
        for entry in new_entries
        if isinstance(entry, dict) and entry.get("userId")
    }
    entered = [entry for entry in new_entries if str(entry.get("userId") or "") not in old_by_uid]
    dropped = [entry for entry in old_entries if str(entry.get("userId") or "") not in new_by_uid]
    if not entered and not dropped:
        return None
    return {
        "entered": entered,
        "dropped": dropped,
        "lv5_count": len(new_entries),
        "new_entries": new_entries,
    }


def compute_rank7_lv4_threats(
    old_lv4_scores: dict[str, float],
    new_lv4_scores: dict[str, float],
    rank7_score: float,
) -> list[dict[str, Any]]:
    """
    比對全數 Lv.4 玩家分數快照，找出所有分數上升或新進入 Lv.4 的威脅對象。
    回傳清單依「距離第 7 名分數差由小到大（最逼近者排最前）」排序。
    """
    r7 = round_vip_score(float(rank7_score or 0.0))
    threats: list[dict[str, Any]] = []
    for uid, raw_new in new_lv4_scores.items():
        if not uid:
            continue
        new_sc = round_vip_score(float(raw_new or 0.0))
        if uid not in old_lv4_scores:
            threats.append(
                {
                    "userId": uid,
                    "is_new": True,
                    "old_score": None,
                    "new_score": new_sc,
                    "delta": None,
                    "gap_to_rank7": round_vip_score(r7 - new_sc),
                }
            )
        else:
            old_sc = round_vip_score(float(old_lv4_scores[uid] or 0.0))
            delta = round_vip_score(new_sc - old_sc)
            if delta > 0.0:
                threats.append(
                    {
                        "userId": uid,
                        "is_new": False,
                        "old_score": old_sc,
                        "new_score": new_sc,
                        "delta": delta,
                        "gap_to_rank7": round_vip_score(r7 - new_sc),
                    }
                )

    threats.sort(key=lambda item: (float(item["gap_to_rank7"]), -float(item["new_score"]), str(item["userId"])))
    return threats


def _build_lv5_threshold_summary(
    lv5_entries: list[dict[str, Any]],
    capital: int = 0,
) -> str:
    """組裝最新 Lv.5 人數、基礎門檻與第 7 名競爭線摘要文字。"""
    lv5_cnt = len(lv5_entries)
    base_lv5 = get_vip_thresholds(capital)[5] if capital > 0 else 0.0
    full_tag = "（滿額）" if lv5_cnt >= VIP_LV5_MAX_SLOTS else ""
    lines = [f"• 最新 Lv.5 人數：**`{lv5_cnt} / {VIP_LV5_MAX_SLOTS}` 人**{full_tag}"]

    rank7_score: float | None = (
        round_vip_score(float(lv5_entries[VIP_LV5_MAX_SLOTS - 1]["score"]))
        if lv5_cnt >= VIP_LV5_MAX_SLOTS
        else None
    )
    if base_lv5 > 0:
        lines.append(f"• 基礎 Lv.5 門檻：`{_fmt_vip_score(base_lv5)}`")
    if rank7_score is not None:
        if base_lv5 <= 0 or rank7_score >= base_lv5:
            next_entry = round_vip_score(rank7_score + 0.001)
            lines.append(
                f"• 實時進榜門檻：第 7 名 `{_fmt_vip_score(rank7_score)}`（須超越 **`{_fmt_vip_score(next_entry)}`**）"
            )
        else:
            lines.append(f"• 實時進榜門檻：維持基礎門檻 `{_fmt_vip_score(base_lv5)}`（第 7 名 `{_fmt_vip_score(rank7_score)}`）")
    elif base_lv5 > 0:
        lines.append(f"• 實時進榜門檻：尚未滿額，達基礎門檻 **`{_fmt_vip_score(base_lv5)}`** 即可進榜")
    return "\n".join(lines)


def build_personal_vip_change_embed(
    *,
    company_id: str,
    company_name: str,
    acgn_user_id: str,
    player_name: str,
    change: dict[str, Any],
    capital: int = 0,
    lv5_entries: list[dict[str, Any]] | None = None,
    thumbnail_url: str | None = None,
) -> discord.Embed:
    """建立個人 VIP 升級或 Lv.5 降級通知 Embed。"""
    kind = str(change.get("kind") or "upgrade")
    old_lvl = int(change.get("old_level") or 0)
    new_lvl = int(change.get("new_level") or 0)
    old_score = float(change.get("old_score") or 0.0)
    new_score = float(change.get("new_score") or 0.0)
    score_delta = round_vip_score(new_score - old_score)
    cname = company_name or company_id
    player_link = _format_player_link(acgn_user_id, player_name)

    if kind == "lv5_downgrade":
        title = f"⚠️ [VIP Lv.5 降級] {cname}"
        color = discord.Color.red()
        desc = f"{player_link} 在 **{_escape_md_link_text(cname)}** 的 VIP 等級已從 **Lv.5** 降至 **Lv.{new_lvl}**。"
    else:
        title = f"🎉 [VIP 升級] {cname}"
        color = discord.Color.gold() if new_lvl == 5 else discord.Color.green()
        desc = f"{player_link} 在 **{_escape_md_link_text(cname)}** 的 VIP 等級已提升至 **Lv.{new_lvl}**！"

    embed = discord.Embed(
        title=title,
        description=desc,
        url=f"{BASE_URL}/company/detail/{company_id}",
        color=color,
    )
    embed.add_field(name="等級變動", value=f"`Lv.{old_lvl}` → **`Lv.{new_lvl}`**", inline=True)
    delta_sign = "+" if score_delta > 0 else ""
    delta_part = f"（`{delta_sign}{_fmt_vip_score(score_delta)}`）" if score_delta != 0 else ""
    embed.add_field(name="目前 VIP 分數", value=f"`{_fmt_vip_score(new_score)}`{delta_part}", inline=True)

    if lv5_entries is not None and (new_lvl == 5 or kind == "lv5_downgrade"):
        user_rank: int | None = None
        for entry in lv5_entries:
            if str(entry.get("userId") or "") == acgn_user_id:
                user_rank = int(entry.get("rank") or 0) or None
                break
        summary = _build_lv5_threshold_summary(lv5_entries, capital=capital)
        if user_rank is not None:
            summary = f"• 目前 Lv.5 排名：**第 `{user_rank}` 名**\n{summary}"
        embed.add_field(name="👑 Lv.5 席次與門檻", value=summary, inline=False)

    if thumbnail_url and thumbnail_url.startswith(("http://", "https://")):
        embed.set_thumbnail(url=thumbnail_url)
    _set_timed_footer(embed, "VIP 監察輪詢通知（僅通知實際升級與 Lv.5 降級）")
    return embed


def build_lv5_roster_change_embed(
    *,
    company_id: str,
    company_name: str,
    roster_diff: dict[str, Any],
    player_names: dict[str, str],
    capital: int = 0,
    thumbnail_url: str | None = None,
) -> discord.Embed:
    """建立公司 Lv.5 名單進出異動通知 Embed。"""
    cname = company_name or company_id
    entered: list[dict[str, Any]] = roster_diff.get("entered") or []
    dropped: list[dict[str, Any]] = roster_diff.get("dropped") or []
    new_entries: list[dict[str, Any]] = roster_diff.get("new_entries") or []

    embed = discord.Embed(
        title=f"👑 [VIP Lv.5 名單異動] {cname}",
        url=f"{BASE_URL}/company/detail/{company_id}",
        color=discord.Color.purple(),
    )

    if entered:
        enter_lines = []
        for item in entered[:10]:
            uid = str(item.get("userId") or "")
            rank = int(item.get("rank") or 0)
            score = float(item.get("score") or 0.0)
            plink = _format_player_link(uid, player_names.get(uid, uid[:8]))
            enter_lines.append(f"• `#{rank}` {plink}｜分數 `{_fmt_vip_score(score)}`")
        embed.add_field(
            name=f"🟢 新進榜（{len(entered)} 位）",
            value=_join_embed_lines_within_limit(enter_lines, total_count=len(entered)),
            inline=False,
        )

    if dropped:
        drop_lines = []
        for item in dropped[:10]:
            uid = str(item.get("userId") or "")
            prev_rank = int(item.get("rank") or 0)
            prev_score = float(item.get("score") or 0.0)
            plink = _format_player_link(uid, player_names.get(uid, uid[:8]))
            drop_lines.append(f"• 原 `#{prev_rank}` {plink}｜原分數 `{_fmt_vip_score(prev_score)}`")
        embed.add_field(
            name=f"🔴 掉出名單（{len(dropped)} 位）",
            value=_join_embed_lines_within_limit(drop_lines, total_count=len(dropped)),
            inline=False,
        )

    embed.add_field(
        name="📊 最新 Lv.5 概況",
        value=_build_lv5_threshold_summary(new_entries, capital=capital),
        inline=False,
    )
    if thumbnail_url and thumbnail_url.startswith(("http://", "https://")):
        embed.set_thumbnail(url=thumbnail_url)
    _set_timed_footer(embed, "VIP Lv.5 席次監察通知")
    return embed


def build_rank7_lv4_threat_embed(
    *,
    company_id: str,
    company_name: str,
    rank7_user_id: str,
    rank7_player_name: str,
    rank7_score: float,
    threats: list[dict[str, Any]],
    player_names: dict[str, str],
    thumbnail_url: str | None = None,
) -> discord.Embed:
    """建立第 7 名專屬全數 Lv.4 分數上升／新進威脅提醒 Embed。"""
    cname = company_name or company_id
    r7_score_txt = _fmt_vip_score(rank7_score)
    r7_link = _format_player_link(rank7_user_id, rank7_player_name)
    has_overtake = any(float(t.get("gap_to_rank7") or 0.0) <= 0.0 for t in threats)

    embed = discord.Embed(
        title=f"🚨 [VIP Lv.5 第 7 名威脅提醒] {cname}",
        description=(
            f"{r7_link} 目前位居 **{_escape_md_link_text(cname)}** Lv.5 **第 7 名**（分數 `{r7_score_txt}`），"
            f"偵測到 `{len(threats)}` 位 Lv.4 玩家分數上升或新進入 Lv.4："
        ),
        url=f"{BASE_URL}/company/detail/{company_id}",
        color=discord.Color.red() if has_overtake else discord.Color.orange(),
    )

    threat_lines: list[str] = []
    for item in threats[:10]:
        uid = str(item.get("userId") or "")
        plink = _format_player_link(uid, player_names.get(uid, uid[:8]))
        new_sc = float(item.get("new_score") or 0.0)
        gap = float(item.get("gap_to_rank7") or 0.0)
        if item.get("is_new"):
            delta_txt = "新進 Lv.4"
        else:
            delta_val = float(item.get("delta") or 0.0)
            delta_txt = f"+{_fmt_vip_score(delta_val)}"

        if gap > 0:
            gap_txt = f"距第 7 名差 `{_fmt_vip_score(gap)}`"
        elif gap == 0:
            gap_txt = "已追平第 7 名（`0`）"
        else:
            gap_txt = f"已超越第 7 名 **`+{_fmt_vip_score(abs(gap))}`**"

        threat_lines.append(
            f"• {plink}｜`{delta_txt}` → 目前 `{_fmt_vip_score(new_sc)}`｜{gap_txt}"
        )

    embed.add_field(
        name=f"⚔️ 逼近中的 Lv.4 玩家（共 {len(threats)} 位）",
        value=_join_embed_lines_within_limit(
            threat_lines,
            total_count=len(threats),
            overflow_fmt="…另有 `{rem}` 位分數上升或新進 Lv.4 玩家",
        ),
        inline=False,
    )
    if thumbnail_url and thumbnail_url.startswith(("http://", "https://")):
        embed.set_thumbnail(url=thumbnail_url)
    _set_timed_footer(embed, "僅在你位於 Lv.5 第 7 名時啟用全數 Lv.4 監察")
    return embed


async def _fetch_all_user_holdings(acgn_user_id: str, max_pages: int = 4) -> set[str]:
    """分頁取得指定 ACGN 玩家目前仍持有的所有公司 ID（每頁最多 500 筆）。"""
    held_cids: set[str] = set()
    limit_pages = max(1, int(max_pages))
    for page in range(limit_pages):
        batch = await bot.api.get_account_own_stocks(
            acgn_user_id,
            offset=page * 500,
            limit=500,
            include_seal=False,
            use_cache=False,
        )
        if not batch:
            break
        added = 0
        for row in batch:
            if not isinstance(row, dict):
                continue
            cid = str(row.get("companyId") or "").strip()
            if not cid:
                continue
            raw_stocks = row.get("stocks")
            if raw_stocks is not None and int(raw_stocks or 0) <= 0:
                continue
            if cid not in held_cids:
                held_cids.add(cid)
                added += 1
        if len(batch) < 500 or added == 0:
            break
    return held_cids


async def _resolve_vip_player_names(
    uids: set[str],
    sem: asyncio.Semaphore,
    extra_known: dict[str, str] | None = None,
) -> dict[str, str]:
    """優先從本地名冊解析玩家名稱，缺漏者限流補查 HTTP 並回寫本地名冊。"""
    clean_uids = sorted(u for u in uids if u)
    if not clean_uids:
        return {}
    names: dict[str, str] = {}
    if extra_known:
        for uid, nm in extra_known.items():
            if uid and nm:
                names[uid] = nm
    saved = await bot._run_db(bot.store.get_saved_user_names, clean_uids)
    for uid, nm in saved.items():
        if nm:
            names[uid] = nm

    missing = [u for u in clean_uids if u not in names and not is_special_account_id(u)]
    if missing:
        async def _lookup(uid: str) -> tuple[str, str | None]:
            async with sem:
                try:
                    info = await asyncio.wait_for(bot.api.get_user_info_http(uid), timeout=2.0)
                    nm = str((info or {}).get("name") or "").strip()
                    return (uid, nm or None)
                except Exception:
                    return (uid, None)

        looked_up = await asyncio.gather(*(_lookup(uid) for uid in missing))
        for uid, nm in looked_up:
            if nm:
                names[uid] = nm
                try:
                    await bot._run_db(bot.store.upsert_user, user_id=uid, name=nm)
                except Exception:
                    pass

    return {uid: names.get(uid) or uid[:8] for uid in clean_uids}


def _get_catalog_company_entry(company_id: str) -> dict[str, Any] | None:
    """從記憶體公司選單快取尋找公司基本資訊（若存在）。"""
    try:
        catalog = bot.company_catalog
    except AttributeError:
        return None
    for item in catalog or []:
        if isinstance(item, dict) and str(item.get("_id") or "") == company_id:
            return item
    return None


def _get_realtime_company_doc(company_id: str) -> dict[str, Any] | None:
    """若常駐長連線已持有該公司快照，直接讀取以節省 DDP 呼叫。"""
    try:
        rt = bot.realtime
    except AttributeError:
        return None
    if rt is None:
        return None
    return rt.get_company_snapshot(company_id)


def _get_mem_blacklist_ids() -> set[int]:
    """安全讀取記憶體黑名單集合。"""
    try:
        return set(bot.blacklisted_user_ids)
    except AttributeError:
        return set()


def _make_short_digest(payload: str) -> str:
    """產生短雜湊指紋供 event_key 去重使用。"""
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


async def run_vip_watch_cycle() -> dict[str, int]:
    """
    執行單輪 VIP 監察輪詢：
    1. 全域去重所有訂閱者的 acgn_user_id 與目標 company_id，搭配 Semaphore 限流查詢 DDP。
    2. 首次快照靜默寫入基線（不補發歷史通知）。
    3. 任一玩家／公司 DDP 查詢失敗時 fail-safe 略過比對且絕不覆蓋舊快照。
    4. 通知個人實際升級與 Lv.5 降級（忽略一般降級）、公司 Lv.5 名單進出，
       以及僅在已綁定訂閱者位於該公司 Lv.5 第 7 名時才分頁抓取全數 Lv.4 並發送威脅提醒。
    """
    async with _get_vip_cycle_lock():
        stats: dict[str, int] = {
            "active_subs": 0,
            "users_polled": 0,
            "companies_polled": 0,
            "lv4_companies_polled": 0,
            "personal_alerts_sent": 0,
            "lv5_alerts_sent": 0,
            "rank7_alerts_sent": 0,
            "errors": 0,
        }

        poll_ctx = await bot._run_db(bot.store.get_vip_poll_context)
        all_subs = poll_ctx["subs"]
        bindings = poll_ctx["bindings"]
        all_bl = _get_mem_blacklist_ids() | set(poll_ctx["blacklisted_ids"])

        active_subs = [s for s in all_subs if s.user_id not in all_bl]
        stats["active_subs"] = len(active_subs)
        if not active_subs:
            _empty_confirm_streak.clear()
            await bot._run_db(bot.store.prune_inactive_vip_snapshots, set(), set())
            return stats

        cycle_ts = int(time.time())
        sem = asyncio.Semaphore(VIP_POLL_CONCURRENCY)

        # 收集全域去重的已綁定玩家與需要查詢持股清單的玩家
        bound_acgn_names: dict[str, str] = {}
        unique_bound_users: set[str] = set()
        holdings_needed_users: set[str] = set()
        sub_company_name_hints: dict[str, str] = {}

        for sub in active_subs:
            if sub.company_id and sub.company_name and sub.company_id not in sub_company_name_hints:
                sub_company_name_hints[sub.company_id] = sub.company_name
            bound = bindings.get(sub.user_id)
            if bound is not None and bound.acgn_user_id:
                aid = bound.acgn_user_id
                unique_bound_users.add(aid)
                if bound.acgn_user_name:
                    bound_acgn_names[aid] = bound.acgn_user_name
                if sub.scope == "all_holdings":
                    holdings_needed_users.add(aid)

        # 1) 限流抓取去重後的已綁定玩家 VIP 頭銜與（若有訂閱 all_holdings）持股清單
        user_new_vip_maps: dict[str, dict[str, tuple[int, float]]] = {}
        user_old_states: dict[str, tuple[bool, dict[str, tuple[int, float]]]] = {}
        user_held_cids: dict[str, set[str]] = {}
        user_vip_failed: set[str] = set()
        user_holdings_failed: set[str] = set()

        async def _poll_one_user(acgn_uid: str) -> None:
            need_holdings = acgn_uid in holdings_needed_users
            async with sem:
                try:
                    vip_rows = await bot.api.get_user_vip_titles(
                        acgn_uid,
                        max_pages=30,
                        use_cache=False,
                    )
                    lvl_map: dict[str, tuple[int, float]] = {}
                    for row in vip_rows or []:
                        if not isinstance(row, dict):
                            continue
                        cid = str(row.get("companyId") or "").strip()
                        if not cid:
                            continue
                        lvl = max(0, min(5, int(row.get("level") or 0)))
                        sc = round_vip_score(float(row.get("score") or 0.0))
                        prev = lvl_map.get(cid)
                        if prev is None or (lvl, sc) > prev:
                            lvl_map[cid] = (lvl, sc)
                    user_new_vip_maps[acgn_uid] = lvl_map
                except Exception as exc:
                    user_vip_failed.add(acgn_uid)
                    _empty_confirm_streak.pop(f"user_vip:{acgn_uid}", None)
                    stats["errors"] += 1
                    log.warning("VIP 輪詢查詢玩家 VIP 頭銜失敗（已 fail-safe 略過 %s）: %s", acgn_uid, exc)

                if need_holdings:
                    try:
                        user_held_cids[acgn_uid] = await _fetch_all_user_holdings(acgn_uid)
                    except Exception as exc:
                        user_holdings_failed.add(acgn_uid)
                        stats["errors"] += 1
                        log.warning("VIP 輪詢查詢玩家持股失敗（已 fail-safe 略過 %s）: %s", acgn_uid, exc)

        for k in [k for k in _empty_confirm_streak if k.startswith("user_vip:") and k[len("user_vip:"):] not in unique_bound_users]:
            _empty_confirm_streak.pop(k, None)
        await bot._run_db(bot.store.prune_inactive_vip_snapshots, unique_bound_users)

        if unique_bound_users:
            await asyncio.gather(*(_poll_one_user(aid) for aid in sorted(unique_bound_users)))
            stats["users_polled"] = len(unique_bound_users)

        for acgn_uid in sorted(user_new_vip_maps):
            user_old_states[acgn_uid] = await bot._run_db(bot.store.get_vip_user_snapshot, acgn_uid)

        # 2) 解析每位訂閱者的目標公司集合並全域去重（同頻道同公司合併，避免多 scope 重複通知）
        company_watchers: dict[str, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
        company_bound_watchers: dict[str, dict[str, set[tuple[int, int]]]] = defaultdict(
            lambda: defaultdict(set)
        )

        for sub in active_subs:
            bound = bindings.get(sub.user_id)
            acgn_uid = bound.acgn_user_id if (bound is not None and bound.acgn_user_id) else None
            target_cids: set[str] = set()

            if sub.scope == "company":
                if sub.company_id:
                    target_cids.add(sub.company_id)
            elif sub.scope == "all_vip":
                if acgn_uid and acgn_uid not in user_vip_failed:
                    new_map = user_new_vip_maps.get(acgn_uid, {})
                    _was_init, old_map = user_old_states.get(acgn_uid, (False, {}))
                    target_cids = {cid for cid, (lvl, _) in new_map.items() if lvl >= 1} | {
                        cid for cid, (lvl, _) in old_map.items() if lvl == 5
                    }
            elif sub.scope == "all_holdings":
                if acgn_uid and acgn_uid not in user_holdings_failed:
                    target_cids = set(user_held_cids.get(acgn_uid, set()))

            for cid in target_cids:
                company_watchers[cid][sub.channel_id].add(sub.user_id)
                if acgn_uid:
                    company_bound_watchers[cid][acgn_uid].add((sub.channel_id, sub.user_id))

        # 公司快照清理僅受「廣域訂閱查詢失敗」影響，不應被單一公司訂閱者或其他無關玩家失敗阻擋
        failed_broad_vip_users = {
            bound.acgn_user_id
            for sub in active_subs
            if sub.scope == "all_vip"
            and (bound := bindings.get(sub.user_id)) is not None
            and bound.acgn_user_id in user_vip_failed
        }
        failed_broad_holdings_users = holdings_needed_users & user_holdings_failed
        protected_company_ids = set(company_watchers.keys())
        for aid in sorted(failed_broad_vip_users):
            _, old_vip_map = await bot._run_db(bot.store.get_vip_user_snapshot, aid)
            protected_company_ids.update(old_vip_map.keys())
        has_unknown_holdings_user = False
        for aid in sorted(failed_broad_holdings_users):
            old_held_cids = await bot._run_db(bot.store.get_vip_user_holdings_snapshot, aid)
            if old_held_cids is None:
                has_unknown_holdings_user = True
                break
            protected_company_ids.update(old_held_cids)
        if not has_unknown_holdings_user:
            await bot._run_db(
                bot.store.prune_inactive_vip_snapshots,
                unique_bound_users,
                protected_company_ids,
            )

        # 3) 限流抓取去重後的目標公司 Lv.5 名單（僅在已綁定訂閱者位於第 7 名時才抓取全數 Lv.4）
        company_meta_cache: dict[str, dict[str, Any]] = {}
        company_lv5_cache: dict[str, list[dict[str, Any]]] = {}

        async def _poll_one_company(cid: str) -> None:
            async with sem:
                try:
                    lv5_raw = await bot.api.get_all_company_vips_by_level(
                        cid,
                        level=5,
                        max_pages=5,
                        use_cache=False,
                    )
                except Exception as exc:
                    _empty_confirm_streak.pop(f"company_lv5:{cid}", None)
                    stats["errors"] += 1
                    log.warning("VIP 輪詢查詢公司 Lv.5 失敗（已 fail-safe 略過且保留舊快照 %s）: %s", cid, exc)
                    return

                comp_doc = _get_realtime_company_doc(cid)
                if comp_doc is None:
                    try:
                        comp_doc = await bot.api.get_company_detail(cid, use_cache=True)
                    except Exception as exc:
                        log.debug("VIP 輪詢補查公司詳情失敗（使用本地快取降級 %s）: %s", cid, exc)
                        comp_doc = None

                if comp_doc and comp_doc.get("isSeal"):
                    return

                cat_entry = _get_catalog_company_entry(cid)
                cname = (
                    str((comp_doc or {}).get("companyName") or "").strip()
                    or str((cat_entry or {}).get("companyName") or "").strip()
                    or sub_company_name_hints.get(cid, "")
                    or cid
                )
                capital = int((comp_doc or {}).get("capital") or 0)
                thumb_url = (
                    str((comp_doc or {}).get("pictureSmall") or "").strip()
                    or str((cat_entry or {}).get("pictureSmall") or "").strip()
                    or None
                )
                company_meta_cache[cid] = {
                    "companyName": cname,
                    "capital": capital,
                    "thumbnailUrl": thumb_url,
                }

                new_lv5 = normalize_lv5_entries(lv5_raw)
                company_lv5_cache[cid] = new_lv5

                rank7_entry = new_lv5[VIP_LV5_MAX_SLOTS - 1] if len(new_lv5) >= VIP_LV5_MAX_SLOTS else None
                rank7_uid = str(rank7_entry["userId"]) if rank7_entry is not None else None
                rank7_targets = (
                    company_bound_watchers.get(cid, {}).get(rank7_uid, set())
                    if rank7_uid
                    else set()
                )

                new_lv4_scores: dict[str, float] | None = None
                lv4_failed = False
                if rank7_targets:
                    stats["lv4_companies_polled"] += 1
                    try:
                        lv4_raw = await bot.api.get_all_company_vips_by_level(
                            cid,
                            level=4,
                            max_pages=VIP_PAGINATION_MAX_PAGES,
                            use_cache=False,
                        )
                        new_lv4_scores = normalize_lv4_score_map(lv4_raw)
                    except Exception as exc:
                        lv4_failed = True
                        stats["errors"] += 1
                        log.warning(
                            "VIP 輪詢查詢公司全數 Lv.4 失敗（已 fail-safe 略過威脅比對並保留舊 Lv.4 快照 %s）: %s",
                            cid,
                            exc,
                        )

            # 釋放 DDP 限流信號量後，進行資料庫讀寫與 Discord 通知分派
            old_snap = await bot._run_db(bot.store.get_vip_company_snapshot, cid)
            if old_snap is None:
                _empty_confirm_streak.pop(f"company_lv5:{cid}", None)
                # 首次建立公司快照：靜默寫入基線（含第 7 名當下的 Lv.4 基線與持有人），不補發歷史通知
                lv4_to_store = new_lv4_scores if (rank7_targets and not lv4_failed) else None
                lv4_holder_to_store = rank7_uid if lv4_to_store is not None else None
                await bot._run_db(
                    bot.store.upsert_vip_company_snapshot,
                    cid,
                    new_lv5,
                    lv4_to_store,
                    lv4_rank7_uid=lv4_holder_to_store,
                )
                return

            # 空回應防呆：舊 Lv.5 名單非空而本輪回傳空清單時，須連續兩輪為空才採信，避免伺服器短暫異常造成全員掉出洪水
            comp_empty_key = f"company_lv5:{cid}"
            if old_snap.lv5_entries and not new_lv5:
                streak = _empty_confirm_streak.get(comp_empty_key, 0) + 1
                _empty_confirm_streak[comp_empty_key] = streak
                if streak < 2:
                    stats["errors"] += 1
                    log.warning(
                        "VIP 輪詢取得空 Lv.5 名單（舊快照非空），先保留舊快照待下輪二次確認 (%s)",
                        cid,
                    )
                    return
                _empty_confirm_streak.pop(comp_empty_key, None)
            else:
                _empty_confirm_streak.pop(comp_empty_key, None)

            # 3A) 整體 Lv.5 名單進出異動通知
            roster_diff = compute_lv5_roster_diff(old_snap.lv5_entries, new_lv5)
            if roster_diff is not None:
                diff_uids = {
                    str(e.get("userId") or "")
                    for e in (roster_diff["entered"][:10] + roster_diff["dropped"][:10])
                    if e.get("userId")
                }
                player_names = await _resolve_vip_player_names(diff_uids, sem, extra_known=bound_acgn_names)
                embed = build_lv5_roster_change_embed(
                    company_id=cid,
                    company_name=cname,
                    roster_diff=roster_diff,
                    player_names=player_names,
                    capital=capital,
                    thumbnail_url=thumb_url,
                )
                entered_ids = ",".join(str(e["userId"]) for e in roster_diff["entered"])
                dropped_ids = ",".join(str(e["userId"]) for e in roster_diff["dropped"])
                digest = _make_short_digest(f"in:{entered_ids}|out:{dropped_ids}")
                event_key = f"vip:lv5:{cid}:{digest}:{cycle_ts}"

                for ch_id, uid_set in sorted(company_watchers[cid].items()):
                    recip_ids = sorted(uid_set)
                    if not recip_ids:
                        continue
                    mentions = format_mentions(recip_ids)
                    _, send_status = await bot._deliver_to_channel(
                        event_key,
                        ch_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=build_allowed_mentions(recip_ids),
                        recipient_user_ids=recip_ids,
                    )
                    if send_status == "ok":
                        stats["lv5_alerts_sent"] += 1

            # 3B) 第 7 名專屬全數 Lv.4 威脅提醒（僅在舊基線屬於同一位第 7 名玩家時才比對；換人時靜默重建基線）
            if rank7_targets and not lv4_failed and rank7_entry is not None and rank7_uid and new_lv4_scores is not None:
                if old_snap.lv4_scores is not None and old_snap.lv4_rank7_uid == rank7_uid:
                    threats = compute_rank7_lv4_threats(
                        old_snap.lv4_scores,
                        new_lv4_scores,
                        float(rank7_entry["score"]),
                    )
                    if threats:
                        threat_uids = {str(t["userId"]) for t in threats[:10] if t.get("userId")} | {rank7_uid}
                        player_names = await _resolve_vip_player_names(
                            threat_uids,
                            sem,
                            extra_known=bound_acgn_names,
                        )
                        embed = build_rank7_lv4_threat_embed(
                            company_id=cid,
                            company_name=cname,
                            rank7_user_id=rank7_uid,
                            rank7_player_name=player_names.get(rank7_uid, rank7_uid[:8]),
                            rank7_score=float(rank7_entry["score"]),
                            threats=threats,
                            player_names=player_names,
                            thumbnail_url=thumb_url,
                        )
                        fp_raw = "|".join(
                            f"{t['userId']}:{t['new_score']}:{t['delta']}" for t in threats
                        )
                        digest = _make_short_digest(fp_raw)
                        event_key = f"vip:rank7:{cid}:{rank7_uid}:{digest}:{cycle_ts}"

                        by_channel: dict[int, list[int]] = defaultdict(list)
                        for ch_id, d_uid in sorted(rank7_targets):
                            if d_uid not in by_channel[ch_id]:
                                by_channel[ch_id].append(d_uid)
                        for ch_id, recip_ids in sorted(by_channel.items()):
                            mentions = format_mentions(recip_ids)
                            _, send_status = await bot._deliver_to_channel(
                                event_key,
                                ch_id,
                                content=_build_push_content(embed, mentions),
                                embed=embed,
                                allowed_mentions=build_allowed_mentions(recip_ids),
                                recipient_user_ids=recip_ids,
                            )
                            if send_status == "ok":
                                stats["rank7_alerts_sent"] += 1

            # 寫回更新後的公司快照（非第 7 名時清空 lv4_json 與持有人；第 7 名查詢失敗時僅保留同一持有人舊基線）
            if rank7_targets:
                if lv4_failed:
                    if old_snap.lv4_rank7_uid == rank7_uid:
                        lv4_to_store = old_snap.lv4_scores
                        lv4_holder_to_store = old_snap.lv4_rank7_uid
                    else:
                        lv4_to_store = None
                        lv4_holder_to_store = None
                else:
                    lv4_to_store = new_lv4_scores
                    lv4_holder_to_store = rank7_uid if new_lv4_scores is not None else None
            else:
                lv4_to_store = None
                lv4_holder_to_store = None
            await bot._run_db(
                bot.store.upsert_vip_company_snapshot,
                cid,
                new_lv5,
                lv4_to_store,
                lv4_rank7_uid=lv4_holder_to_store,
            )

        if company_watchers:
            target_company_list = sorted(company_watchers.keys())
            stats["companies_polled"] = len(target_company_list)
            await asyncio.gather(*(_poll_one_company(cid) for cid in target_company_list))

        # 4) 個人 VIP 實際升級與 Lv.5 降級通知，以及更新玩家快照
        for acgn_uid in sorted(user_new_vip_maps.keys()):
            new_map = user_new_vip_maps[acgn_uid]
            was_initialized, old_map = user_old_states.get(acgn_uid, (False, {}))

            if not was_initialized:
                _empty_confirm_streak.pop(f"user_vip:{acgn_uid}", None)
                # 首次建立玩家個人基線：靜默寫入，不補發歷史通知
                await bot._run_db(
                    bot.store.replace_vip_user_snapshot,
                    acgn_uid,
                    new_map,
                    holdings_cids=user_held_cids.get(acgn_uid),
                )
                continue

            # 空回應防呆：舊個人快照非空而本輪回傳空清單時，須連續兩輪為空才採信，避免短暫異常觸發大量假降級
            user_empty_key = f"user_vip:{acgn_uid}"
            if old_map and not new_map:
                streak = _empty_confirm_streak.get(user_empty_key, 0) + 1
                _empty_confirm_streak[user_empty_key] = streak
                if streak < 2:
                    stats["errors"] += 1
                    log.warning(
                        "VIP 輪詢取得空玩家 VIP 頭銜（舊快照非空），先保留舊快照待下輪二次確認 (%s)",
                        acgn_uid,
                    )
                    continue
                _empty_confirm_streak.pop(user_empty_key, None)
            else:
                _empty_confirm_streak.pop(user_empty_key, None)

            changes = compute_personal_vip_changes(old_map, new_map)
            player_name = bound_acgn_names.get(acgn_uid) or acgn_uid[:8]
            for change in changes:
                cid = str(change["company_id"])
                targets = company_bound_watchers.get(cid, {}).get(acgn_uid, set())
                if not targets:
                    continue

                meta = company_meta_cache.get(cid)
                if meta is None:
                    cat_entry = _get_catalog_company_entry(cid)
                    cname = (
                        str((cat_entry or {}).get("companyName") or "").strip()
                        or sub_company_name_hints.get(cid, "")
                        or cid
                    )
                    capital = 0
                    thumb_url = str((cat_entry or {}).get("pictureSmall") or "").strip() or None
                else:
                    cname = str(meta["companyName"])
                    capital = int(meta["capital"])
                    thumb_url = meta["thumbnailUrl"]

                embed = build_personal_vip_change_embed(
                    company_id=cid,
                    company_name=cname,
                    acgn_user_id=acgn_uid,
                    player_name=player_name,
                    change=change,
                    capital=capital,
                    lv5_entries=company_lv5_cache.get(cid),
                    thumbnail_url=thumb_url,
                )
                event_key = (
                    f"vip:level:{cid}:{acgn_uid}:{change['old_level']}:{change['new_level']}:{cycle_ts}"
                )

                by_channel: dict[int, list[int]] = defaultdict(list)
                for ch_id, d_uid in sorted(targets):
                    if d_uid not in by_channel[ch_id]:
                        by_channel[ch_id].append(d_uid)
                for ch_id, recip_ids in sorted(by_channel.items()):
                    mentions = format_mentions(recip_ids)
                    _, send_status = await bot._deliver_to_channel(
                        event_key,
                        ch_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=build_allowed_mentions(recip_ids),
                        recipient_user_ids=recip_ids,
                    )
                    if send_status == "ok":
                        stats["personal_alerts_sent"] += 1

            # 若該玩家有 all_holdings 訂閱且本輪持股查詢失敗：
            # 僅針對已由成功 scope（all_vip / company）監察過的公司推進快照，避免下輪重複通知，
            # 同時保留未覆蓋持股公司的舊基線，待下輪持股查詢恢復時再補報升級。
            if acgn_uid in holdings_needed_users and acgn_uid in user_holdings_failed:
                monitored_cids = {
                    cid
                    for cid, watchers in company_bound_watchers.items()
                    if acgn_uid in watchers
                }
                if not monitored_cids:
                    continue
                merged_map = dict(old_map)
                for cid in monitored_cids:
                    if cid in new_map:
                        merged_map[cid] = new_map[cid]
                    else:
                        merged_map.pop(cid, None)
                await bot._run_db(bot.store.replace_vip_user_snapshot, acgn_uid, merged_map)
                continue
            await bot._run_db(
                bot.store.replace_vip_user_snapshot,
                acgn_uid,
                new_map,
                holdings_cids=user_held_cids.get(acgn_uid),
            )

        return stats
