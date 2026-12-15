"""
SQLite 持久化儲存模組（SubscriptionStore）。

管理以下資料表、換賽季自動清理邏輯與 `/db_optimize` 壓縮維運：
- 推播與追蹤訂閱：scheduled_subs（定時推播）、price_alerts（股價變動）、target_price_alerts（指定價位）、
                  order_alerts（新掛單）、trade_alerts（即時成交）、foundation_alerts（新創計畫）、
                  foundation_invest_alerts（新創投資即時追蹤與上市自動轉追蹤）、
                  market_event_alerts（系統市場事件，跨賽季保留，含提早預警分鐘數 lead_minutes）、
                  vip_alerts（VIP 升級／Lv.5 名單異動／第 7 名專屬 Lv.4 威脅監察）
- VIP 監察快照  ：vip_user_monitors（玩家基線就緒紀錄）、vip_user_snapshots（個人 VIP 等級與分數快照）、
                  vip_company_snapshots（公司 Lv.5 名單與第 7 名專屬全數 Lv.4 分數快照）
- 使用者與名冊  ：user_bindings（Discord ↔ ACGN 帳號綁定）、saved_users（全域公開玩家名冊與身分徽章快取）、user_roster_prefs（每位 Discord 使用者獨立玩家釘選與別稱）
- 系統運作狀態  ：bot_meta（賽季 ID 與起訖時間、待結算新創排程、排程週期設定、公司選單與博物館快取）、
                  company_daily_prices（本機每日股價 OHLC 快照，供 30 天／全賽季圖表補齊官方 7 天清除前之紀錄）、
                  blacklisted_users（Bot 全域黑名單，跨伺服器封鎖）
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class ScheduledSub:
    channel_id: int
    user_id: int
    company_id: str
    company_name: str
    interval_minutes: int
    last_sent_ts: float


@dataclass
class PriceAlertSub:
    channel_id: int
    user_id: int
    company_id: str
    company_name: str
    last_price: int | None
    list_price: int | None


@dataclass
class TargetPriceAlert:
    id: int
    channel_id: int
    user_id: int
    company_id: str
    company_name: str
    price_field: str   # 'lastPrice' | 'listPrice'
    direction: str     # 'above' (>=) | 'below' (<=)
    target_price: int
    one_shot: bool
    triggered: bool


@dataclass
class OrderAlertSub:
    channel_id: int
    user_id: int
    company_id: str
    company_name: str
    watch_type: str          # 'both' | 'buy' | 'sell'
    seen_order_ids: list[str]


@dataclass
class FoundationAlertSub:
    channel_id: int
    user_id: int
    seen_foundation_ids: list[str]


FOUNDATION_AUTO_FOLLOW_VALID = ("price", "order", "trade", "vip")


def normalize_foundation_auto_follow_types(types: Iterable[str] | None) -> tuple[str, ...]:
    """正規化新創上市自動轉追蹤類型清單（過濾無效值並維持固定順序）。"""
    raw = {str(t).strip().lower() for t in (types or []) if str(t).strip()}
    return tuple(ft for ft in FOUNDATION_AUTO_FOLLOW_VALID if ft in raw)


@dataclass
class FoundationInvestAlertSub:
    channel_id: int
    user_id: int
    foundation_id: str
    company_name: str
    auto_follow_types: tuple[str, ...]
    created_at: float


@dataclass
class TradeAlertSub:
    channel_id: int
    user_id: int
    company_id: str
    company_name: str
    min_total: int


@dataclass
class MarketEventAlertSub:
    channel_id: int
    user_id: int
    event_type: str       # 'price_update' | 'high_release' | 'low_release'
    notify_mode: str      # 'both' | 'triggered' | 'window_start'
    lead_minutes: int = 0 # 進入區間前提前提醒分鐘數（0 = 準時進入區間時提醒）


@dataclass
class VipAlertSub:
    channel_id: int
    user_id: int
    scope: str            # 'all_vip' | 'all_holdings' | 'company'
    company_id: str
    company_name: str
    created_at: float


@dataclass
class VipCompanySnapshot:
    company_id: str
    lv5_entries: list[dict[str, Any]]
    lv4_scores: dict[str, float] | None
    updated_at: float
    lv4_rank7_uid: str | None = None


@dataclass
class SavedUser:
    user_id: str
    name: str
    alias: str
    pinned: bool
    rank_pos: int | None
    rank_wealth: int
    roles: list[str]
    updated_at: float


@dataclass
class BoundAccount:
    discord_user_id: int
    acgn_user_id: str
    acgn_user_name: str
    updated_at: float


@dataclass
class BlacklistedUser:
    user_id: int
    reason: str
    added_by: int
    created_at: float


class SubscriptionStore:
    def __init__(self, db_path: str | Path = "acgn_bot.db") -> None:
        self.db_path = str(db_path)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """開啟 SQLite 連線、保留自動 commit/rollback 交易語意，並於離開時一律關閉連線。"""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _table_columns(self, conn: sqlite3.Connection, table: str) -> set[str]:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}

    def _init_db(self) -> None:
        with self._connect() as conn:
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scheduled_subs (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    company_id TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    interval_minutes INTEGER NOT NULL,
                    last_sent_ts REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (channel_id, user_id, company_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS price_alerts (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    company_id TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    last_price INTEGER,
                    list_price INTEGER,
                    PRIMARY KEY (channel_id, user_id, company_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS target_price_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    company_id TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    price_field TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    target_price INTEGER NOT NULL,
                    one_shot INTEGER NOT NULL DEFAULT 1,
                    triggered INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS saved_users (
                    user_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    rank_pos INTEGER,
                    rank_wealth INTEGER NOT NULL DEFAULT 0,
                    roles TEXT NOT NULL DEFAULT '[]',
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_bindings (
                    discord_user_id INTEGER PRIMARY KEY,
                    acgn_user_id TEXT NOT NULL,
                    acgn_user_name TEXT NOT NULL,
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS order_alerts (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    company_id TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    watch_type TEXT NOT NULL DEFAULT 'both',
                    seen_order_ids TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (channel_id, user_id, company_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS foundation_alerts (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    seen_foundation_ids TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (channel_id, user_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS foundation_invest_alerts (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    foundation_id TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    auto_follow_types TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (channel_id, user_id, foundation_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trade_alerts (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    company_id TEXT NOT NULL,
                    company_name TEXT NOT NULL,
                    min_total INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (channel_id, user_id, company_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS market_event_alerts (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL DEFAULT 0,
                    event_type TEXT NOT NULL,
                    notify_mode TEXT NOT NULL DEFAULT 'both',
                    lead_minutes INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (channel_id, user_id, event_type)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS blacklisted_users (
                    user_id INTEGER PRIMARY KEY,
                    reason TEXT NOT NULL DEFAULT '',
                    added_by INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_roster_prefs (
                    discord_user_id INTEGER NOT NULL,
                    user_id TEXT NOT NULL,
                    alias TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (discord_user_id, user_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS notification_deliveries (
                    event_key TEXT NOT NULL,
                    channel_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'delivered',
                    updated_at REAL NOT NULL DEFAULT 0,
                    payload_json TEXT NOT NULL DEFAULT '',
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    next_retry_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (event_key, channel_id)
                )
                """
            )
            deliv_cols = self._table_columns(conn, "notification_deliveries")
            if "payload_json" not in deliv_cols:
                conn.execute("ALTER TABLE notification_deliveries ADD COLUMN payload_json TEXT NOT NULL DEFAULT ''")
            if "retry_count" not in deliv_cols:
                conn.execute("ALTER TABLE notification_deliveries ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
            if "next_retry_at" not in deliv_cols:
                conn.execute("ALTER TABLE notification_deliveries ADD COLUMN next_retry_at REAL NOT NULL DEFAULT 0")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS order_source_links (
                    event_key TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    order_type TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    unit_price TEXT NOT NULL,
                    amount INTEGER NOT NULL DEFAULT 0,
                    remain INTEGER NOT NULL DEFAULT 0,
                    created_ms INTEGER NOT NULL DEFAULT 0,
                    matched_event_key TEXT,
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vip_alerts (
                    channel_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    scope TEXT NOT NULL,
                    company_id TEXT NOT NULL DEFAULT '',
                    company_name TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (channel_id, user_id, scope, company_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vip_user_monitors (
                    acgn_user_id TEXT PRIMARY KEY,
                    initialized_at REAL NOT NULL DEFAULT 0,
                    holdings_json TEXT,
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vip_user_snapshots (
                    acgn_user_id TEXT NOT NULL,
                    company_id TEXT NOT NULL,
                    vip_level INTEGER NOT NULL DEFAULT 0,
                    score REAL NOT NULL DEFAULT 0,
                    updated_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (acgn_user_id, company_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vip_company_snapshots (
                    company_id TEXT PRIMARY KEY,
                    lv5_json TEXT NOT NULL DEFAULT '[]',
                    lv4_json TEXT,
                    lv4_rank7_uid TEXT,
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS company_daily_prices (
                    company_id TEXT NOT NULL,
                    day_ms INTEGER NOT NULL,
                    open_price REAL NOT NULL,
                    high_price REAL NOT NULL,
                    low_price REAL NOT NULL,
                    close_price REAL NOT NULL,
                    last_ts_ms INTEGER NOT NULL,
                    observed_ts_ms INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'snapshot',
                    PRIMARY KEY (company_id, day_ms)
                )
                """
            )

            if "holdings_json" not in self._table_columns(conn, "vip_user_monitors"):
                conn.execute(
                    "ALTER TABLE vip_user_monitors ADD COLUMN holdings_json TEXT"
                )

            if "lv4_rank7_uid" not in self._table_columns(conn, "vip_company_snapshots"):
                conn.execute(
                    "ALTER TABLE vip_company_snapshots ADD COLUMN lv4_rank7_uid TEXT"
                )

            if "source" not in self._table_columns(conn, "company_daily_prices"):
                conn.execute(
                    "ALTER TABLE company_daily_prices ADD COLUMN source TEXT NOT NULL DEFAULT 'snapshot'"
                )

            if "observed_ts_ms" not in self._table_columns(conn, "company_daily_prices"):
                conn.execute(
                    "ALTER TABLE company_daily_prices ADD COLUMN observed_ts_ms INTEGER NOT NULL DEFAULT 0"
                )
                conn.execute(
                    "UPDATE company_daily_prices SET observed_ts_ms = last_ts_ms WHERE observed_ts_ms = 0"
                )

            if "lead_minutes" not in self._table_columns(conn, "market_event_alerts"):
                conn.execute(
                    "ALTER TABLE market_event_alerts ADD COLUMN lead_minutes INTEGER NOT NULL DEFAULT 0"
                )

            # 向下相容舊版資料庫自動遷移
            if "user_id" not in self._table_columns(conn, "scheduled_subs"):
                conn.execute(
                    """
                    CREATE TABLE scheduled_subs_new (
                        channel_id INTEGER NOT NULL,
                        user_id INTEGER NOT NULL DEFAULT 0,
                        company_id TEXT NOT NULL,
                        company_name TEXT NOT NULL,
                        interval_minutes INTEGER NOT NULL,
                        last_sent_ts REAL NOT NULL DEFAULT 0,
                        PRIMARY KEY (channel_id, user_id, company_id)
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO scheduled_subs_new (channel_id, user_id, company_id, company_name, interval_minutes, last_sent_ts)
                    SELECT channel_id, 0, company_id, company_name, interval_minutes, last_sent_ts
                    FROM scheduled_subs
                    """
                )
                conn.execute("DROP TABLE scheduled_subs")
                conn.execute("ALTER TABLE scheduled_subs_new RENAME TO scheduled_subs")

            if "user_id" not in self._table_columns(conn, "price_alerts"):
                conn.execute(
                    """
                    CREATE TABLE price_alerts_new (
                        channel_id INTEGER NOT NULL,
                        user_id INTEGER NOT NULL DEFAULT 0,
                        company_id TEXT NOT NULL,
                        company_name TEXT NOT NULL,
                        last_price INTEGER,
                        list_price INTEGER,
                        PRIMARY KEY (channel_id, user_id, company_id)
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO price_alerts_new (channel_id, user_id, company_id, company_name, last_price, list_price)
                    SELECT channel_id, 0, company_id, company_name, last_price, list_price
                    FROM price_alerts
                    """
                )
                conn.execute("DROP TABLE price_alerts")
                conn.execute("ALTER TABLE price_alerts_new RENAME TO price_alerts")

            if "user_id" not in self._table_columns(conn, "target_price_alerts"):
                conn.execute(
                    "ALTER TABLE target_price_alerts ADD COLUMN user_id INTEGER NOT NULL DEFAULT 0"
                )

            saved_cols = self._table_columns(conn, "saved_users")
            if "rank_pos" not in saved_cols:
                conn.execute("ALTER TABLE saved_users ADD COLUMN rank_pos INTEGER")
            if "rank_wealth" not in saved_cols:
                conn.execute("ALTER TABLE saved_users ADD COLUMN rank_wealth INTEGER NOT NULL DEFAULT 0")
            if "roles" not in saved_cols:
                conn.execute("ALTER TABLE saved_users ADD COLUMN roles TEXT NOT NULL DEFAULT '[]'")
            if "alias" in saved_cols or "pinned" in saved_cols:
                conn.execute(
                    """
                    CREATE TABLE saved_users_new (
                        user_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        rank_pos INTEGER,
                        rank_wealth INTEGER NOT NULL DEFAULT 0,
                        roles TEXT NOT NULL DEFAULT '[]',
                        updated_at REAL NOT NULL DEFAULT 0
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO saved_users_new (user_id, name, rank_pos, rank_wealth, roles, updated_at)
                    SELECT user_id, name, rank_pos, rank_wealth, roles, updated_at
                    FROM saved_users
                    """
                )
                conn.execute("DROP TABLE saved_users")
                conn.execute("ALTER TABLE saved_users_new RENAME TO saved_users")

            # 確保 user_bindings.acgn_user_id 無重複紀錄後再升級為 UNIQUE INDEX
            conn.execute(
                """
                DELETE FROM user_bindings
                WHERE rowid NOT IN (
                    SELECT rowid FROM (
                        SELECT rowid,
                               ROW_NUMBER() OVER (
                                   PARTITION BY acgn_user_id
                                   ORDER BY updated_at DESC, rowid DESC
                               ) AS rn
                        FROM user_bindings
                    )
                    WHERE rn = 1
                )
                """
            )
            idx_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_user_bindings_acgn_user_id'"
            ).fetchone()
            if idx_row and idx_row["sql"] and "UNIQUE" not in str(idx_row["sql"]).upper():
                conn.execute("DROP INDEX idx_user_bindings_acgn_user_id")

            self._ensure_indexes(conn)

    # ---------- 系統狀態與賽季自動清理 ----------
    def get_meta(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM bot_meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bot_meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value)),
            )

    _META_PENDING_NEW_ROUND_UNSUB = "pending_new_round_unsub_notice"

    def cleanup_for_new_round(
        self,
        old_round_id: str = "",
        new_round_id: str = "",
        period_txt: str = "",
    ) -> dict[str, Any]:
        """
        新賽季自動清理：
        - 刪除前於同一交易內彙整各頻道受影響的非黑名單使用者與各類型清除筆數（affected_channels），
          若提供 new_round_id 則於同一交易將待發通知快照寫入 bot_meta（outbox），確保崩潰或中途例外後仍可補發
        - 清空 scheduled_subs、price_alerts、target_price_alerts、order_alerts、trade_alerts、
          vip_alerts、foundation_invest_alerts 與舊賽季快照／送達紀錄
        - 保留 user_bindings（帳號綁定）與 foundation_alerts／market_event_alerts
        - 保留 saved_users 中已被任何使用者於 user_roster_prefs 釘選／設定別稱，或已綁定帳號的紀錄，
          僅清除其過期排行榜名次/財富，其餘一般名冊紀錄全數刪除。
        """
        cleared_tables = (
            ("scheduled", "scheduled_subs"),
            ("price", "price_alerts"),
            ("target", "target_price_alerts"),
            ("order", "order_alerts"),
            ("trade", "trade_alerts"),
            ("vip", "vip_alerts"),
            ("foundation_invest", "foundation_invest_alerts"),
        )
        affected_channels: dict[int, dict[int, dict[str, int]]] = {}
        new_rid = str(new_round_id or "").strip()
        old_rid = str(old_round_id or "").strip()
        p_txt = str(period_txt or "").strip() or "已開始"
        with self._connect() as conn:
            for kind, table_name in cleared_tables:
                rows = conn.execute(
                    f"""
                    SELECT channel_id, user_id, COUNT(*) AS c
                    FROM {table_name}
                    WHERE user_id NOT IN (SELECT user_id FROM blacklisted_users)
                    GROUP BY channel_id, user_id
                    """
                ).fetchall()
                for r in rows:
                    ch_id = int(r["channel_id"] or 0)
                    uid = int(r["user_id"] or 0)
                    cnt = int(r["c"] or 0)
                    if ch_id <= 0 or uid < 0 or cnt <= 0:
                        continue
                    ch_map = affected_channels.setdefault(ch_id, {})
                    u_map = ch_map.setdefault(uid, {})
                    u_map[kind] = u_map.get(kind, 0) + cnt

            del_sched = conn.execute("DELETE FROM scheduled_subs").rowcount
            del_price = conn.execute("DELETE FROM price_alerts").rowcount
            del_target = conn.execute("DELETE FROM target_price_alerts").rowcount
            del_orders = conn.execute("DELETE FROM order_alerts").rowcount
            del_trades = conn.execute("DELETE FROM trade_alerts").rowcount
            del_vip = conn.execute("DELETE FROM vip_alerts").rowcount
            del_found_invest = conn.execute("DELETE FROM foundation_invest_alerts").rowcount
            conn.execute("DELETE FROM vip_user_monitors")
            conn.execute("DELETE FROM vip_user_snapshots")
            conn.execute("DELETE FROM vip_company_snapshots")
            del_users = conn.execute(
                """
                DELETE FROM saved_users
                WHERE user_id NOT IN (SELECT acgn_user_id FROM user_bindings)
                  AND user_id NOT IN (
                      SELECT user_id FROM user_roster_prefs
                      WHERE pinned = 1 OR TRIM(COALESCE(alias, '')) != ''
                  )
                """
            ).rowcount
            conn.execute("UPDATE saved_users SET rank_pos = NULL, rank_wealth = 0")
            conn.execute("UPDATE foundation_alerts SET seen_foundation_ids = '[]'")
            conn.execute("DELETE FROM notification_deliveries WHERE event_key NOT LIKE 'new_round_unsub:%'")
            conn.execute("DELETE FROM order_source_links")
            del_daily_prices = conn.execute("DELETE FROM company_daily_prices").rowcount

            if new_rid:
                outbox_channels: dict[str, dict[str, Any]] = {}
                for ch_id, users_map in sorted(affected_channels.items()):
                    user_ids = sorted(int(uid) for uid in users_map.keys() if int(uid) > 0)
                    counts: dict[str, int] = {}
                    for u_counts in users_map.values():
                        for kind, cnt in u_counts.items():
                            c_int = int(cnt or 0)
                            if c_int > 0:
                                counts[kind] = counts.get(kind, 0) + c_int
                    if not user_ids and not counts:
                        continue
                    outbox_channels[str(int(ch_id))] = {
                        "user_ids": user_ids,
                        "counts": counts,
                    }

                if outbox_channels:
                    prev_row = conn.execute(
                        "SELECT value FROM bot_meta WHERE key = ?",
                        (self._META_PENDING_NEW_ROUND_UNSUB,),
                    ).fetchone()
                    outbox_map = self._parse_pending_new_round_unsub_map(
                        str(prev_row["value"]) if (prev_row and prev_row["value"]) else None
                    )
                    outbox_map[new_rid] = {
                        "old_round_id": old_rid,
                        "new_round_id": new_rid,
                        "period_txt": p_txt,
                        "created_at": time.time(),
                        "channels": outbox_channels,
                    }
                    conn.execute(
                        """
                        INSERT INTO bot_meta (key, value)
                        VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value
                        """,
                        (
                            self._META_PENDING_NEW_ROUND_UNSUB,
                            json.dumps(outbox_map, ensure_ascii=False, separators=(",", ":")),
                        ),
                    )

            kept_bindings = conn.execute("SELECT COUNT(*) AS c FROM user_bindings").fetchone()["c"]
            kept_users = conn.execute("SELECT COUNT(*) AS c FROM saved_users").fetchone()["c"]

        return {
            "deleted_scheduled": del_sched,
            "deleted_price_alerts": del_price,
            "deleted_target_alerts": del_target,
            "deleted_order_alerts": del_orders,
            "deleted_trade_alerts": del_trades,
            "deleted_vip_alerts": del_vip,
            "deleted_foundation_invest_alerts": del_found_invest,
            "deleted_users": del_users,
            "deleted_daily_prices": del_daily_prices,
            "kept_bindings": int(kept_bindings),
            "kept_users": int(kept_users),
            "affected_channels": affected_channels,
        }

    @staticmethod
    def _parse_pending_new_round_unsub_map(raw: str | None) -> dict[str, dict[str, Any]]:
        """解析多賽季換季通知 outbox 佇列（相容舊版單賽季 JSON 格式）。"""
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except Exception:
            return {}
        if not isinstance(parsed, dict):
            return {}
        # 相容舊版單一事件格式：{"new_round_id": ..., "channels": {...}}
        if "new_round_id" in parsed and isinstance(parsed.get("channels"), dict):
            rid = str(parsed.get("new_round_id") or "").strip()
            channels = parsed.get("channels")
            if rid and channels:
                return {rid: parsed}
            return {}
        result: dict[str, dict[str, Any]] = {}
        for k, entry in parsed.items():
            if not isinstance(entry, dict):
                continue
            rid = str(entry.get("new_round_id") or k or "").strip()
            channels = entry.get("channels")
            if rid and isinstance(channels, dict) and channels:
                result[rid] = entry
        return result

    def list_pending_new_round_unsub_notices(self) -> list[dict[str, Any]]:
        """依建立時間排序讀取所有尚未送畢的換季訂閱解除通知 outbox 快照。"""
        outbox_map = self._parse_pending_new_round_unsub_map(
            self.get_meta(self._META_PENDING_NEW_ROUND_UNSUB)
        )
        entries = list(outbox_map.values())
        entries.sort(
            key=lambda item: (
                float(item.get("created_at") or 0.0),
                str(item.get("new_round_id") or ""),
            )
        )
        return entries

    def get_pending_new_round_unsub_notice(self) -> dict[str, Any] | None:
        """讀取最早一筆尚未送畢的換季訂閱解除通知 outbox 快照。"""
        entries = self.list_pending_new_round_unsub_notices()
        return entries[0] if entries else None

    def mark_new_round_unsub_channel_handled(self, new_round_id: str, channel_id: int) -> bool:
        """於單一頻道完成送達或轉入 pending 佇列後，自對應賽季的 outbox 移除該頻道；所有賽季皆完成時清除 key。"""
        target_rid = str(new_round_id or "").strip()
        ch_key = str(int(channel_id))
        if not target_rid:
            return False
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM bot_meta WHERE key = ?",
                (self._META_PENDING_NEW_ROUND_UNSUB,),
            ).fetchone()
            if not row or not row["value"]:
                return False
            outbox_map = self._parse_pending_new_round_unsub_map(str(row["value"]))
            entry = outbox_map.get(target_rid)
            if not isinstance(entry, dict):
                return False
            channels = entry.get("channels")
            if not isinstance(channels, dict) or ch_key not in channels:
                return False
            channels.pop(ch_key, None)
            if not channels:
                outbox_map.pop(target_rid, None)
            if not outbox_map:
                conn.execute(
                    "DELETE FROM bot_meta WHERE key = ?",
                    (self._META_PENDING_NEW_ROUND_UNSUB,),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value)
                    VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (
                        self._META_PENDING_NEW_ROUND_UNSUB,
                        json.dumps(outbox_map, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
        return True

    # ---------- 本機每日股價歷史（供 30 天／全賽季圖表補齊） ----------
    _TW_OFFSET_MS = 8 * 3600 * 1000
    _DAY_MS = 86_400_000

    @classmethod
    def _tw_day_start_ms(cls, ts_ms: int) -> int:
        """將 epoch 毫秒時間戳對齊至台北時間（UTC+8）當日 00:00:00 的 epoch 毫秒。"""
        return ((int(ts_ms) + cls._TW_OFFSET_MS) // cls._DAY_MS) * cls._DAY_MS - cls._TW_OFFSET_MS

    def record_company_prices_batch(
        self,
        items: list[tuple[str, float]],
        *,
        ts_ms: int | None = None,
    ) -> int:
        """批次寫入或更新當日（UTC+8）公司股價 OHLC；同日價格未變動時零寫入。"""
        now_ms = int(ts_ms) if ts_ms is not None else int(time.time() * 1000)
        day_ms = self._tw_day_start_ms(now_ms)
        rows: list[tuple[str, int, float, float, float, float, int, int]] = []
        for raw_cid, raw_price in items or []:
            cid = str(raw_cid or "").strip()
            if not cid:
                continue
            try:
                price = float(raw_price)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            rows.append((cid, day_ms, price, price, price, price, now_ms, now_ms))
        if not rows:
            return 0
        with self._connect() as conn:
            cur = conn.executemany(
                """
                INSERT INTO company_daily_prices
                    (company_id, day_ms, open_price, high_price, low_price, close_price, last_ts_ms, observed_ts_ms, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'snapshot')
                ON CONFLICT(company_id, day_ms) DO UPDATE SET
                    high_price = MAX(company_daily_prices.high_price, excluded.high_price),
                    low_price = MIN(company_daily_prices.low_price, excluded.low_price),
                    close_price = CASE
                        WHEN excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms THEN excluded.close_price
                        ELSE company_daily_prices.close_price
                    END,
                    last_ts_ms = MAX(company_daily_prices.last_ts_ms, excluded.last_ts_ms),
                    observed_ts_ms = MAX(company_daily_prices.observed_ts_ms, excluded.observed_ts_ms),
                    source = CASE
                        WHEN company_daily_prices.source IN ('official', 'mixed') THEN 'mixed'
                        ELSE 'snapshot'
                    END
                WHERE (
                    company_daily_prices.source != 'official'
                    OR excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms
                )
                  AND (
                    excluded.high_price > company_daily_prices.high_price
                    OR excluded.low_price < company_daily_prices.low_price
                    OR (
                        excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms
                        AND excluded.close_price != company_daily_prices.close_price
                    )
                )
                """,
                rows,
            )
            return int(cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else len(rows))

    def record_company_daily_bars(
        self,
        company_id: str,
        bars: list[dict[str, Any]],
        *,
        fetched_ts_ms: int | None = None,
    ) -> int:
        """將官方日 K 資料回填至本機每日股價表，並以實際抓取時間 observed_ts_ms 區分新舊。"""
        cid = str(company_id or "").strip()
        if not cid or not bars:
            return 0
        default_obs_ms = int(fetched_ts_ms) if fetched_ts_ms is not None and int(fetched_ts_ms) > 0 else int(time.time() * 1000)
        rows: list[tuple[str, int, float, float, float, float, int, int]] = []
        for b in bars:
            if not isinstance(b, dict):
                continue
            try:
                t_ms = int(b["time_ms"])
                o = float(b["open"])
                h = float(b["high"])
                l = float(b["low"])
                c = float(b["close"])
            except (KeyError, TypeError, ValueError):
                continue
            if t_ms <= 0 or min(o, h, l, c) <= 0:
                continue
            raw_obs = b.get("fetched_ts_ms")
            try:
                obs_ms = int(raw_obs) if raw_obs is not None and int(raw_obs) > 0 else default_obs_ms
            except (TypeError, ValueError):
                obs_ms = default_obs_ms
            hi = max(o, h, l, c)
            lo = min(o, h, l, c)
            day_ms = self._tw_day_start_ms(t_ms)
            rows.append((cid, day_ms, o, hi, lo, c, t_ms, obs_ms))
        if not rows:
            return 0
        with self._connect() as conn:
            cur = conn.executemany(
                """
                INSERT INTO company_daily_prices
                    (company_id, day_ms, open_price, high_price, low_price, close_price, last_ts_ms, observed_ts_ms, source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'official')
                ON CONFLICT(company_id, day_ms) DO UPDATE SET
                    open_price = CASE
                        WHEN excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms
                          OR company_daily_prices.source = 'snapshot'
                            THEN excluded.open_price
                        ELSE company_daily_prices.open_price
                    END,
                    high_price = CASE
                        WHEN company_daily_prices.observed_ts_ms > excluded.observed_ts_ms
                            THEN MAX(company_daily_prices.high_price, excluded.high_price)
                        ELSE excluded.high_price
                    END,
                    low_price = CASE
                        WHEN company_daily_prices.observed_ts_ms > excluded.observed_ts_ms
                            THEN MIN(company_daily_prices.low_price, excluded.low_price)
                        ELSE excluded.low_price
                    END,
                    close_price = CASE
                        WHEN excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms THEN excluded.close_price
                        ELSE company_daily_prices.close_price
                    END,
                    last_ts_ms = MAX(company_daily_prices.last_ts_ms, excluded.last_ts_ms),
                    observed_ts_ms = MAX(company_daily_prices.observed_ts_ms, excluded.observed_ts_ms),
                    source = CASE
                        WHEN company_daily_prices.observed_ts_ms > excluded.observed_ts_ms
                         AND (
                             company_daily_prices.high_price > excluded.high_price
                             OR company_daily_prices.low_price < excluded.low_price
                             OR company_daily_prices.close_price != excluded.close_price
                         ) THEN 'mixed'
                        ELSE 'official'
                    END
                WHERE (
                    company_daily_prices.source != 'official'
                    OR excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms
                )
                  AND (
                    company_daily_prices.source != CASE
                        WHEN company_daily_prices.observed_ts_ms > excluded.observed_ts_ms
                         AND (
                             company_daily_prices.high_price > excluded.high_price
                             OR company_daily_prices.low_price < excluded.low_price
                             OR company_daily_prices.close_price != excluded.close_price
                         ) THEN 'mixed'
                        ELSE 'official'
                    END
                    OR (
                        (
                            excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms
                            OR company_daily_prices.source = 'snapshot'
                        )
                        AND excluded.open_price != company_daily_prices.open_price
                    )
                    OR (
                        excluded.observed_ts_ms >= company_daily_prices.observed_ts_ms
                        AND (
                            excluded.high_price != company_daily_prices.high_price
                            OR excluded.low_price != company_daily_prices.low_price
                            OR excluded.close_price != company_daily_prices.close_price
                        )
                    )
                    OR (
                        company_daily_prices.observed_ts_ms > excluded.observed_ts_ms
                        AND (
                            excluded.high_price > company_daily_prices.high_price
                            OR excluded.low_price < company_daily_prices.low_price
                        )
                    )
                )
                """,
                rows,
            )
            return int(cur.rowcount if cur.rowcount is not None and cur.rowcount >= 0 else len(rows))

    def get_company_daily_prices(
        self,
        company_id: str,
        *,
        begin_ms: int | None = None,
        end_ms: int | None = None,
    ) -> list[dict[str, Any]]:
        """依日期升冪讀取指定公司的本機每日股價 OHLC 紀錄。"""
        cid = str(company_id or "").strip()
        if not cid:
            return []
        clauses = ["company_id = ?"]
        params: list[Any] = [cid]
        if begin_ms is not None:
            b_ms = int(begin_ms)
            clauses.append("(day_ms >= ? OR last_ts_ms >= ?)")
            params.extend([b_ms, b_ms])
        if end_ms is not None:
            clauses.append("day_ms <= ?")
            params.append(int(end_ms))
        where_sql = " AND ".join(clauses)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT day_ms, open_price, high_price, low_price, close_price, last_ts_ms, observed_ts_ms, source
                FROM company_daily_prices
                WHERE {where_sql}
                ORDER BY day_ms ASC
                """,
                params,
            ).fetchall()
        return [
            {
                "day_ms": int(r["day_ms"]),
                "time_ms": int(r["last_ts_ms"]),
                "observed_ts_ms": int(r["observed_ts_ms"] or r["last_ts_ms"]),
                "open": float(r["open_price"]),
                "high": float(r["high_price"]),
                "low": float(r["low_price"]),
                "close": float(r["close_price"]),
                "price": float(r["close_price"]),
                "source": str(r["source"] or "snapshot"),
            }
            for r in rows
        ]

    # ---------- Discord ↔ ACGN 帳號綁定 ----------
    def bind_account(
        self,
        discord_user_id: int,
        acgn_user_id: str,
        acgn_user_name: str,
    ) -> tuple[str, BoundAccount | None]:
        """
        1 對 1 綁定 Discord 帳號與 ACGN 帳號（禁止重複綁定）。
        回傳 (status, existing_binding)：
        - ("ok", None)                 : 綁定成功
        - ("already_bound_same", row)  : 此 Discord 帳號已綁定同一個 ACGN 帳號
        - ("already_bound_other", row) : 此 Discord 帳號已綁定其他 ACGN 帳號（須先 /unbind）
        - ("acgn_taken", row)          : 此 ACGN 帳號已被其他 Discord 帳號綁定
        """
        uid = int(discord_user_id)
        now = time.time()
        with self._connect() as conn:
            self_row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                WHERE discord_user_id = ?
                """,
                (uid,),
            ).fetchone()
            if self_row:
                existing = BoundAccount(**dict(self_row))
                if existing.acgn_user_id == acgn_user_id:
                    return ("already_bound_same", existing)
                return ("already_bound_other", existing)

            other_row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                WHERE acgn_user_id = ? AND discord_user_id != ?
                LIMIT 1
                """,
                (acgn_user_id, uid),
            ).fetchone()
            if other_row:
                return ("acgn_taken", BoundAccount(**dict(other_row)))

            try:
                conn.execute(
                    """
                    INSERT INTO user_bindings (discord_user_id, acgn_user_id, acgn_user_name, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (uid, acgn_user_id, acgn_user_name, now),
                )
            except sqlite3.IntegrityError:
                conflict_self = conn.execute(
                    "SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at FROM user_bindings WHERE discord_user_id = ?",
                    (uid,),
                ).fetchone()
                if conflict_self:
                    existing = BoundAccount(**dict(conflict_self))
                    return ("already_bound_same" if existing.acgn_user_id == acgn_user_id else "already_bound_other", existing)
                conflict_other = conn.execute(
                    "SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at FROM user_bindings WHERE acgn_user_id = ? LIMIT 1",
                    (acgn_user_id,),
                ).fetchone()
                return ("acgn_taken", BoundAccount(**dict(conflict_other)) if conflict_other else None)
        return ("ok", None)

    def unbind_account(self, discord_user_id: int) -> bool:
        uid = int(discord_user_id)
        with self._connect() as conn:
            old_row = conn.execute(
                "SELECT acgn_user_id FROM user_bindings WHERE discord_user_id = ?",
                (uid,),
            ).fetchone()
            cur = conn.execute(
                "DELETE FROM user_bindings WHERE discord_user_id = ?",
                (uid,),
            )
            if cur.rowcount > 0:
                self._prune_vip_deliveries_on_unbind_conn(conn, uid)
                if old_row and old_row["acgn_user_id"]:
                    self._cleanup_vip_user_snapshot_if_unmonitored_conn(
                        conn, str(old_row["acgn_user_id"])
                    )
                return True
            return False

    def get_bound_account(self, discord_user_id: int) -> BoundAccount | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                WHERE discord_user_id = ?
                """,
                (int(discord_user_id),),
            ).fetchone()
        if not row:
            return None
        return BoundAccount(**dict(row))

    def get_bound_account_by_acgn_id(self, acgn_user_id: str) -> BoundAccount | None:
        """依 ACGN User ID 查詢是否已被任一 Discord 帳號綁定。"""
        aid = (acgn_user_id or "").strip()
        if not aid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                WHERE acgn_user_id = ?
                LIMIT 1
                """,
                (aid,),
            ).fetchone()
        if not row:
            return None
        return BoundAccount(**dict(row))

    def force_bind_account(
        self,
        discord_user_id: int,
        acgn_user_id: str,
        acgn_user_name: str,
        overwrite: bool = False,
    ) -> tuple[str, list[BoundAccount]]:
        """
        限 Bot 擁有者／管理員使用的強制綁定（免簡介驗證）。
        - overwrite=False：維持 1 對 1 唯一檢查，衝突時不覆蓋並回傳衝突紀錄。
        - overwrite=True ：自動解除雙方衝突的既有綁定後建立新的 1 對 1 綁定，並回傳被覆蓋的舊紀錄清單。
        """
        if not overwrite:
            status, conflict = self.bind_account(discord_user_id, acgn_user_id, acgn_user_name)
            return (status, [conflict] if conflict is not None else [])

        uid = int(discord_user_id)
        aid = acgn_user_id.strip()
        now = time.time()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                WHERE discord_user_id = ? OR acgn_user_id = ?
                """,
                (uid, aid),
            ).fetchall()
            replaced = [BoundAccount(**dict(r)) for r in rows]
            if rows:
                conn.execute(
                    "DELETE FROM user_bindings WHERE discord_user_id = ? OR acgn_user_id = ?",
                    (uid, aid),
                )
            conn.execute(
                """
                INSERT INTO user_bindings (discord_user_id, acgn_user_id, acgn_user_name, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (uid, aid, acgn_user_name, now),
            )
            for old_acc in replaced:
                if old_acc.discord_user_id != uid or old_acc.acgn_user_id != aid:
                    self._prune_vip_deliveries_on_unbind_conn(conn, old_acc.discord_user_id)
                    self._cleanup_vip_user_snapshot_if_unmonitored_conn(
                        conn, old_acc.acgn_user_id
                    )
        return ("ok", replaced)

    def unbind_by_acgn_user_id(self, acgn_user_id: str) -> list[BoundAccount]:
        """依 ACGN User ID 強制解除對應的所有 Discord 綁定紀錄，回傳已移除清單。"""
        aid = (acgn_user_id or "").strip()
        if not aid:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                WHERE acgn_user_id = ?
                """,
                (aid,),
            ).fetchall()
            if not rows:
                return []
            conn.execute(
                "DELETE FROM user_bindings WHERE acgn_user_id = ?",
                (aid,),
            )
            removed_accounts = [BoundAccount(**dict(r)) for r in rows]
            for acc in removed_accounts:
                self._prune_vip_deliveries_on_unbind_conn(conn, acc.discord_user_id)
            self._cleanup_vip_user_snapshot_if_unmonitored_conn(conn, aid)
        return removed_accounts

    def list_bound_accounts(self) -> list[BoundAccount]:
        """列出所有已綁定帳號紀錄（依更新時間由新到舊，供 Bot 擁有者管理與補全使用）。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                ORDER BY updated_at DESC, discord_user_id ASC
                """
            ).fetchall()
        return [BoundAccount(**dict(r)) for r in rows]

    # ---------- 玩家選單名冊 ----------
    def get_status_db_counts(self) -> dict[str, int]:
        """於單一短生命週期連線內查詢 /status 面板所需的各資料表筆數與 SQLite 磁碟大小（含主庫、WAL、SHM）。"""
        tables = (
            "user_bindings",
            "saved_users",
            "scheduled_subs",
            "price_alerts",
            "target_price_alerts",
            "order_alerts",
            "foundation_alerts",
            "foundation_invest_alerts",
            "trade_alerts",
            "market_event_alerts",
            "vip_alerts",
            "blacklisted_users",
        )
        def _safe_file_size(p: Path) -> int:
            try:
                return int(p.stat().st_size)
            except OSError:
                return 0

        counts: dict[str, int] = {}
        with self._connect() as conn:
            for tbl in tables:
                counts[tbl] = int(conn.execute(f"SELECT COUNT(*) AS c FROM {tbl}").fetchone()["c"])
            # 在連線尚未關閉前統計主庫與 WAL/SHM 大小，避免最後連線關閉觸發 checkpoint 先清除檔案
            db_file = Path(self.db_path)
            main_bytes = _safe_file_size(db_file)
            wal_bytes = _safe_file_size(Path(f"{self.db_path}-wal"))
            shm_bytes = _safe_file_size(Path(f"{self.db_path}-shm"))
        counts["db_size_bytes"] = main_bytes
        counts["db_wal_size_bytes"] = wal_bytes
        counts["db_shm_size_bytes"] = shm_bytes
        counts["db_total_size_bytes"] = main_bytes + wal_bytes + shm_bytes
        return counts

    def get_saved_user_name(self, user_id: str) -> str | None:
        """從本地玩家名冊查詢指定 user_id 的名稱（於單一短生命週期連線內完成，方便以 to_thread 呼叫）。"""
        uid = str(user_id or "").strip()
        if not uid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT name FROM saved_users WHERE user_id = ?",
                (uid,),
            ).fetchone()
        if row and row["name"]:
            return str(row["name"])
        return None

    def get_saved_user_names(self, user_ids: list[str]) -> dict[str, str]:
        """批次從本地玩家名冊查詢多個 user_id 的名稱（於單一短生命週期連線內完成）。"""
        clean_ids = [str(u or "").strip() for u in user_ids if str(u or "").strip()]
        if not clean_ids:
            return {}
        unique_ids = list(dict.fromkeys(clean_ids))
        placeholders = ",".join("?" for _ in unique_ids)
        result: dict[str, str] = {}
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT user_id, name FROM saved_users WHERE user_id IN ({placeholders})",
                unique_ids,
            ).fetchall()
        for row in rows:
            if row["name"]:
                result[str(row["user_id"])] = str(row["name"])
        return result

    def upsert_user(
        self,
        user_id: str,
        name: str,
        rank_pos: int | None = None,
        rank_wealth: int = 0,
        roles: list[str] | None = None,
    ) -> None:
        """寫入或更新全域公開玩家名冊（不含個人釘選與別稱）。"""
        now = time.time()
        roles_json = json.dumps(list(roles), ensure_ascii=False) if roles is not None else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO saved_users (user_id, name, rank_pos, rank_wealth, roles, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    name = excluded.name,
                    rank_pos = COALESCE(excluded.rank_pos, saved_users.rank_pos),
                    rank_wealth = CASE WHEN excluded.rank_wealth > 0 THEN excluded.rank_wealth ELSE saved_users.rank_wealth END,
                    roles = CASE WHEN ? IS NOT NULL THEN ? ELSE saved_users.roles END,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    name,
                    rank_pos,
                    int(rank_wealth),
                    roles_json if roles_json is not None else "[]",
                    now,
                    roles_json,
                    roles_json,
                ),
            )

    def get_all_user_roles(self) -> dict[str, list[str]]:
        """讀取所有已知具有系統職位／金管會身分的玩家角色對照表。"""
        result: dict[str, list[str]] = {}
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT user_id, roles FROM saved_users WHERE roles != '[]' AND roles != ''"
            ).fetchall()
        for r in rows:
            try:
                parsed = json.loads(r["roles"] or "[]")
                if isinstance(parsed, list) and parsed:
                    result[r["user_id"]] = [str(x) for x in parsed]
            except Exception:
                pass
        return result

    def bulk_upsert_rank_users(self, rank_users: list[dict]) -> int:
        if not rank_users:
            return 0
        now = time.time()
        with self._connect() as conn:
            conn.execute("UPDATE saved_users SET rank_pos = NULL")
            conn.executemany(
                """
                INSERT INTO saved_users (user_id, name, rank_pos, rank_wealth, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    name = excluded.name,
                    rank_pos = excluded.rank_pos,
                    rank_wealth = excluded.rank_wealth,
                    updated_at = excluded.updated_at
                """,
                [
                    (
                        u["userId"],
                        u["name"],
                        int(u["rank"]),
                        int(u.get("totalWealth") or 0),
                        now,
                    )
                    for u in rank_users
                ],
            )
        return len(rank_users)

    def bulk_upsert_discovered_users(self, users: list[dict]) -> int:
        """批次匯入非排行榜來源（如季初新創／公司／金管會）探索到的玩家，保留既有排名、財富值與既有真實暱稱不被覆蓋。"""
        now = time.time()
        rows: list[tuple[str, str, float, int]] = []
        for u in users:
            uid = str(u.get("userId") or "").strip()
            name = str(u.get("name") or "").strip()
            if not uid or not name:
                continue
            is_fallback = 1 if u.get("nameFallback") else 0
            rows.append((uid, name, now, is_fallback))
        if not rows:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO saved_users (user_id, name, rank_pos, rank_wealth, updated_at)
                VALUES (?, ?, NULL, 0, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    name = CASE
                        WHEN ? = 0 OR saved_users.name = '' THEN excluded.name
                        ELSE saved_users.name
                    END,
                    updated_at = excluded.updated_at
                """,
                rows,
            )
        return len(rows)

    def set_user_roster_pref(
        self,
        discord_user_id: int,
        user_id: str,
        alias: str = "",
        pinned: bool = True,
    ) -> None:
        """為指定 Discord 使用者獨立設定個人玩家釘選與別稱。"""
        now = time.time()
        clean_alias = alias.strip()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_roster_prefs (discord_user_id, user_id, alias, pinned, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(discord_user_id, user_id) DO UPDATE SET
                    alias = CASE WHEN excluded.alias != '' THEN excluded.alias ELSE user_roster_prefs.alias END,
                    pinned = CASE WHEN excluded.pinned = 1 THEN 1 ELSE user_roster_prefs.pinned END,
                    updated_at = excluded.updated_at
                """,
                (int(discord_user_id), user_id, clean_alias, 1 if pinned else 0, now),
            )

    def remove_user_roster_pref(self, discord_user_id: int, user_id: str) -> bool:
        """移除指定 Discord 使用者的個人玩家釘選與別稱（不影響其他使用者或全域公開名冊）。"""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM user_roster_prefs WHERE discord_user_id = ? AND user_id = ?",
                (int(discord_user_id), user_id),
            )
            return cur.rowcount > 0

    def search_users(
        self,
        query: str = "",
        limit: int = 25,
        *,
        discord_user_id: int,
    ) -> list[SavedUser]:
        """搜尋玩家名冊，並自 user_roster_prefs 獨立讀取該 Discord 使用者的釘選與別稱。"""
        q = query.strip()
        where_clause = ""
        params: list[object] = [int(discord_user_id)]
        if q:
            like = f"%{q}%"
            where_clause = "WHERE s.name LIKE ? OR COALESCE(p.alias, '') LIKE ? OR s.user_id LIKE ?"
            params.extend([like, like, like])
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT
                    s.user_id,
                    s.name,
                    COALESCE(p.alias, '') AS alias,
                    COALESCE(p.pinned, 0) AS pinned,
                    s.rank_pos,
                    s.rank_wealth,
                    s.roles,
                    s.updated_at
                FROM saved_users s
                LEFT JOIN user_roster_prefs p
                  ON p.user_id = s.user_id AND p.discord_user_id = ?
                {where_clause}
                ORDER BY COALESCE(p.pinned, 0) DESC,
                    CASE WHEN s.rank_pos IS NULL THEN 1 ELSE 0 END ASC,
                    s.rank_pos ASC, s.updated_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [
            SavedUser(
                user_id=r["user_id"],
                name=r["name"],
                alias=r["alias"],
                pinned=bool(r["pinned"]),
                rank_pos=r["rank_pos"],
                rank_wealth=int(r["rank_wealth"] or 0),
                roles=json.loads(r["roles"] or "[]") if r["roles"] else [],
                updated_at=r["updated_at"],
            )
            for r in rows
        ]

    # ---------- 定時推播訂閱（含訂閱者 user_id） ----------
    def upsert_scheduled_sub(
        self,
        channel_id: int,
        user_id: int,
        company_id: str,
        company_name: str,
        interval_minutes: int,
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scheduled_subs (channel_id, user_id, company_id, company_name, interval_minutes, last_sent_ts)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, company_id) DO UPDATE SET
                    company_name = excluded.company_name,
                    interval_minutes = excluded.interval_minutes
                """,
                (int(channel_id), int(user_id), company_id, company_name, int(interval_minutes), now),
            )

    def remove_scheduled_sub(self, channel_id: int, user_id: int, company_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM scheduled_subs
                WHERE channel_id = ? AND company_id = ? AND (user_id = ? OR user_id = 0)
                """,
                (int(channel_id), company_id, int(user_id)),
            )
            return cur.rowcount > 0

    def list_due_scheduled_subs(self, now_ts: float | None = None) -> list[ScheduledSub]:
        now = now_ts if now_ts is not None else time.time()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, interval_minutes, last_sent_ts
                FROM scheduled_subs
                WHERE (? - last_sent_ts) >= (interval_minutes * 60)
                """,
                (now,),
            ).fetchall()
        return [ScheduledSub(**dict(r)) for r in rows]

    def mark_scheduled_sent(
        self,
        channel_id: int,
        user_id: int,
        company_id: str,
        sent_ts: float | None = None,
    ) -> None:
        ts = sent_ts if sent_ts is not None else time.time()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE scheduled_subs
                SET last_sent_ts = ?
                WHERE channel_id = ? AND user_id = ? AND company_id = ?
                """,
                (ts, int(channel_id), int(user_id), company_id),
            )

    def list_channel_scheduled_subs(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[ScheduledSub]:
        with self._connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, interval_minutes, last_sent_ts
                    FROM scheduled_subs
                    WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                    ORDER BY company_name
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, interval_minutes, last_sent_ts
                    FROM scheduled_subs
                    WHERE channel_id = ?
                    ORDER BY company_name, user_id
                    """,
                    (int(channel_id),),
                ).fetchall()
        return [ScheduledSub(**dict(r)) for r in rows]

    # ---------- 股價更新通知（含訂閱者 user_id） ----------
    def upsert_price_alert(
        self,
        channel_id: int,
        user_id: int,
        company_id: str,
        company_name: str,
        last_price: int | None,
        list_price: int | None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, company_id) DO UPDATE SET
                    company_name = excluded.company_name,
                    last_price = excluded.last_price,
                    list_price = excluded.list_price
                """,
                (int(channel_id), int(user_id), company_id, company_name, last_price, list_price),
            )

    def remove_price_alert(self, channel_id: int, user_id: int, company_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM price_alerts
                WHERE channel_id = ? AND company_id = ? AND (user_id = ? OR user_id = 0)
                """,
                (int(channel_id), company_id, int(user_id)),
            )
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(f"price:{company_id}:",),
                )
            return removed

    def list_all_price_alerts(self) -> list[PriceAlertSub]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, last_price, list_price
                FROM price_alerts
                """
            ).fetchall()
        return [PriceAlertSub(**dict(r)) for r in rows]

    def update_price_alert_snapshot(
        self,
        company_id: str,
        last_price: int | None,
        list_price: int | None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE price_alerts
                SET last_price = ?, list_price = ?
                WHERE company_id = ?
                """,
                (last_price, list_price, company_id),
            )

    def list_channel_price_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[PriceAlertSub]:
        with self._connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, last_price, list_price
                    FROM price_alerts
                    WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                    ORDER BY company_name
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, last_price, list_price
                    FROM price_alerts
                    WHERE channel_id = ?
                    ORDER BY company_name, user_id
                    """,
                    (int(channel_id),),
                ).fetchall()
        return [PriceAlertSub(**dict(r)) for r in rows]

    # ---------- 指定價位通知（含訂閱者 user_id） ----------
    def add_target_price_alert(
        self,
        channel_id: int,
        user_id: int,
        company_id: str,
        company_name: str,
        price_field: str,
        direction: str,
        target_price: int,
        one_shot: bool = True,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO target_price_alerts (
                    channel_id, user_id, company_id, company_name,
                    price_field, direction, target_price, one_shot, triggered
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    int(channel_id),
                    int(user_id),
                    company_id,
                    company_name,
                    price_field,
                    direction,
                    int(target_price),
                    1 if one_shot else 0,
                ),
            )
            return int(cur.lastrowid)

    def remove_target_price_alert(self, channel_id: int, user_id: int, alert_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM target_price_alerts
                WHERE id = ? AND channel_id = ? AND (user_id = ? OR user_id = 0)
                """,
                (int(alert_id), int(channel_id), int(user_id)),
            )
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(f"target:{int(alert_id)}:",),
                )
            return removed

    def delete_target_price_alert_by_id(self, alert_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM target_price_alerts WHERE id = ?", (int(alert_id),))

    def set_target_price_triggered(self, alert_id: int, triggered: bool) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE target_price_alerts SET triggered = ? WHERE id = ?",
                (1 if triggered else 0, int(alert_id)),
            )

    def list_all_target_price_alerts(self) -> list[TargetPriceAlert]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, channel_id, user_id, company_id, company_name,
                       price_field, direction, target_price, one_shot, triggered
                FROM target_price_alerts
                """
            ).fetchall()
        return [
            TargetPriceAlert(
                id=r["id"],
                channel_id=r["channel_id"],
                user_id=int(r["user_id"] or 0),
                company_id=r["company_id"],
                company_name=r["company_name"],
                price_field=r["price_field"],
                direction=r["direction"],
                target_price=r["target_price"],
                one_shot=bool(r["one_shot"]),
                triggered=bool(r["triggered"]),
            )
            for r in rows
        ]

    def list_channel_target_price_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[TargetPriceAlert]:
        with self._connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT id, channel_id, user_id, company_id, company_name,
                           price_field, direction, target_price, one_shot, triggered
                    FROM target_price_alerts
                    WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                    ORDER BY id
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, channel_id, user_id, company_id, company_name,
                           price_field, direction, target_price, one_shot, triggered
                    FROM target_price_alerts
                    WHERE channel_id = ?
                    ORDER BY id
                    """,
                    (int(channel_id),),
                ).fetchall()
        return [
            TargetPriceAlert(
                id=r["id"],
                channel_id=r["channel_id"],
                user_id=int(r["user_id"] or 0),
                company_id=r["company_id"],
                company_name=r["company_name"],
                price_field=r["price_field"],
                direction=r["direction"],
                target_price=r["target_price"],
                one_shot=bool(r["one_shot"]),
                triggered=bool(r["triggered"]),
            )
            for r in rows
        ]

    # ---------- 新買賣單追蹤通知（含訂閱者 user_id） ----------
    def upsert_order_alert(
        self,
        channel_id: int,
        user_id: int,
        company_id: str,
        company_name: str,
        watch_type: str = "both",
        seen_order_ids: list[str] | None = None,
    ) -> None:
        seen_json = json.dumps(list(seen_order_ids or []), ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO order_alerts (channel_id, user_id, company_id, company_name, watch_type, seen_order_ids)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, company_id) DO UPDATE SET
                    company_name = excluded.company_name,
                    watch_type = excluded.watch_type,
                    seen_order_ids = excluded.seen_order_ids
                """,
                (int(channel_id), int(user_id), company_id, company_name, watch_type, seen_json),
            )

    def remove_order_alert(self, channel_id: int, user_id: int, company_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM order_alerts
                WHERE channel_id = ? AND company_id = ? AND (user_id = ? OR user_id = 0)
                """,
                (int(channel_id), company_id, int(user_id)),
            )
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(
                        f"order:{company_id}:",
                        f"catchup_overflow:order:{company_id}:",
                    ),
                )
            return removed

    def _row_to_order_alert(self, r: sqlite3.Row) -> OrderAlertSub:
        try:
            seen = json.loads(r["seen_order_ids"] or "[]")
            if not isinstance(seen, list):
                seen = []
        except Exception:
            seen = []
        return OrderAlertSub(
            channel_id=r["channel_id"],
            user_id=int(r["user_id"] or 0),
            company_id=r["company_id"],
            company_name=r["company_name"],
            watch_type=r["watch_type"],
            seen_order_ids=[str(x) for x in seen],
        )

    def list_all_order_alerts(self) -> list[OrderAlertSub]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, watch_type, seen_order_ids
                FROM order_alerts
                """
            ).fetchall()
        return [self._row_to_order_alert(r) for r in rows]

    def list_channel_order_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[OrderAlertSub]:
        with self._connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, watch_type, seen_order_ids
                    FROM order_alerts
                    WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                    ORDER BY company_name
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, watch_type, seen_order_ids
                    FROM order_alerts
                    WHERE channel_id = ?
                    ORDER BY company_name, user_id
                    """,
                    (int(channel_id),),
                ).fetchall()
        return [self._row_to_order_alert(r) for r in rows]

    def update_order_alert_seen(self, company_id: str, seen_order_ids: list[str]) -> None:
        seen_json = json.dumps(list(seen_order_ids), ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE order_alerts
                SET seen_order_ids = ?
                WHERE company_id = ?
                """,
                (seen_json, company_id),
            )

    # ---------- 新創計畫通知（含訂閱者 user_id） ----------
    def upsert_foundation_alert(
        self,
        channel_id: int,
        user_id: int,
        seen_foundation_ids: list[str] | None = None,
    ) -> None:
        seen_json = json.dumps(list(seen_foundation_ids or []), ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO foundation_alerts (channel_id, user_id, seen_foundation_ids)
                VALUES (?, ?, ?)
                ON CONFLICT(channel_id, user_id) DO UPDATE SET
                    seen_foundation_ids = excluded.seen_foundation_ids
                """,
                (int(channel_id), int(user_id), seen_json),
            )

    def remove_foundation_alert(self, channel_id: int, user_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM foundation_alerts
                WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                """,
                (int(channel_id), int(user_id)),
            )
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=("foundation:",),
                )
            return removed

    def _row_to_foundation_alert(self, r: sqlite3.Row) -> FoundationAlertSub:
        try:
            seen = json.loads(r["seen_foundation_ids"] or "[]")
            if not isinstance(seen, list):
                seen = []
        except Exception:
            seen = []
        return FoundationAlertSub(
            channel_id=r["channel_id"],
            user_id=int(r["user_id"] or 0),
            seen_foundation_ids=[str(x) for x in seen],
        )

    def list_all_foundation_alerts(self) -> list[FoundationAlertSub]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT channel_id, user_id, seen_foundation_ids FROM foundation_alerts"
            ).fetchall()
        return [self._row_to_foundation_alert(r) for r in rows]

    def list_channel_foundation_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[FoundationAlertSub]:
        with self._connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, seen_foundation_ids
                    FROM foundation_alerts
                    WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, seen_foundation_ids
                    FROM foundation_alerts
                    WHERE channel_id = ?
                    ORDER BY user_id
                    """,
                    (int(channel_id),),
                ).fetchall()
        return [self._row_to_foundation_alert(r) for r in rows]

    def update_all_foundation_seen(self, seen_foundation_ids: list[str]) -> None:
        seen_json = json.dumps(list(seen_foundation_ids), ensure_ascii=False)
        with self._connect() as conn:
            conn.execute("UPDATE foundation_alerts SET seen_foundation_ids = ?", (seen_json,))

    # ---------- 新創投資即時追蹤與上市自動轉追蹤 ----------
    def upsert_foundation_invest_alert(
        self,
        channel_id: int,
        user_id: int,
        foundation_id: str,
        company_name: str,
        auto_follow_types: Iterable[str] | None = None,
        *,
        initial_sub_baseline: list[dict] | None = None,
    ) -> bool:
        """寫入或更新新創投資追蹤訂閱；僅在首次建立訂閱時寫入 initial_sub_baseline，並回傳是否為新建。"""
        fid = str(foundation_id or "").strip()
        if not fid:
            return False
        cname = str(company_name or fid).strip() or fid
        norm_types = normalize_foundation_auto_follow_types(auto_follow_types)
        types_json = json.dumps(list(norm_types), ensure_ascii=False)
        now_ts = time.time()
        clean_base: list[dict] | None = None
        if initial_sub_baseline is not None:
            clean_base = [
                {"userId": str(i.get("userId") or ""), "amount": int(i.get("amount") or 0)}
                for i in initial_sub_baseline
                if isinstance(i, dict) and str(i.get("userId") or "").strip()
            ]
        with self._connect() as conn:
            existing_row = conn.execute(
                """
                SELECT 1 FROM foundation_invest_alerts
                WHERE channel_id = ? AND user_id = ? AND foundation_id = ?
                """,
                (int(channel_id), int(user_id), fid),
            ).fetchone()
            is_new = existing_row is None
            conn.execute(
                """
                INSERT INTO foundation_invest_alerts
                    (channel_id, user_id, foundation_id, company_name, auto_follow_types, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, foundation_id) DO UPDATE SET
                    company_name = excluded.company_name,
                    auto_follow_types = excluded.auto_follow_types
                """,
                (int(channel_id), int(user_id), fid, cname, types_json, now_ts),
            )
            if is_new and clean_base is not None:
                row = conn.execute(
                    "SELECT value FROM bot_meta WHERE key = ?",
                    ("foundation_invest_sub_baselines",),
                ).fetchone()
                baselines: dict[str, dict[str, list[dict]]] = {}
                if row and row["value"]:
                    try:
                        parsed = json.loads(row["value"])
                        if isinstance(parsed, dict):
                            baselines = parsed
                    except Exception:
                        baselines = {}
                fid_map = baselines.get(fid)
                if not isinstance(fid_map, dict):
                    fid_map = {}
                fid_map[f"{int(channel_id)}:{int(user_id)}"] = clean_base
                baselines[fid] = fid_map
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (
                        "foundation_invest_sub_baselines",
                        json.dumps(baselines, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
            return is_new

    def remove_foundation_invest_alert(
        self,
        channel_id: int,
        user_id: int,
        foundation_id: str,
    ) -> bool:
        fid = str(foundation_id or "").strip()
        if not fid:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM foundation_invest_alerts
                WHERE channel_id = ? AND user_id = ? AND foundation_id = ?
                """,
                (int(channel_id), int(user_id), fid),
            )
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(f"foundation_invest:{fid}:",),
                )
            return removed

    def remove_foundation_invest_alerts_by_foundation(self, foundation_id: str) -> int:
        """新創結算（上市或失敗）後清除所有針對該新創的投資追蹤訂閱與待重試投資異動通知。"""
        fid = str(foundation_id or "").strip()
        if not fid:
            return 0
        escaped_fid = fid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like_pat = f"foundation_invest:{escaped_fid}:%"
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM foundation_invest_alerts WHERE foundation_id = ?",
                (fid,),
            )
            conn.execute(
                """
                DELETE FROM notification_deliveries
                WHERE status = 'pending'
                  AND event_key LIKE ? ESCAPE '\\'
                """,
                (like_pat,),
            )
            return int(cur.rowcount or 0)

    def _row_to_foundation_invest_alert(self, r: sqlite3.Row) -> FoundationInvestAlertSub:
        try:
            raw_types = json.loads(r["auto_follow_types"] or "[]")
            if not isinstance(raw_types, list):
                raw_types = []
        except Exception:
            raw_types = []
        return FoundationInvestAlertSub(
            channel_id=int(r["channel_id"]),
            user_id=int(r["user_id"] or 0),
            foundation_id=str(r["foundation_id"]),
            company_name=str(r["company_name"]),
            auto_follow_types=normalize_foundation_auto_follow_types(raw_types),
            created_at=float(r["created_at"] or 0.0),
        )

    def get_foundation_invest_alert(
        self,
        channel_id: int,
        user_id: int,
        foundation_id: str,
    ) -> FoundationInvestAlertSub | None:
        fid = str(foundation_id or "").strip()
        if not fid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT channel_id, user_id, foundation_id, company_name, auto_follow_types, created_at
                FROM foundation_invest_alerts
                WHERE channel_id = ? AND user_id = ? AND foundation_id = ?
                """,
                (int(channel_id), int(user_id), fid),
            ).fetchone()
        return self._row_to_foundation_invest_alert(row) if row else None

    def list_all_foundation_invest_alerts(self) -> list[FoundationInvestAlertSub]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, foundation_id, company_name, auto_follow_types, created_at
                FROM foundation_invest_alerts
                ORDER BY company_name, foundation_id, channel_id, user_id
                """
            ).fetchall()
        return [self._row_to_foundation_invest_alert(r) for r in rows]

    def list_foundation_invest_alerts_by_foundation(
        self,
        foundation_id: str,
    ) -> list[FoundationInvestAlertSub]:
        fid = str(foundation_id or "").strip()
        if not fid:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, foundation_id, company_name, auto_follow_types, created_at
                FROM foundation_invest_alerts
                WHERE foundation_id = ?
                ORDER BY channel_id, user_id
                """,
                (fid,),
            ).fetchall()
        return [self._row_to_foundation_invest_alert(r) for r in rows]

    def list_channel_foundation_invest_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[FoundationInvestAlertSub]:
        with self._connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, foundation_id, company_name, auto_follow_types, created_at
                    FROM foundation_invest_alerts
                    WHERE channel_id = ? AND user_id = ?
                    ORDER BY company_name, foundation_id
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, foundation_id, company_name, auto_follow_types, created_at
                    FROM foundation_invest_alerts
                    WHERE channel_id = ?
                    ORDER BY company_name, foundation_id, user_id
                    """,
                    (int(channel_id),),
                ).fetchall()
        return [self._row_to_foundation_invest_alert(r) for r in rows]

    # ---------- 即時成交交易追蹤（含訂閱者 user_id 與最低成交額門檻） ----------
    def upsert_trade_alert(
        self,
        channel_id: int,
        user_id: int,
        company_id: str,
        company_name: str,
        min_total: int = 0,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO trade_alerts (channel_id, user_id, company_id, company_name, min_total)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, company_id) DO UPDATE SET
                    company_name = excluded.company_name,
                    min_total = excluded.min_total
                """,
                (int(channel_id), int(user_id), company_id, company_name, max(0, int(min_total))),
            )

    def remove_trade_alert(self, channel_id: int, user_id: int, company_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM trade_alerts
                WHERE channel_id = ? AND company_id = ? AND (user_id = ? OR user_id = 0)
                """,
                (int(channel_id), company_id, int(user_id)),
            )
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(
                        f"trade:{company_id}:",
                        f"catchup_overflow:trade:{company_id}:",
                    ),
                )
            return removed

    def list_all_trade_alerts(self) -> list[TradeAlertSub]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, min_total
                FROM trade_alerts
                """
            ).fetchall()
        return [TradeAlertSub(**dict(r)) for r in rows]

    def list_channel_trade_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[TradeAlertSub]:
        with self._connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, min_total
                    FROM trade_alerts
                    WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                    ORDER BY company_name
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, min_total
                    FROM trade_alerts
                    WHERE channel_id = ?
                    ORDER BY company_name, user_id
                    """,
                    (int(channel_id),),
                ).fetchall()
        return [TradeAlertSub(**dict(r)) for r in rows]


    # ---------- 系統市場事件通知（股價更新／高價釋股／低量釋股，跨賽季保留） ----------
    def upsert_market_event_alert(
        self,
        channel_id: int,
        user_id: int,
        event_type: str,
        notify_mode: str = "both",
        lead_minutes: int = 0,
    ) -> None:
        lead = max(0, min(60, int(lead_minutes)))
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO market_event_alerts (channel_id, user_id, event_type, notify_mode, lead_minutes)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, event_type) DO UPDATE SET
                    notify_mode = excluded.notify_mode,
                    lead_minutes = excluded.lead_minutes
                """,
                (channel_id, user_id, event_type, notify_mode, lead),
            )

    def remove_market_event_alert(self, channel_id: int, user_id: int, event_type: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM market_event_alerts
                WHERE channel_id = ? AND user_id = ? AND event_type = ?
                """,
                (int(channel_id), int(user_id), event_type),
            )
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(f"market:{event_type}:",),
                )
            return removed

    def list_channel_market_event_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[MarketEventAlertSub]:
        with self._connect() as conn:
            if user_id is None:
                rows = conn.execute(
                    """
                    SELECT * FROM market_event_alerts
                    WHERE channel_id = ?
                    ORDER BY event_type, user_id
                    """,
                    (channel_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM market_event_alerts
                    WHERE channel_id = ? AND user_id = ?
                    ORDER BY event_type
                    """,
                    (channel_id, user_id),
                ).fetchall()
        return [
            MarketEventAlertSub(
                channel_id=int(r["channel_id"]),
                user_id=int(r["user_id"]),
                event_type=str(r["event_type"]),
                notify_mode=str(r["notify_mode"]),
                lead_minutes=int(r["lead_minutes"] or 0),
            )
            for r in rows
        ]

    def list_all_market_event_alerts(
        self,
        event_type: str | None = None,
    ) -> list[MarketEventAlertSub]:
        with self._connect() as conn:
            if event_type is None:
                rows = conn.execute("SELECT * FROM market_event_alerts").fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM market_event_alerts WHERE event_type = ?",
                    (event_type,),
                ).fetchall()
        return [
            MarketEventAlertSub(
                channel_id=int(r["channel_id"]),
                user_id=int(r["user_id"]),
                event_type=str(r["event_type"]),
                notify_mode=str(r["notify_mode"]),
                lead_minutes=int(r["lead_minutes"] or 0),
            )
            for r in rows
        ]

    # ---------- VIP 升級與 Lv.5／第 7 名專屬 Lv.4 監察通知與快照 ----------
    def upsert_vip_alert(
        self,
        channel_id: int,
        user_id: int,
        scope: str,
        company_id: str = "",
        company_name: str = "",
    ) -> None:
        """新增或更新頻道內使用者的 VIP 監察訂閱（all_vip / all_holdings / company）。"""
        sc = str(scope or "").strip()
        if sc not in ("all_vip", "all_holdings", "company"):
            raise ValueError(f"Unsupported VIP alert scope: {scope!r}")
        cid = str(company_id or "").strip() if sc == "company" else ""
        if sc == "company" and not cid:
            raise ValueError("company_id is required when scope == 'company'")
        cname = (str(company_name or "").strip() or cid) if sc == "company" else ""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vip_alerts (channel_id, user_id, scope, company_id, company_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, scope, company_id) DO UPDATE SET
                    company_name = excluded.company_name
                """,
                (int(channel_id), int(user_id), sc, cid, cname, now),
            )

    def remove_vip_alert(
        self,
        channel_id: int,
        user_id: int,
        scope: str,
        company_id: str = "",
    ) -> bool:
        """取消頻道內使用者的指定 VIP 監察訂閱，並同步修剪不再適用的 pending 補發通知。"""
        ch_id = int(channel_id)
        uid = int(user_id)
        sc = str(scope or "").strip()
        cid = str(company_id or "").strip() if sc == "company" else ""
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM vip_alerts
                WHERE channel_id = ? AND user_id = ? AND scope = ? AND company_id = ?
                """,
                (ch_id, uid, sc, cid),
            )
            removed = cur.rowcount > 0
            if removed:
                rem_rows = conn.execute(
                    """
                    SELECT scope, company_id FROM vip_alerts
                    WHERE channel_id = ? AND user_id = ?
                    """,
                    (ch_id, uid),
                ).fetchall()
                if not rem_rows:
                    self._prune_user_from_pending_deliveries_conn(
                        conn,
                        uid,
                        channel_id=ch_id,
                        event_prefixes=("vip:",),
                    )
                elif sc == "company" and not any(
                    str(r["scope"]) in ("all_vip", "all_holdings") for r in rem_rows
                ):
                    self._prune_user_from_pending_deliveries_conn(
                        conn,
                        uid,
                        channel_id=ch_id,
                        event_prefixes=(
                            f"vip:level:{cid}:",
                            f"vip:lv5:{cid}:",
                            f"vip:rank7:{cid}:",
                        ),
                    )
                # 若該使用者跨所有頻道已無任何 VIP 訂閱，清除其個人監察基線以便重訂時靜默重建
                has_any_vip = conn.execute(
                    "SELECT 1 FROM vip_alerts WHERE user_id = ? LIMIT 1",
                    (uid,),
                ).fetchone()
                if has_any_vip is None:
                    bind_row = conn.execute(
                        "SELECT acgn_user_id FROM user_bindings WHERE discord_user_id = ?",
                        (uid,),
                    ).fetchone()
                    if bind_row and bind_row["acgn_user_id"]:
                        self._cleanup_vip_user_snapshot_if_unmonitored_conn(
                            conn, str(bind_row["acgn_user_id"])
                        )
                # 若無任何廣域（all_vip / all_holdings）訂閱，立即清理已無訂閱者的公司快照
                has_broad = conn.execute(
                    "SELECT 1 FROM vip_alerts WHERE scope IN ('all_vip', 'all_holdings') LIMIT 1"
                ).fetchone()
                if has_broad is None:
                    if sc == "company" and cid:
                        still_cid = conn.execute(
                            "SELECT 1 FROM vip_alerts WHERE scope = 'company' AND company_id = ? LIMIT 1",
                            (cid,),
                        ).fetchone()
                        if still_cid is None:
                            conn.execute(
                                "DELETE FROM vip_company_snapshots WHERE company_id = ?",
                                (cid,),
                            )
                    else:
                        conn.execute(
                            "DELETE FROM vip_company_snapshots WHERE company_id NOT IN ("
                            "SELECT DISTINCT company_id FROM vip_alerts WHERE scope = 'company' AND company_id != ''"
                            ")"
                        )
            return removed

    def list_channel_vip_alerts(
        self,
        channel_id: int,
        user_id: int | None = None,
    ) -> list[VipAlertSub]:
        """列出指定頻道（或頻道內指定使用者）的 VIP 監察訂閱。"""
        with self._connect() as conn:
            if user_id is None:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, scope, company_id, company_name, created_at
                    FROM vip_alerts
                    WHERE channel_id = ?
                    ORDER BY scope, company_name, user_id
                    """,
                    (int(channel_id),),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, scope, company_id, company_name, created_at
                    FROM vip_alerts
                    WHERE channel_id = ? AND user_id = ?
                    ORDER BY scope, company_name
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
        return [
            VipAlertSub(
                channel_id=int(r["channel_id"]),
                user_id=int(r["user_id"]),
                scope=str(r["scope"]),
                company_id=str(r["company_id"] or ""),
                company_name=str(r["company_name"] or ""),
                created_at=float(r["created_at"] or 0.0),
            )
            for r in rows
        ]

    def list_all_vip_alerts(self) -> list[VipAlertSub]:
        """列出跨所有頻道的全部 VIP 監察訂閱。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, scope, company_id, company_name, created_at
                FROM vip_alerts
                ORDER BY channel_id, user_id, scope, company_id
                """
            ).fetchall()
        return [
            VipAlertSub(
                channel_id=int(r["channel_id"]),
                user_id=int(r["user_id"]),
                scope=str(r["scope"]),
                company_id=str(r["company_id"] or ""),
                company_name=str(r["company_name"] or ""),
                created_at=float(r["created_at"] or 0.0),
            )
            for r in rows
        ]

    def get_vip_poll_context(self) -> dict[str, Any]:
        """單次連線讀取 VIP 輪詢所需的全部訂閱、帳號綁定與黑名單集合。"""
        with self._connect() as conn:
            sub_rows = conn.execute(
                """
                SELECT channel_id, user_id, scope, company_id, company_name, created_at
                FROM vip_alerts
                ORDER BY channel_id, user_id, scope, company_id
                """
            ).fetchall()
            bind_rows = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at
                FROM user_bindings
                """
            ).fetchall()
            bl_rows = conn.execute("SELECT user_id FROM blacklisted_users").fetchall()
        subs = [
            VipAlertSub(
                channel_id=int(r["channel_id"]),
                user_id=int(r["user_id"]),
                scope=str(r["scope"]),
                company_id=str(r["company_id"] or ""),
                company_name=str(r["company_name"] or ""),
                created_at=float(r["created_at"] or 0.0),
            )
            for r in sub_rows
        ]
        bindings = {
            int(r["discord_user_id"]): BoundAccount(
                discord_user_id=int(r["discord_user_id"]),
                acgn_user_id=str(r["acgn_user_id"]),
                acgn_user_name=str(r["acgn_user_name"]),
                updated_at=float(r["updated_at"] or 0.0),
            )
            for r in bind_rows
        }
        blacklisted_ids = {int(r["user_id"]) for r in bl_rows}
        return {
            "subs": subs,
            "bindings": bindings,
            "blacklisted_ids": blacklisted_ids,
        }

    def get_vip_user_snapshot(
        self,
        acgn_user_id: str,
    ) -> tuple[bool, dict[str, tuple[int, float]]]:
        """讀取指定 ACGN 玩家的個人 VIP 基線旗標與各公司 (level, score) 快照。"""
        aid = str(acgn_user_id or "").strip()
        if not aid:
            return (False, {})
        with self._connect() as conn:
            mon = conn.execute(
                "SELECT 1 FROM vip_user_monitors WHERE acgn_user_id = ? LIMIT 1",
                (aid,),
            ).fetchone()
            rows = conn.execute(
                """
                SELECT company_id, vip_level, score
                FROM vip_user_snapshots
                WHERE acgn_user_id = ?
                """,
                (aid,),
            ).fetchall()
        snap = {
            str(r["company_id"]): (int(r["vip_level"] or 0), float(r["score"] or 0.0))
            for r in rows
            if r["company_id"]
        }
        return (mon is not None, snap)

    def get_vip_user_holdings_snapshot(self, acgn_user_id: str) -> set[str] | None:
        """讀取指定 ACGN 玩家最近一次成功查詢的持股公司 ID 集合（尚未建立紀錄時回傳 None）。"""
        aid = str(acgn_user_id or "").strip()
        if not aid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT holdings_json FROM vip_user_monitors WHERE acgn_user_id = ? LIMIT 1",
                (aid,),
            ).fetchone()
        if not row or row["holdings_json"] is None:
            return None
        try:
            raw = json.loads(str(row["holdings_json"]))
            if isinstance(raw, list):
                return {str(c).strip() for c in raw if str(c).strip()}
        except Exception:
            return None
        return None

    def replace_vip_user_snapshot(
        self,
        acgn_user_id: str,
        levels_by_company: dict[str, tuple[int, float]],
        *,
        holdings_cids: set[str] | None = None,
        updated_at: float | None = None,
    ) -> None:
        """原子更新指定 ACGN 玩家的個人 VIP 快照並標記已完成基線初始化（可選同步更新持股公司集合）。"""
        aid = str(acgn_user_id or "").strip()
        if not aid:
            return
        now = time.time() if updated_at is None else float(updated_at)
        holdings_json = (
            None
            if holdings_cids is None
            else json.dumps(
                sorted({str(c).strip() for c in holdings_cids if str(c).strip()}),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vip_user_monitors (acgn_user_id, initialized_at, holdings_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(acgn_user_id) DO UPDATE SET
                    holdings_json = COALESCE(excluded.holdings_json, vip_user_monitors.holdings_json),
                    updated_at = excluded.updated_at
                """,
                (aid, now, holdings_json, now),
            )
            conn.execute(
                "DELETE FROM vip_user_snapshots WHERE acgn_user_id = ?",
                (aid,),
            )
            if levels_by_company:
                conn.executemany(
                    """
                    INSERT INTO vip_user_snapshots (acgn_user_id, company_id, vip_level, score, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    [
                        (aid, str(cid), int(lvl), float(score), now)
                        for cid, (lvl, score) in levels_by_company.items()
                        if cid
                    ],
                )

    def _prune_vip_deliveries_on_unbind_conn(
        self,
        conn: sqlite3.Connection,
        discord_user_id: int,
    ) -> None:
        """解除或更換綁定時修剪個人 VIP 與廣域 Lv.5 待補發通知，僅保留使用者明確以單一公司訂閱的 vip:lv5: 通知。"""
        uid = int(discord_user_id)
        company_pairs = {
            (int(r["channel_id"]), str(r["company_id"]))
            for r in conn.execute(
                "SELECT channel_id, company_id FROM vip_alerts WHERE user_id = ? AND scope = 'company' AND company_id != ''",
                (uid,),
            ).fetchall()
        }

        def _keep_explicit_company_lv5(ev_key: str, ch_id: int) -> bool:
            if not company_pairs or not ev_key.startswith("vip:lv5:"):
                return False
            parts = ev_key.split(":")
            return len(parts) >= 3 and (ch_id, parts[2]) in company_pairs

        self._prune_user_from_pending_deliveries_conn(
            conn,
            uid,
            event_prefixes=("vip:",),
            keep_event_fn=_keep_explicit_company_lv5,
        )

    def _cleanup_vip_user_snapshot_if_unmonitored_conn(
        self,
        conn: sqlite3.Connection,
        acgn_user_id: str,
    ) -> bool:
        """若指定 ACGN 玩家已無任何已綁定的有效 VIP 訂閱，清除其個人監察與快照以利日後靜默重建基線。"""
        aid = str(acgn_user_id or "").strip()
        if not aid:
            return False
        still_monitored = conn.execute(
            """
            SELECT 1
            FROM user_bindings b
            INNER JOIN vip_alerts v ON v.user_id = b.discord_user_id
            WHERE b.acgn_user_id = ?
            LIMIT 1
            """,
            (aid,),
        ).fetchone()
        if still_monitored is not None:
            return False
        cur = conn.execute(
            "DELETE FROM vip_user_monitors WHERE acgn_user_id = ?",
            (aid,),
        )
        conn.execute(
            "DELETE FROM vip_user_snapshots WHERE acgn_user_id = ?",
            (aid,),
        )
        return cur.rowcount > 0

    def prune_inactive_vip_snapshots(
        self,
        active_acgn_user_ids: set[str],
        active_company_ids: set[str] | None = None,
    ) -> tuple[int, int]:
        """修剪已不再受監察的玩家個人基線與（可選）公司快照，避免停監空窗後重新訂閱誤發舊通知。"""
        clean_users = sorted({str(u).strip() for u in active_acgn_user_ids if str(u).strip()})
        removed_users = 0
        removed_companies = 0
        with self._connect() as conn:
            if not clean_users:
                removed_users = int(conn.execute("DELETE FROM vip_user_monitors").rowcount or 0)
                conn.execute("DELETE FROM vip_user_snapshots")
            else:
                placeholders = ",".join("?" for _ in clean_users)
                removed_users = int(
                    conn.execute(
                        f"DELETE FROM vip_user_monitors WHERE acgn_user_id NOT IN ({placeholders})",
                        clean_users,
                    ).rowcount
                    or 0
                )
                conn.execute(
                    f"DELETE FROM vip_user_snapshots WHERE acgn_user_id NOT IN ({placeholders})",
                    clean_users,
                )
            if active_company_ids is not None:
                clean_cids = sorted({str(c).strip() for c in active_company_ids if str(c).strip()})
                if not clean_cids:
                    removed_companies = int(
                        conn.execute("DELETE FROM vip_company_snapshots").rowcount or 0
                    )
                else:
                    c_placeholders = ",".join("?" for _ in clean_cids)
                    removed_companies = int(
                        conn.execute(
                            f"DELETE FROM vip_company_snapshots WHERE company_id NOT IN ({c_placeholders})",
                            clean_cids,
                        ).rowcount
                        or 0
                    )
        return (removed_users, removed_companies)

    def get_vip_company_snapshot(self, company_id: str) -> VipCompanySnapshot | None:
        """讀取指定公司的 Lv.5 名單與可選的全數 Lv.4 分數快照（含第 7 名持有人）。"""
        cid = str(company_id or "").strip()
        if not cid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT company_id, lv5_json, lv4_json, lv4_rank7_uid, updated_at
                FROM vip_company_snapshots
                WHERE company_id = ?
                """,
                (cid,),
            ).fetchone()
        if not row:
            return None
        try:
            raw_lv5 = json.loads(str(row["lv5_json"] or "[]"))
            lv5_entries = [x for x in raw_lv5 if isinstance(x, dict)] if isinstance(raw_lv5, list) else []
        except Exception:
            lv5_entries = []
        lv4_scores: dict[str, float] | None = None
        if row["lv4_json"] is not None and str(row["lv4_json"]).strip() != "":
            try:
                raw_lv4 = json.loads(str(row["lv4_json"]))
                if isinstance(raw_lv4, dict):
                    lv4_scores = {str(k): float(v) for k, v in raw_lv4.items()}
            except Exception:
                lv4_scores = None
        raw_holder = row["lv4_rank7_uid"]
        lv4_rank7_uid = (
            (str(raw_holder).strip() or None)
            if (lv4_scores is not None and raw_holder is not None)
            else None
        )
        return VipCompanySnapshot(
            company_id=str(row["company_id"]),
            lv5_entries=lv5_entries,
            lv4_scores=lv4_scores,
            updated_at=float(row["updated_at"] or 0.0),
            lv4_rank7_uid=lv4_rank7_uid,
        )

    def upsert_vip_company_snapshot(
        self,
        company_id: str,
        lv5_entries: list[dict[str, Any]],
        lv4_scores: dict[str, float] | None,
        *,
        lv4_rank7_uid: str | None = None,
        updated_at: float | None = None,
    ) -> None:
        """寫入或更新指定公司的 Lv.5 名單與可選 Lv.4 分數快照（lv4_scores 為 None 時清空 Lv.4 基線與持有人）。"""
        cid = str(company_id or "").strip()
        if not cid:
            return
        now = time.time() if updated_at is None else float(updated_at)
        lv5_json = json.dumps(lv5_entries, ensure_ascii=False, separators=(",", ":"))
        lv4_json = (
            None
            if lv4_scores is None
            else json.dumps(lv4_scores, ensure_ascii=False, separators=(",", ":"))
        )
        holder_uid = (
            None
            if (lv4_scores is None or lv4_rank7_uid is None)
            else (str(lv4_rank7_uid).strip() or None)
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vip_company_snapshots (company_id, lv5_json, lv4_json, lv4_rank7_uid, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(company_id) DO UPDATE SET
                    lv5_json = excluded.lv5_json,
                    lv4_json = excluded.lv4_json,
                    lv4_rank7_uid = excluded.lv4_rank7_uid,
                    updated_at = excluded.updated_at
                """,
                (cid, lv5_json, lv4_json, holder_uid, now),
            )

    # ---------- 通知送達紀錄（每筆事件 × 每個頻道獨立追蹤） ----------
    def get_delivered_channel_ids(self, event_key: str) -> set[int]:
        """取得指定事件已完成（delivered）或永久失效（permanent）的頻道 ID 集合。"""
        if not event_key:
            return set()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id FROM notification_deliveries
                WHERE event_key = ? AND status IN ('delivered', 'permanent')
                """,
                (event_key,),
            ).fetchall()
        return {int(r["channel_id"]) for r in rows}

    def has_pending_delivery(self, event_key: str) -> bool:
        """檢查指定事件是否仍有暫時失敗待補發（pending）的頻道。"""
        if not event_key:
            return False
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT 1 FROM notification_deliveries
                WHERE event_key = ? AND status = 'pending'
                LIMIT 1
                """,
                (event_key,),
            ).fetchone()
        return row is not None

    def mark_notification_delivery(
        self,
        event_key: str,
        channel_id: int,
        status: str = "delivered",
        payload_json: str | None = None,
        retry_delay_sec: float | None = None,
        max_retries: int = 10,
    ) -> str:
        """記錄單一事件對單一頻道的送達狀態（delivered / pending / permanent / dead_letter）。
        - pending：持久化 payload_json、保留首次 updated_at、遞增 retry_count 並以指數退避設定 next_retry_at；
          超過 max_retries 自動轉為 dead_letter 並清空 payload。
        - delivered / permanent / dead_letter：立即清空 payload_json 與 next_retry_at。
        """
        if not event_key:
            return status
        now = time.time()
        ch_id = int(channel_id)
        with self._connect() as conn:
            if status == "pending":
                existing = conn.execute(
                    """
                    SELECT status, updated_at, retry_count, payload_json
                    FROM notification_deliveries
                    WHERE event_key = ? AND channel_id = ?
                    """,
                    (event_key, ch_id),
                ).fetchone()
                if existing and existing["status"] in ("pending", "sending"):
                    new_retry = int(existing["retry_count"] or 0) + 1
                    orig_ts = float(existing["updated_at"] or now)
                    kept_payload = payload_json if payload_json else str(existing["payload_json"] or "")
                    if new_retry >= max(1, int(max_retries)):
                        conn.execute(
                            """
                            UPDATE notification_deliveries
                            SET status = 'dead_letter', updated_at = ?, payload_json = '', retry_count = ?, next_retry_at = 0
                            WHERE event_key = ? AND channel_id = ?
                            """,
                            (now, new_retry, event_key, ch_id),
                        )
                        return "dead_letter"
                    delay = (
                        float(retry_delay_sec)
                        if retry_delay_sec is not None
                        else min(1800.0, 60.0 * (2 ** min(new_retry - 1, 5)))
                    )
                    conn.execute(
                        """
                        UPDATE notification_deliveries
                        SET status = 'pending', updated_at = ?, payload_json = ?, retry_count = ?, next_retry_at = ?
                        WHERE event_key = ? AND channel_id = ?
                        """,
                        (orig_ts, kept_payload, new_retry, now + max(0.0, delay), event_key, ch_id),
                    )
                    return "pending"

                delay = float(retry_delay_sec) if retry_delay_sec is not None else 60.0
                conn.execute(
                    """
                    INSERT INTO notification_deliveries (
                        event_key, channel_id, status, updated_at, payload_json, retry_count, next_retry_at
                    )
                    VALUES (?, ?, 'pending', ?, ?, 1, ?)
                    ON CONFLICT(event_key, channel_id) DO UPDATE SET
                        status = 'pending',
                        updated_at = excluded.updated_at,
                        payload_json = excluded.payload_json,
                        retry_count = 1,
                        next_retry_at = excluded.next_retry_at
                    """,
                    (event_key, ch_id, now, payload_json or "", now + max(0.0, delay)),
                )
                return "pending"

            conn.execute(
                """
                INSERT INTO notification_deliveries (
                    event_key, channel_id, status, updated_at, payload_json, retry_count, next_retry_at
                )
                VALUES (?, ?, ?, ?, '', 0, 0)
                ON CONFLICT(event_key, channel_id) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    payload_json = '',
                    next_retry_at = 0
                """,
                (event_key, ch_id, status, now),
            )
            return status

    def list_pending_delivery_event_keys(
        self,
        max_age_sec: int = 6 * 3600,
        limit: int = 20,
    ) -> list[str]:
        """列出視窗內仍有暫時失敗待補發（pending）的事件鍵（由最早到期排序）。"""
        cutoff = time.time() - max(60, int(max_age_sec))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT event_key, MIN(next_retry_at) AS due_ts
                FROM notification_deliveries
                WHERE status = 'pending' AND updated_at >= ?
                GROUP BY event_key
                ORDER BY due_ts ASC
                LIMIT ?
                """,
                (cutoff, int(limit)),
            ).fetchall()
        return [str(r["event_key"]) for r in rows]

    def list_due_pending_deliveries(
        self,
        max_age_sec: int = 6 * 3600,
        limit: int = 20,
    ) -> list[dict[str, object]]:
        """取出已達 next_retry_at 且尚未過期的待補發通知（含持久化 payload_json），避免舊事件阻塞新事件。"""
        now = time.time()
        cutoff = now - max(60, int(max_age_sec))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT event_key, channel_id, payload_json, retry_count, updated_at, next_retry_at
                FROM notification_deliveries
                WHERE status = 'pending'
                  AND updated_at >= ?
                  AND next_retry_at <= ?
                ORDER BY next_retry_at ASC, updated_at ASC
                LIMIT ?
                """,
                (cutoff, now, int(limit)),
            ).fetchall()
        return [
            {
                "event_key": str(r["event_key"]),
                "channel_id": int(r["channel_id"]),
                "payload_json": str(r["payload_json"] or ""),
                "retry_count": int(r["retry_count"] or 0),
                "updated_at": float(r["updated_at"] or 0.0),
                "next_retry_at": float(r["next_retry_at"] or 0.0),
            }
            for r in rows
        ]

    def recover_expired_sending_deliveries(self) -> int:
        """將租約已過期（next_retry_at <= now）的 sending 紀錄恢復為 pending，防止程序崩潰造成卡死。"""
        now = time.time()
        with self._connect() as conn:
            return conn.execute(
                """
                UPDATE notification_deliveries
                SET status = 'pending', next_retry_at = ?
                WHERE status = 'sending' AND next_retry_at <= ?
                """,
                (now, now),
            ).rowcount

    def claim_pending_delivery(
        self,
        event_key: str,
        channel_id: int,
        *,
        lease_sec: float = 60.0,
    ) -> dict[str, object] | None:
        """原子認領單筆 pending 通知並標記為 sending（附帶租約到期時間），避免重複發送。"""
        now = time.time()
        ch_id = int(channel_id)
        lease_until = now + max(5.0, float(lease_sec))
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE notification_deliveries
                SET status = 'sending', next_retry_at = ?
                WHERE event_key = ? AND channel_id = ? AND status = 'pending'
                """,
                (lease_until, event_key, ch_id),
            )
            if cur.rowcount <= 0:
                return None
            row = conn.execute(
                """
                SELECT event_key, channel_id, payload_json, retry_count, updated_at, next_retry_at
                FROM notification_deliveries
                WHERE event_key = ? AND channel_id = ?
                """,
                (event_key, ch_id),
            ).fetchone()
            if not row:
                return None
            return {
                "event_key": str(row["event_key"]),
                "channel_id": int(row["channel_id"]),
                "payload_json": str(row["payload_json"] or ""),
                "retry_count": int(row["retry_count"] or 0),
                "updated_at": float(row["updated_at"] or 0.0),
                "next_retry_at": float(row["next_retry_at"] or 0.0),
            }

    def release_sending_delivery_without_penalty(
        self,
        event_key: str,
        channel_id: int,
        *,
        retry_delay_sec: float = 30.0,
    ) -> bool:
        """因資料庫暫時錯誤釋放已認領的 sending 通知回 pending，不遞增 retry_count、不清空 payload、不轉 dead_letter。"""
        now = time.time()
        next_retry = now + max(1.0, float(retry_delay_sec))
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE notification_deliveries
                SET status = 'pending', next_retry_at = ?
                WHERE event_key = ? AND channel_id = ? AND status = 'sending'
                """,
                (next_retry, event_key, int(channel_id)),
            )
            return cur.rowcount > 0

    def delete_pending_delivery(self, event_key: str, channel_id: int) -> bool:
        """刪除尚未送達（pending 或 sending）的通知佇列紀錄。"""
        with self._connect() as conn:
            cur = conn.execute(
                """
                DELETE FROM notification_deliveries
                WHERE event_key = ? AND channel_id = ? AND status IN ('pending', 'sending')
                """,
                (event_key, int(channel_id)),
            )
            return cur.rowcount > 0

    def filter_active_recipients_for_event(
        self,
        event_key: str,
        channel_id: int,
        candidate_user_ids: list[int],
    ) -> list[int]:
        """發送前即時依 SQLite 訂閱表複查仍有效的收件人，避免退訂與通知發送之間的競態漏網。"""
        if not candidate_user_ids:
            return []
        uniq = list(dict.fromkeys(int(u) for u in candidate_user_ids if int(u) > 0))
        if not uniq:
            return []
        ch_id = int(channel_id)
        parts = event_key.split(":")
        active_set: set[int] | None = None
        with self._connect() as conn:
            if event_key.startswith("price:") and len(parts) >= 2:
                cid = parts[1]
                rows = conn.execute(
                    "SELECT user_id FROM price_alerts WHERE channel_id = ? AND company_id = ?",
                    (ch_id, cid),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("target:") and len(parts) >= 2 and parts[1].isdigit():
                alert_id = int(parts[1])
                rows = conn.execute(
                    "SELECT user_id FROM target_price_alerts WHERE id = ? AND channel_id = ?",
                    (alert_id, ch_id),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("order:") and len(parts) >= 2:
                cid = parts[1]
                rows = conn.execute(
                    "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ?",
                    (ch_id, cid),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("catchup_overflow:order:") and len(parts) >= 3:
                cid = parts[2]
                rows = conn.execute(
                    "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ?",
                    (ch_id, cid),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("trade:") and len(parts) >= 2:
                cid = parts[1]
                rows = conn.execute(
                    "SELECT user_id FROM trade_alerts WHERE channel_id = ? AND company_id = ?",
                    (ch_id, cid),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("catchup_overflow:trade:") and len(parts) >= 3:
                cid = parts[2]
                rows = conn.execute(
                    "SELECT user_id FROM trade_alerts WHERE channel_id = ? AND company_id = ?",
                    (ch_id, cid),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("foundation:"):
                rows = conn.execute(
                    "SELECT user_id FROM foundation_alerts WHERE channel_id = ?",
                    (ch_id,),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("foundation_invest:") and len(parts) >= 2:
                fid = parts[1]
                rows = conn.execute(
                    "SELECT user_id FROM foundation_invest_alerts WHERE channel_id = ? AND foundation_id = ?",
                    (ch_id, fid),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("market:") and len(parts) >= 2:
                ev_type = parts[1]
                rows = conn.execute(
                    "SELECT user_id FROM market_event_alerts WHERE channel_id = ? AND event_type = ?",
                    (ch_id, ev_type),
                ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("vip:") and len(parts) >= 3:
                sub_type = parts[1]
                cid = parts[2]
                if sub_type in ("level", "rank7") and len(parts) >= 4 and parts[3]:
                    target_acgn_uid = parts[3]
                    rows = conn.execute(
                        """
                        SELECT v.user_id
                        FROM vip_alerts v
                        INNER JOIN user_bindings b
                            ON b.discord_user_id = v.user_id
                           AND b.acgn_user_id = ?
                        WHERE v.channel_id = ?
                          AND (v.scope IN ('all_vip', 'all_holdings') OR (v.scope = 'company' AND v.company_id = ?))
                        """,
                        (target_acgn_uid, ch_id, cid),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT DISTINCT v.user_id
                        FROM vip_alerts v
                        LEFT JOIN user_bindings b
                            ON b.discord_user_id = v.user_id
                        WHERE v.channel_id = ?
                          AND (
                              (v.scope = 'company' AND v.company_id = ?)
                              OR (v.scope IN ('all_vip', 'all_holdings') AND b.discord_user_id IS NOT NULL)
                          )
                        """,
                        (ch_id, cid),
                    ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
        bl_ids = self.list_blacklisted_user_ids()
        if active_set is None:
            return [u for u in uniq if u not in bl_ids]
        # 舊資料若含 user_id = 0 表示全頻道訂閱，相容保留（仍排除黑名單）
        if 0 in active_set:
            return [u for u in uniq if u not in bl_ids]
        return [u for u in uniq if u in active_set and u not in bl_ids]

    def expire_stale_pending_deliveries(self, max_age_sec: int = 6 * 3600) -> int:
        """將超過補發視窗的過期 pending 紀錄轉為 dead_letter 並清空 payload，避免無限期重試。"""
        now = time.time()
        cutoff = now - max(60, int(max_age_sec))
        with self._connect() as conn:
            return conn.execute(
                """
                UPDATE notification_deliveries
                SET status = 'dead_letter', updated_at = ?, payload_json = '', next_retry_at = 0
                WHERE status = 'pending' AND updated_at < ?
                """,
                (now, cutoff),
            ).rowcount

    def record_order_source_link(
        self,
        *,
        event_key: str,
        source: str,
        company_id: str,
        order_type: str,
        user_id: str,
        unit_price: Any,
        amount: int,
        remain: int,
        created_ms: int,
        matched_event_key: str | None = None,
    ) -> None:
        """持久化單筆掛單來源紀錄，供重連補發時進行一次性 1 對 1 跨來源配對。"""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO order_source_links (
                    event_key, source, company_id, order_type, user_id,
                    unit_price, amount, remain, created_ms, matched_event_key, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_key) DO UPDATE SET
                    matched_event_key = COALESCE(order_source_links.matched_event_key, excluded.matched_event_key),
                    updated_at = excluded.updated_at
                """,
                (
                    str(event_key),
                    str(source),
                    str(company_id),
                    str(order_type),
                    str(user_id),
                    str(unit_price),
                    max(0, int(amount)),
                    max(0, int(remain)),
                    int(created_ms),
                    matched_event_key,
                    now,
                ),
            )

    def bind_order_source_pair(self, primary_event_key: str, partner_event_key: str) -> None:
        """將即時配對完成的兩個跨來源掛單事件標記為已消耗，避免後續補發重複配對。"""
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE order_source_links
                SET matched_event_key = COALESCE(matched_event_key, ?), updated_at = ?
                WHERE event_key = ?
                """,
                (str(partner_event_key), now, str(primary_event_key)),
            )
            conn.execute(
                """
                UPDATE order_source_links
                SET matched_event_key = COALESCE(matched_event_key, ?), updated_at = ?
                WHERE event_key = ?
                """,
                (str(primary_event_key), now, str(partner_event_key)),
            )

    def claim_cross_source_order_link(
        self,
        *,
        event_key: str,
        source: str,
        company_id: str,
        order_type: str,
        user_id: str,
        unit_price: Any,
        amount: int,
        remain: int,
        created_ms: int,
        window_ms: int = 15_000,
    ) -> str | None:
        """一次性 1 對 1 認領尚未配對的異來源掛單紀錄，回傳配對到的對方 event_key。"""
        now = time.time()
        ek = str(event_key)
        src = str(source)
        cid = str(company_id)
        otype = str(order_type)
        uid = str(user_id)
        price_str = str(unit_price)
        amt = max(0, int(amount))
        rem = max(0, int(remain))
        c_ms = int(created_ms)
        win = max(1000, int(window_ms))

        with self._connect() as conn:
            # 若此事件先前已綁定過配對對象，直接回傳該對象（保持冪等）
            existing = conn.execute(
                "SELECT matched_event_key FROM order_source_links WHERE event_key = ? AND matched_event_key IS NOT NULL",
                (ek,),
            ).fetchone()
            if existing and existing["matched_event_key"]:
                return str(existing["matched_event_key"])
            reverse = conn.execute(
                "SELECT event_key FROM order_source_links WHERE matched_event_key = ?",
                (ek,),
            ).fetchone()
            if reverse and reverse["event_key"]:
                return str(reverse["event_key"])

            rows = conn.execute(
                """
                SELECT event_key, source, amount, remain, created_ms
                FROM order_source_links
                WHERE company_id = ?
                  AND order_type = ?
                  AND user_id = ?
                  AND unit_price = ?
                  AND source != ?
                  AND matched_event_key IS NULL
                  AND ABS(created_ms - ?) <= ?
                ORDER BY ABS(created_ms - ?) ASC, updated_at ASC
                """,
                (cid, otype, uid, price_str, src, c_ms, win, c_ms),
            ).fetchall()

            chosen_key: str | None = None
            for row in rows:
                r_amt = int(row["amount"])
                r_rem = int(row["remain"])
                r_src = str(row["source"])
                exact_match = (rem == r_rem) or (amt > 0 and amt == r_amt)
                partial_fill_match = (
                    (src == "orders" and r_src == "log" and rem <= r_amt)
                    or (src == "log" and r_src == "orders" and r_rem <= amt)
                )
                if exact_match or partial_fill_match:
                    chosen_key = str(row["event_key"])
                    break

            if not chosen_key:
                return None

            cur = conn.execute(
                """
                UPDATE order_source_links
                SET matched_event_key = ?, updated_at = ?
                WHERE event_key = ? AND matched_event_key IS NULL
                """,
                (ek, now, chosen_key),
            )
            if cur.rowcount != 1:
                return None

            conn.execute(
                """
                INSERT INTO order_source_links (
                    event_key, source, company_id, order_type, user_id,
                    unit_price, amount, remain, created_ms, matched_event_key, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_key) DO UPDATE SET
                    matched_event_key = COALESCE(order_source_links.matched_event_key, excluded.matched_event_key),
                    updated_at = excluded.updated_at
                """,
                (ek, src, cid, otype, uid, price_str, amt, rem, c_ms, chosen_key, now),
            )
            return chosen_key

    def _prune_user_from_pending_deliveries_conn(
        self,
        conn: sqlite3.Connection,
        user_id: int,
        channel_id: int | None = None,
        *,
        event_prefixes: tuple[str, ...] | None = None,
        keep_event_fn: Any = None,
    ) -> int:
        """在既有 SQLite 交易中，同步從尚未送達的 pending 通知移除該使用者的 @mention；若已無有效收件人則取消該筆 pending。"""
        uid = int(user_id)
        updated_or_deleted = 0
        now = time.time()
        if channel_id is not None:
            rows = conn.execute(
                "SELECT event_key, channel_id, payload_json FROM notification_deliveries WHERE status IN ('pending', 'sending') AND channel_id = ?",
                (int(channel_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT event_key, channel_id, payload_json FROM notification_deliveries WHERE status IN ('pending', 'sending')"
            ).fetchall()

        for row in rows:
            ev_key = str(row["event_key"])
            ch_id = int(row["channel_id"])
            if event_prefixes and not ev_key.startswith(event_prefixes):
                continue
            if keep_event_fn is not None and keep_event_fn(ev_key, ch_id):
                continue
            raw_payload = str(row["payload_json"] or "")
            if not raw_payload:
                continue
            try:
                data = json.loads(raw_payload)
            except Exception:
                continue
            recips = data.get("recipient_user_ids")
            if not isinstance(recips, list):
                continue
            norm_recips = [int(x) for x in recips if str(x).isdigit()]
            if uid not in norm_recips:
                continue
            remaining = [x for x in norm_recips if x != uid]
            if not remaining:
                conn.execute(
                    "DELETE FROM notification_deliveries WHERE event_key = ? AND channel_id = ? AND status IN ('pending', 'sending')",
                    (ev_key, ch_id),
                )
                updated_or_deleted += 1
            else:
                data["recipient_user_ids"] = remaining
                mention_str = " ".join(f"<@{x}>" for x in remaining)
                base_content = data.get("content_without_mentions")
                if isinstance(base_content, str):
                    data["content"] = f"{base_content} {mention_str}".strip() if base_content else mention_str
                else:
                    old_content = str(data.get("content") or "")
                    cleaned = old_content.replace(f"<@{uid}>", "").strip()
                    data["content"] = " ".join(cleaned.split()) or mention_str
                new_payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
                conn.execute(
                    "UPDATE notification_deliveries SET payload_json = ?, updated_at = ? WHERE event_key = ? AND channel_id = ? AND status IN ('pending', 'sending')",
                    (new_payload, now, ev_key, ch_id),
                )
                updated_or_deleted += 1
        return updated_or_deleted

    def prune_user_from_pending_deliveries(
        self,
        user_id: int,
        channel_id: int | None = None,
        *,
        event_prefixes: tuple[str, ...] | None = None,
    ) -> int:
        """退訂或加入黑名單時，同步從尚未送達的 pending 通知移除該使用者的 @mention；若已無有效收件人則取消該筆 pending。"""
        with self._connect() as conn:
            return self._prune_user_from_pending_deliveries_conn(
                conn,
                user_id,
                channel_id=channel_id,
                event_prefixes=event_prefixes,
            )

    def prune_old_notification_deliveries(self, max_age_sec: int = 7 * 86400) -> int:
        """清理超過指定天數的舊通知送達紀錄與跨來源掛單配對紀錄。"""
        cutoff = time.time() - max(60, int(max_age_sec))
        with self._connect() as conn:
            deliv = conn.execute(
                "DELETE FROM notification_deliveries WHERE updated_at < ?",
                (cutoff,),
            ).rowcount
            conn.execute(
                "DELETE FROM order_source_links WHERE updated_at < ?",
                (cutoff,),
            )
            return deliv

    # ---------- 資料庫索引與維護優化（限 Bot 擁有者 /db_optimize） ----------
    def _ensure_indexes(self, conn: sqlite3.Connection) -> int:
        index_ddls = [
            "CREATE INDEX IF NOT EXISTS idx_saved_users_name ON saved_users(name COLLATE NOCASE)",
            "CREATE INDEX IF NOT EXISTS idx_saved_users_rank ON saved_users(rank_pos)",
            "CREATE INDEX IF NOT EXISTS idx_target_company_trig ON target_price_alerts(company_id, triggered)",
            "CREATE INDEX IF NOT EXISTS idx_target_channel_user ON target_price_alerts(channel_id, user_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_user_bindings_acgn_user_id ON user_bindings(acgn_user_id)",
            "CREATE INDEX IF NOT EXISTS idx_user_roster_prefs_owner_pin ON user_roster_prefs(discord_user_id, pinned DESC)",
            "CREATE INDEX IF NOT EXISTS idx_notification_deliveries_updated ON notification_deliveries(updated_at)",
            "CREATE INDEX IF NOT EXISTS idx_notification_deliveries_pending_due ON notification_deliveries(status, next_retry_at)",
            "CREATE INDEX IF NOT EXISTS idx_order_source_links_lookup ON order_source_links(company_id, order_type, user_id, unit_price, matched_event_key, created_ms)",
            "CREATE INDEX IF NOT EXISTS idx_foundation_invest_fid ON foundation_invest_alerts(foundation_id)",
            "CREATE INDEX IF NOT EXISTS idx_foundation_invest_ch_user ON foundation_invest_alerts(channel_id, user_id)",
            "CREATE INDEX IF NOT EXISTS idx_company_daily_prices_day ON company_daily_prices(day_ms)",
        ]
        for ddl in index_ddls:
            conn.execute(ddl)
        return len(index_ddls)

    def list_all_subscribed_channel_ids(self) -> set[int]:
        tables = (
            "scheduled_subs",
            "price_alerts",
            "target_price_alerts",
            "order_alerts",
            "trade_alerts",
            "foundation_alerts",
            "foundation_invest_alerts",
            "market_event_alerts",
            "vip_alerts",
        )
        ch_ids: set[int] = set()
        with self._connect() as conn:
            for tbl in tables:
                rows = conn.execute(f"SELECT DISTINCT channel_id FROM {tbl}").fetchall()
                for r in rows:
                    ch_ids.add(int(r["channel_id"]))
        return ch_ids

    def optimize_database(
        self,
        dead_channel_ids: set[int] | None = None,
        dry_run: bool = False,
        max_seen_ids: int = 200,
    ) -> dict[str, object]:
        """
        執行資料庫健康檢查、過期／無效資料清理、索引補齊、ANALYZE 與 VACUUM 壓縮。
        支援 dry_run=True 僅預覽可清理筆數而不寫入資料庫。
        """
        t0 = time.perf_counter()
        db_file = Path(self.db_path)
        size_before = db_file.stat().st_size if db_file.exists() else 0

        deprecated_meta_keys = (
            "interval_round_watch_min",
            "interval_price_watch_sec",
            "interval_order_watch_sec",
            "interval_foundation_watch_sec",
        )
        sub_tables = (
            "scheduled_subs",
            "price_alerts",
            "target_price_alerts",
            "order_alerts",
            "trade_alerts",
            "foundation_alerts",
            "foundation_invest_alerts",
            "market_event_alerts",
            "vip_alerts",
        )
        dead_chs = sorted(dead_channel_ids or set())

        deleted_triggered_targets = 0
        deleted_deprecated_meta = 0
        deleted_stale_foundations = 0
        trimmed_seen_rows = 0
        deleted_dead_channel_subs = 0
        deleted_orphan_roster_prefs = 0
        deleted_old_deliveries = 0
        deleted_old_order_links = 0
        deleted_old_daily_prices = 0
        indexes_ensured = 0
        integrity = "ok"
        freelist_before = 0
        freelist_after = 0

        with self._connect() as conn:
            chk_row = conn.execute("PRAGMA quick_check").fetchone()
            integrity = str(chk_row[0]) if chk_row else "unknown"
            fl_row = conn.execute("PRAGMA freelist_count").fetchone()
            freelist_before = int(fl_row[0]) if fl_row else 0

            # 1) 已觸發的一次性目標價
            deleted_triggered_targets = int(
                conn.execute(
                    "SELECT COUNT(*) FROM target_price_alerts WHERE one_shot = 1 AND triggered = 1"
                ).fetchone()[0]
            )
            if not dry_run and deleted_triggered_targets > 0:
                conn.execute("DELETE FROM target_price_alerts WHERE one_shot = 1 AND triggered = 1")

            # 2) 舊版已棄用的 bot_meta 鍵
            qmarks = ",".join("?" for _ in deprecated_meta_keys)
            deleted_deprecated_meta = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM bot_meta WHERE key IN ({qmarks})",
                    deprecated_meta_keys,
                ).fetchone()[0]
            )
            if not dry_run and deleted_deprecated_meta > 0:
                conn.execute(f"DELETE FROM bot_meta WHERE key IN ({qmarks})", deprecated_meta_keys)

            # 3) 清理超過 24 小時未結算的過期 tracked_foundations（仍有投資追蹤訂閱者一律保留；查詢失敗時採 fail-closed）
            tf_row = conn.execute("SELECT value FROM bot_meta WHERE key = 'tracked_foundations'").fetchone()
            if tf_row and tf_row["value"]:
                protected_fids: set[str] | None = None
                try:
                    protected_fids = {
                        str(r["foundation_id"])
                        for r in conn.execute(
                            "SELECT DISTINCT foundation_id FROM foundation_invest_alerts"
                        ).fetchall()
                        if r["foundation_id"]
                    }
                except Exception:
                    protected_fids = None
                if protected_fids is not None:
                    try:
                        tracked = json.loads(tf_row["value"])
                        if isinstance(tracked, dict):
                            now_ts = time.time()
                            kept = {
                                k: v
                                for k, v in tracked.items()
                                if str(k) in protected_fids
                                or (
                                    isinstance(v, dict)
                                    and int(v.get("end_ts") or 0) > 0
                                    and (now_ts - int(v.get("end_ts") or 0)) <= 86400
                                )
                            }
                            deleted_stale_foundations = len(tracked) - len(kept)
                            if not dry_run and deleted_stale_foundations > 0:
                                conn.execute(
                                    "UPDATE bot_meta SET value = ? WHERE key = 'tracked_foundations'",
                                    (json.dumps(kept, ensure_ascii=False),),
                                )
                    except Exception:
                        pass

            # 4) 修剪過長的 seen_order_ids / seen_foundation_ids
            for tbl, col, pk_cols in (
                ("order_alerts", "seen_order_ids", ("channel_id", "user_id", "company_id")),
                ("foundation_alerts", "seen_foundation_ids", ("channel_id", "user_id")),
            ):
                pk_sql = ", ".join(pk_cols)
                rows = conn.execute(f"SELECT {pk_sql}, {col} FROM {tbl}").fetchall()
                for r in rows:
                    try:
                        ids = json.loads(r[col] or "[]")
                    except Exception:
                        ids = []
                    if isinstance(ids, list) and len(ids) > max_seen_ids:
                        trimmed_seen_rows += 1
                        if not dry_run:
                            trimmed_json = json.dumps(ids[-max_seen_ids:], ensure_ascii=False)
                            where_sql = " AND ".join(f"{c} = ?" for c in pk_cols)
                            params = [trimmed_json] + [r[c] for c in pk_cols]
                            conn.execute(f"UPDATE {tbl} SET {col} = ? WHERE {where_sql}", params)

            # 5) 清理已失效頻道的幽靈訂閱
            if dead_chs:
                ch_qmarks = ",".join("?" for _ in dead_chs)
                for tbl in sub_tables:
                    cnt = int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM {tbl} WHERE channel_id IN ({ch_qmarks})",
                            dead_chs,
                        ).fetchone()[0]
                    )
                    deleted_dead_channel_subs += cnt
                    if not dry_run and cnt > 0:
                        conn.execute(
                            f"DELETE FROM {tbl} WHERE channel_id IN ({ch_qmarks})",
                            dead_chs,
                        )

            # 6) 清理無效或已不存在於公開名冊的個人名冊孤兒紀錄
            orphan_pref_where = (
                "(pinned = 0 AND TRIM(COALESCE(alias, '')) = '') "
                "OR user_id NOT IN (SELECT user_id FROM saved_users)"
            )
            deleted_orphan_roster_prefs = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM user_roster_prefs WHERE {orphan_pref_where}"
                ).fetchone()[0]
            )
            if not dry_run and deleted_orphan_roster_prefs > 0:
                conn.execute(f"DELETE FROM user_roster_prefs WHERE {orphan_pref_where}")

            # 7) 清理超過 7 天的舊通知送達與跨來源掛單關聯紀錄，以及超過 180 天的本機每日股價歷史
            delivery_cutoff = time.time() - 7 * 86400
            deleted_old_deliveries = int(
                conn.execute(
                    "SELECT COUNT(*) FROM notification_deliveries WHERE updated_at < ?",
                    (delivery_cutoff,),
                ).fetchone()[0]
            )
            if not dry_run and deleted_old_deliveries > 0:
                conn.execute(
                    "DELETE FROM notification_deliveries WHERE updated_at < ?",
                    (delivery_cutoff,),
                )
            deleted_old_order_links = int(
                conn.execute(
                    "SELECT COUNT(*) FROM order_source_links WHERE updated_at < ?",
                    (delivery_cutoff,),
                ).fetchone()[0]
            )
            if not dry_run and deleted_old_order_links > 0:
                conn.execute(
                    "DELETE FROM order_source_links WHERE updated_at < ?",
                    (delivery_cutoff,),
                )
            price_cutoff_ms = int((time.time() - 180 * 86400) * 1000)
            deleted_old_daily_prices = int(
                conn.execute(
                    "SELECT COUNT(*) FROM company_daily_prices WHERE day_ms < ?",
                    (price_cutoff_ms,),
                ).fetchone()[0]
            )
            if not dry_run and deleted_old_daily_prices > 0:
                conn.execute(
                    "DELETE FROM company_daily_prices WHERE day_ms < ?",
                    (price_cutoff_ms,),
                )

            if not dry_run:
                indexes_ensured = self._ensure_indexes(conn)

        # 7) 獨立 autocommit 連線執行 ANALYZE / PRAGMA optimize / VACUUM（避免交易內執行 VACUUM 報錯）
        if not dry_run:
            vconn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
            try:
                vconn.execute("ANALYZE")
                vconn.execute("PRAGMA optimize")
                vconn.execute("VACUUM")
                try:
                    vconn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.DatabaseError:
                    pass
                fl2 = vconn.execute("PRAGMA freelist_count").fetchone()
                freelist_after = int(fl2[0]) if fl2 else 0
            finally:
                vconn.close()
        else:
            freelist_after = freelist_before

        size_after = db_file.stat().st_size if db_file.exists() else 0
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        return {
            "dry_run": dry_run,
            "integrity": integrity,
            "size_before_kb": size_before / 1024.0,
            "size_after_kb": size_after / 1024.0,
            "freelist_before": freelist_before,
            "freelist_after": freelist_after,
            "deleted_triggered_targets": deleted_triggered_targets,
            "deleted_deprecated_meta": deleted_deprecated_meta,
            "deleted_stale_foundations": deleted_stale_foundations,
            "trimmed_seen_rows": trimmed_seen_rows,
            "deleted_dead_channel_subs": deleted_dead_channel_subs,
            "deleted_orphan_roster_prefs": deleted_orphan_roster_prefs,
            "deleted_old_deliveries": deleted_old_deliveries,
            "deleted_old_order_links": deleted_old_order_links,
            "deleted_old_daily_prices": deleted_old_daily_prices,
            "dead_channels_count": len(dead_chs),
            "indexes_ensured": indexes_ensured,
            "elapsed_ms": elapsed_ms,
        }

    # ---------- Bot 黑名單（跨伺服器全域封鎖） ----------
    def add_blacklisted_user(
        self,
        user_id: int,
        reason: str = "",
        added_by: int = 0,
    ) -> bool:
        """將 Discord User ID 加入全域黑名單；新加入回傳 True，已存在並更新備註回傳 False。"""
        uid = int(user_id)
        clean_reason = (reason or "").strip()[:200]
        now = time.time()
        with self._connect() as conn:
            existed = (
                conn.execute(
                    "SELECT 1 FROM blacklisted_users WHERE user_id = ?",
                    (uid,),
                ).fetchone()
                is not None
            )
            conn.execute(
                """
                INSERT INTO blacklisted_users (user_id, reason, added_by, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    reason = excluded.reason,
                    added_by = excluded.added_by,
                    created_at = excluded.created_at
                """,
                (uid, clean_reason, int(added_by), now),
            )
        return not existed

    def remove_blacklisted_user(self, user_id: int) -> bool:
        """將指定 Discord User ID 移出全域黑名單，若有移除回傳 True。"""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM blacklisted_users WHERE user_id = ?",
                (int(user_id),),
            )
        return cur.rowcount > 0

    def get_blacklisted_user(self, user_id: int) -> BlacklistedUser | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT user_id, reason, added_by, created_at
                FROM blacklisted_users
                WHERE user_id = ?
                """,
                (int(user_id),),
            ).fetchone()
        if not row:
            return None
        return BlacklistedUser(
            user_id=int(row["user_id"]),
            reason=str(row["reason"]),
            added_by=int(row["added_by"]),
            created_at=float(row["created_at"]),
        )

    def list_blacklisted_users(self) -> list[BlacklistedUser]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT user_id, reason, added_by, created_at
                FROM blacklisted_users
                ORDER BY created_at DESC, user_id ASC
                """
            ).fetchall()
        return [
            BlacklistedUser(
                user_id=int(r["user_id"]),
                reason=str(r["reason"]),
                added_by=int(r["added_by"]),
                created_at=float(r["created_at"]),
            )
            for r in rows
        ]

    def list_blacklisted_user_ids(self) -> set[int]:
        with self._connect() as conn:
            rows = conn.execute("SELECT user_id FROM blacklisted_users").fetchall()
        return {int(r["user_id"]) for r in rows}

    def remove_all_user_subscriptions(self, user_id: int) -> int:
        """跨所有伺服器與頻道清除指定使用者的全部推播訂閱，回傳總清除筆數。"""
        uid = int(user_id)
        sub_tables = (
            "scheduled_subs",
            "price_alerts",
            "target_price_alerts",
            "order_alerts",
            "trade_alerts",
            "foundation_alerts",
            "foundation_invest_alerts",
            "market_event_alerts",
            "vip_alerts",
        )
        total = 0
        with self._connect() as conn:
            for tbl in sub_tables:
                cur = conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (uid,))
                total += int(cur.rowcount or 0)
            self._prune_user_from_pending_deliveries_conn(conn, uid)
            bind_row = conn.execute(
                "SELECT acgn_user_id FROM user_bindings WHERE discord_user_id = ?",
                (uid,),
            ).fetchone()
            if bind_row and bind_row["acgn_user_id"]:
                self._cleanup_vip_user_snapshot_if_unmonitored_conn(
                    conn, str(bind_row["acgn_user_id"])
                )
        return total