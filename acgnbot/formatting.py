from __future__ import annotations

import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from urllib.parse import quote as url_quote

import discord

from acgnbot.config import SPECIAL_ACCOUNT_LABELS, TZ_HKT, USER_ROLE_BADGES
from acgnbot.logsetup import log
from ddp_client import extract_acgn_links, extract_acgn_user_id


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


def is_special_account_id(uid: str | None) -> bool:
    return bool(uid and str(uid).startswith("!"))


def format_user_display(
    uid: str | None,
    raw_name: str | None = None,
    roles: list[str] | None = None,
    fsc_member_ids: set[str] | None = None,
    user_roles_map: dict[str, list[str]] | None = None,
    custom_display_names: dict[str, str] | None = None,
    personal_aliases: dict[str, str] | None = None,
) -> str:
    """
    統一格式化帳號顯示名稱：
    - !system → ⚙️ [系統]
    - !FSC    → 🏛️ [金管會]
    - 若已綁定玩家自訂公開顯示名稱（custom_display_names），優先顯示該名稱
    - 若查詢者或單人訂閱通知具備個人名冊別稱（personal_aliases），前置顯示「別稱（原名）」
    - 金管會成員或系統權限組帳號會自動加上對應徽章標示
    """
    uid_str = str(uid or "").strip()
    if uid_str in SPECIAL_ACCOUNT_LABELS:
        return SPECIAL_ACCOUNT_LABELS[uid_str]
    if uid_str.startswith("!"):
        return f"⚙️ [系統:{uid_str[1:]}]"

    pub_custom = (
        str(custom_display_names.get(uid_str) or "").strip()
        if (custom_display_names and uid_str)
        else ""
    )
    base = pub_custom or (raw_name or "").strip() or (uid_str[:8] if uid_str else "未知")
    alias = (
        str(personal_aliases.get(uid_str) or "").strip()
        if (personal_aliases and uid_str)
        else ""
    )
    if alias and alias.lower() != base.lower():
        base = f"{alias}（{base}）"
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
        return f"{base} 〔{'・'.join(badges)}〕"
    return base


def escape_markdown_link_label(text: str) -> str:
    """跳脫 Markdown 連結標籤與尖括號自動連結字元，避免使用者顯示名稱注入外部或郵件／電話連結。"""
    return (
        str(text)
        .replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .replace("<", "\\<")
        .replace(">", "\\>")
    )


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


def chunk_mention_user_ids(
    user_ids: list[int],
    *,
    title: str = "",
    max_content_len: int = 2000,
    max_users_per_batch: int = 80,
) -> list[list[int]]:
    """將去重後的 Discord User IDs 依訊息字數上限與單則提及人數上限分批，避免 @提及 被截斷。"""
    unique_ids: list[int] = []
    seen: set[int] = set()
    for uid in user_ids:
        uid_int = int(uid or 0)
        if uid_int > 0 and uid_int not in seen:
            unique_ids.append(uid_int)
            seen.add(uid_int)
    if not unique_ids:
        return []

    title_str = str(title or "").strip()
    prefix_len = (len(title_str) + 1) if title_str else 0
    budget = max(32, int(max_content_len) - prefix_len)
    user_cap = max(1, int(max_users_per_batch))

    batches: list[list[int]] = []
    current: list[int] = []
    current_len = 0
    for uid_int in unique_ids:
        token_len = len(f"<@{uid_int}>")
        sep_len = 1 if current else 0
        if current and (len(current) >= user_cap or current_len + sep_len + token_len > budget):
            batches.append(current)
            current = [uid_int]
            current_len = token_len
        else:
            current.append(uid_int)
            current_len += sep_len + token_len
    if current:
        batches.append(current)
    return batches


def build_allowed_mentions(
    user_ids: list[int] | set[int] | tuple[int, ...] | None = None,
) -> discord.AllowedMentions:
    """建立僅允許白名單使用者的 AllowedMentions，防止未受信任名稱注入 @mention。"""
    allowed_users: list[discord.Object] = []
    seen: set[int] = set()
    for uid in user_ids or ():
        try:
            uid_int = int(uid)
        except (TypeError, ValueError):
            continue
        if uid_int > 0 and uid_int not in seen:
            seen.add(uid_int)
            allowed_users.append(discord.Object(id=uid_int))
    return discord.AllowedMentions(everyone=False, roles=False, users=allowed_users)


def _build_push_content(embed: discord.Embed, mentions: str | None) -> str | None:
    """組合推播訊息本文（摘要標題置前＋@mention），讓手機端彈出通知時直接辨識通知類型與對象。"""
    title = str(embed.title or "").strip()
    if title and mentions:
        text = f"{title} {mentions}"
    elif title:
        text = title
    else:
        text = mentions or ""
    if not text:
        return None
    if len(text) <= 2000:
        return text
    cut = text[:2000]
    if "<@" in cut:
        last_space = cut.rfind(" ")
        if last_space > 0 and "<@" in cut[last_space + 1 :]:
            cut = cut[:last_space]
    return cut.rstrip() or text[:2000]


def _format_safe_error(action: str, exc: Exception, context: str = "") -> str:
    """記錄完整例外堆疊並回傳不含內部細節的錯誤代碼訊息給使用者。"""
    err_id = f"ERR-{secrets.token_hex(3).upper()}"
    ctx = f", {context}" if context else ""
    log.exception("%s 失敗 (%s%s): %s", action, err_id, ctx, exc)
    return f"{action}失敗，請稍後再試（錯誤代碼：`{err_id}`）。"


def _fmt_interval_label(minutes: int) -> str:
    mins = max(1, int(minutes))
    if mins % 60 == 0:
        return f"{mins // 60} 小時"
    if mins > 60:
        h, m = divmod(mins, 60)
        return f"{h} 小時 {m} 分"
    return f"{mins} 分鐘"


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


def build_bot_help_embed(bot_user: discord.ClientUser | None = None) -> discord.Embed:
    """建立 @Bot 提及（未附 ACGN／博物館連結）時回覆的精簡使用說明 Embed。"""
    bot_name = bot_user.display_name if bot_user else "ACGN Bot"
    embed = discord.Embed(
        title=f"📘 {bot_name} 使用說明",
        description=(
            "提供 **ACGN 股票交易市場**（`acgn-stock.com`）與**歷史博物館**（`museum.acgn-stock.com`）"
            "的即時行情、原生圖表、VIP 規劃、連結預覽與即時推播。\n"
            "輸入 `/help` 開啟互動式分類指南，或直接輸入 `/` 瀏覽完整指令自動補全。"
        ),
        color=discord.Color.blurple(),
    )
    embed.add_field(
        name="📊 市場、圖表與帳號查詢（伺服器／個人安裝皆可用）",
        value=(
            "• `/stock` `/chart`：公司五頁儀表板、股權集中度／買賣盤深度／VIP 競爭線與 K 線圖\n"
            "• `/bind` `/unbind` `/me` `/set_display_name`：綁定帳號、個人資產持股與自訂公開顯示名稱\n"
            "• `/dividends` `/vip_plan`：本季分紅估算、VIP 保級／逐階試算與消費額度分佈\n"
            "• `/player` `/foundations` `/market_events` `/user_add` `/user_remove`：玩家名冊、新創與市場事件"
        ),
        inline=False,
    )
    embed.add_field(
        name="🏛️ 商業季報與歷史博物館（支援跨賽季模糊搜尋）",
        value=(
            "• `/season_report`：最新商業季報五大排行榜與 Top 10 長條圖\n"
            "• `/museum_top3`：各歷史賽季五榜前三名多卡片\n"
            "• `/museum_stock` `/museum_player`：跨賽季模糊搜尋歷史公司、玩家與詳情\n"
            "• `/museum_history` `/museum_career` `/museum_gacha`：角色歷屆身價編年史、玩家生涯戰績牆與傳奇角色盲盒"
        ),
        inline=False,
    )
    embed.add_field(
        name="🔗 連結預覽與右鍵選單",
        value=(
            "• **連結預覽**：直接 `@Bot + 網址` 或對訊息右鍵「**解析 ACGN 連結**」（支援主站與博物館）\n"
            "• **訊息右鍵**：「**查看此訊息股價圖表**」、「**快速訂閱此訊息標的**」\n"
            "• **成員右鍵**：「**查詢 ACGN 玩家檔案**」、「**管理此成員本頻道訂閱**」"
        ),
        inline=False,
    )
    embed.add_field(
        name="🔔 頻道即時推播與跨頻道訂閱管理",
        value=(
            "• `/sub_price` `/sub_target` `/sub_orders` `/sub_trades` `/sub_vip` `/sub_schedule`\n"
            "• `/sub_foundation_invest` `/sub_foundation` `/sub_market_events`\n"
            "• `/subscriptions`（含私密跨頻道總覽與批次退訂）／`/unsubscribe`"
        ),
        inline=False,
    )
    embed.set_footer(text="輸入 /help 開啟互動分類指南｜@Bot 內含 ACGN／博物館網址將自動展開預覽")
    return embed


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


def _parse_discord_user_id(raw: str | None) -> int | None:
    """解析純數字 Discord User ID 或 <@123456789> 提及字串。"""
    if not raw:
        return None
    m = re.fullmatch(r"(?:<@!?)?(\d{15,22})>?", raw.strip())
    return int(m.group(1)) if m else None


def _parse_yes_no_flag(raw: str | None, default: bool = True) -> bool:
    val = (raw or "").strip().lower()
    if not val:
        return default
    if val in ("n", "no", "false", "0", "否", "不", "不要", "保留"):
        return False
    if val in ("y", "yes", "true", "1", "是", "要", "清除"):
        return True
    return default
