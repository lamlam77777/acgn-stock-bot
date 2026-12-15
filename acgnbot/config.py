from __future__ import annotations

import os
from datetime import timedelta, timezone

SCHEDULE_CHECK_SECONDS = max(15, int(os.getenv("SCHEDULE_CHECK_SECONDS", "30")))
CATALOG_REFRESH_MINUTES = max(5, int(os.getenv("CATALOG_REFRESH_MINUTES", "15")))
RANK_SYNC_HOURS = max(1, int(os.getenv("RANK_SYNC_HOURS", "6")))
VIP_WATCH_MINUTES = max(3, int(os.getenv("VIP_WATCH_MINUTES", "15")))
try:
    DDP_DISCONNECT_GRACE_SEC = max(0, min(300, int(os.getenv("DDP_DISCONNECT_GRACE_SEC", "30"))))
except ValueError:
    DDP_DISCONNECT_GRACE_SEC = 30
VIP_POLL_CONCURRENCY = max(1, int(os.getenv("VIP_POLL_CONCURRENCY", "2")))
VIP_LV5_MAX_SLOTS = 7
VIP_PAGINATION_MAX_PAGES = 50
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
try:
    FOUNDATION_NEED_USERS = max(1, int(os.getenv("FOUNDATION_NEED_USERS", "5")))  # 官方新創成立最低投資人數門檻
except ValueError:
    FOUNDATION_NEED_USERS = 5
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
