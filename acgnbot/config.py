from __future__ import annotations

import math
import os
from datetime import timedelta, timezone

def _env_int(
    name: str,
    default: int,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        val = default
    else:
        try:
            val = int(raw.strip())
        except ValueError:
            val = default
    if min_value is not None:
        val = max(min_value, val)
    if max_value is not None:
        val = min(max_value, val)
    return val


def _env_float(
    name: str,
    default: float,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        val = default
    else:
        try:
            val = float(raw.strip())
        except ValueError:
            val = default
        if not math.isfinite(val):
            val = default
    if min_value is not None:
        val = max(min_value, val)
    if max_value is not None:
        val = min(max_value, val)
    return val


SCHEDULE_CHECK_SECONDS = _env_int("SCHEDULE_CHECK_SECONDS", 30, min_value=15)
CATALOG_REFRESH_MINUTES = _env_int("CATALOG_REFRESH_MINUTES", 15, min_value=5)
RANK_SYNC_HOURS = _env_int("RANK_SYNC_HOURS", 6, min_value=1)
VIP_WATCH_MINUTES = _env_int("VIP_WATCH_MINUTES", 15, min_value=3)
DDP_DISCONNECT_GRACE_SEC = _env_int("DDP_DISCONNECT_GRACE_SEC", 30, min_value=0, max_value=300)
VIP_POLL_CONCURRENCY = _env_int("VIP_POLL_CONCURRENCY", 2, min_value=1)
VIP_LV5_MAX_SLOTS = 7
VIP_PAGINATION_MAX_PAGES = 50
MUSEUM_PREFETCH_ENABLED = os.getenv("MUSEUM_PREFETCH_ENABLED", "true").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
MUSEUM_PREFETCH_DELAY_SEC = _env_float("MUSEUM_PREFETCH_DELAY_SEC", 2.0, min_value=0.5, max_value=300.0)
MUSEUM_SITES_CHECK_HOURS = _env_int("MUSEUM_SITES_CHECK_HOURS", 6, min_value=1, max_value=72)
FOUNDATION_EXPIRE_SECONDS = 43200  # 官方 config.js foundExpireTime = 43,200,000 ms（12 小時）
FOUNDATION_NEED_USERS = _env_int("FOUNDATION_NEED_USERS", 5, min_value=1)  # 官方新創成立最低投資人數門檻
FOUNDATION_AUTO_FOLLOW_ORDER = ("price", "order", "trade", "vip")
FOUNDATION_AUTO_FOLLOW_LABEL = {
    "price": "📈 股價更新通知",
    "order": "📋 新買賣單追蹤（買/賣）",
    "trade": "🤝 即時成交追蹤（全部成交）",
    "vip": "👑 VIP 監察通知（單一公司）",
}
FOUNDATION_AUTO_FOLLOW_SHORT = {
    "price": "股價",
    "order": "買賣單",
    "trade": "成交",
    "vip": "VIP",
}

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

ORDER_WATCH_LABEL = {
    "both": "買單與賣單",
    "buy": "僅買單",
    "sell": "僅賣單",
}

VIP_ALERT_SCOPES = ("all_vip", "all_holdings", "company")
VIP_ALERT_SCOPE_LABEL = {
    "all_vip": "全部 VIP 公司",
    "all_holdings": "全部持股公司",
    "company": "指定單一公司",
}

CATCHUP_MAX_AGE_SEC = 6 * 3600
CATCHUP_MAX_ITEMS_PER_COMPANY = 8

DB_BACKUP_DIR = os.getenv("DB_BACKUP_DIR", "").strip()
DB_BACKUP_RETENTION_DAYS = _env_int("DB_BACKUP_RETENTION_DAYS", 7, min_value=1, max_value=90)
DB_BACKUP_INTERVAL_HOURS = _env_int("DB_BACKUP_INTERVAL_HOURS", 24, min_value=1, max_value=168)
DB_AUTO_RESTORE_ON_STARTUP = os.getenv("DB_AUTO_RESTORE_ON_STARTUP", "true").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
DB_REQUIRE_EXISTING_ON_STARTUP = os.getenv("DB_REQUIRE_EXISTING_ON_STARTUP", "false").strip().lower() in (
    "1",
    "true",
    "yes",
    "on",
)
GCS_BACKUP_BUCKET = os.getenv("GCS_BACKUP_BUCKET", "").strip().rstrip("/")
GCS_BACKUP_PRUNE_ENABLED = os.getenv("GCS_BACKUP_PRUNE_ENABLED", "true").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)

USER_SUB_QUOTA_PER_TYPE = _env_int("USER_SUB_QUOTA_PER_TYPE", 30, min_value=0, max_value=500)

SUB_QUOTA_TYPE_LABELS: dict[str, str] = {
    "scheduled": "定時推播訂閱",
    "price": "股價變動通知",
    "target": "指定價位通知",
    "order": "新掛單追蹤",
    "trade": "即時成交追蹤",
    "foundation": "新創計畫通知",
    "foundation_invest": "新創投資追蹤",
    "market_event": "系統市場事件通知",
    "vip": "VIP 監察通知",
}

# ── AI 博物館說書人（支援通用 OpenAI 相容端點與 Google Gemini API）─────────────
AI_PROVIDER = os.getenv("AI_PROVIDER", "").strip().lower()
AI_API_BASE_URL = os.getenv("AI_API_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
AI_API_KEY = os.getenv("AI_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini"
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
# Gemini 思考等級（Gemini 3.x 建議維持預設 temperature 1.0、3.5+/4 忽略自訂取樣參數，本 Bot 對 Gemini 3+/4 皆省略 temperature）
GEMINI_THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "").strip().upper()
# 0 = 依有效思考等級（含模型預設思考）自動決定（留空且無思考／預設 MINIMAL 512；明確設 MINIMAL 或 LOW/MEDIUM 1024；HIGH/XHIGH 2048）
AI_STORY_MAX_OUTPUT_TOKENS = _env_int("AI_STORY_MAX_OUTPUT_TOKENS", 0, min_value=0, max_value=8192)
AI_STORY_USER_COOLDOWN_SEC = _env_int("AI_STORY_USER_COOLDOWN_SEC", 30, min_value=5, max_value=3600)
AI_STORY_GLOBAL_RPM = _env_int("AI_STORY_GLOBAL_RPM", 8, min_value=1, max_value=60)
AI_STORY_DAILY_LIMIT = _env_int("AI_STORY_DAILY_LIMIT", 200, min_value=1, max_value=5000)
AI_STORY_TIMEOUT_SEC = _env_float("AI_STORY_TIMEOUT_SEC", 20.0, min_value=5.0, max_value=60.0)
AI_STORY_CACHE_TTL_SEC = _env_int("AI_STORY_CACHE_TTL_SEC", 3600, min_value=60, max_value=86400)
AI_STORY_MAX_CONCURRENT = _env_int("AI_STORY_MAX_CONCURRENT", 2, min_value=1, max_value=5)
# 預設僅限 Bot 擁有者使用 AI 說書人（避免公開 Bot 在未確認 Gemini API 18+/地區/商業條款前對外開放）
AI_STORY_OWNER_ONLY = os.getenv("AI_STORY_OWNER_ONLY", "true").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)
