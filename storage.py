"""
SQLite 持久化儲存模組（SubscriptionStore）。

管理以下資料表與換賽季自動清理邏輯：
- 推播與追蹤訂閱：scheduled_subs（定時推播）、price_alerts（股價變動）、target_price_alerts（指定價位）、
                  order_alerts（新掛單）、trade_alerts（即時成交）、foundation_alerts（新創計畫）
- 使用者與名冊  ：user_bindings（Discord ↔ ACGN 帳號綁定）、saved_users（玩家選單名冊與身分徽章快取）
- 系統運作狀態  ：bot_meta（賽季 ID 與起訖時間、待結算新創排程、排程週期設定、公司選單與博物館更新時間快取）
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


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


@dataclass
class TradeAlertSub:
    channel_id: int
    user_id: int
    company_id: str
    company_name: str
    min_total: int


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


class SubscriptionStore:
    def __init__(self, db_path: str | Path = "acgn_bot.db") -> None:
        self.db_path = str(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _table_columns(self, conn: sqlite3.Connection, table: str) -> set[str]:
        return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}

    def _init_db(self) -> None:
        with self._connect() as conn:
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
                    alias TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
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
                CREATE TABLE IF NOT EXISTS bot_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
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

    def cleanup_for_new_round(self) -> dict[str, int]:
        """
        新賽季自動清理：
        - 清空 scheduled_subs、price_alerts、target_price_alerts
        - 保留 user_bindings（帳號綁定）
        - 保留 saved_users 中已釘選（pinned=1）、有自訂別稱（alias!=''）或已綁定帳號的紀錄，
          僅清除其過期排行榜名次/財富，其餘一般名冊紀錄全數刪除。
        """
        with self._connect() as conn:
            del_sched = conn.execute("DELETE FROM scheduled_subs").rowcount
            del_price = conn.execute("DELETE FROM price_alerts").rowcount
            del_target = conn.execute("DELETE FROM target_price_alerts").rowcount
            del_orders = conn.execute("DELETE FROM order_alerts").rowcount
            del_trades = conn.execute("DELETE FROM trade_alerts").rowcount
            del_users = conn.execute(
                """
                DELETE FROM saved_users
                WHERE pinned = 0
                  AND TRIM(COALESCE(alias, '')) = ''
                  AND user_id NOT IN (SELECT acgn_user_id FROM user_bindings)
                """
            ).rowcount
            conn.execute("UPDATE saved_users SET rank_pos = NULL, rank_wealth = 0")
            conn.execute("UPDATE foundation_alerts SET seen_foundation_ids = '[]'")

            kept_bindings = conn.execute("SELECT COUNT(*) AS c FROM user_bindings").fetchone()["c"]
            kept_users = conn.execute("SELECT COUNT(*) AS c FROM saved_users").fetchone()["c"]

        return {
            "deleted_scheduled": del_sched,
            "deleted_price_alerts": del_price,
            "deleted_target_alerts": del_target,
            "deleted_order_alerts": del_orders,
            "deleted_trade_alerts": del_trades,
            "deleted_users": del_users,
            "kept_bindings": int(kept_bindings),
            "kept_users": int(kept_users),
        }

    # ---------- Discord ↔ ACGN 帳號綁定 ----------
    def bind_account(
        self,
        discord_user_id: int,
        acgn_user_id: str,
        acgn_user_name: str,
    ) -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_bindings (discord_user_id, acgn_user_id, acgn_user_name, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(discord_user_id) DO UPDATE SET
                    acgn_user_id = excluded.acgn_user_id,
                    acgn_user_name = excluded.acgn_user_name,
                    updated_at = excluded.updated_at
                """,
                (int(discord_user_id), acgn_user_id, acgn_user_name, now),
            )

    def unbind_account(self, discord_user_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM user_bindings WHERE discord_user_id = ?",
                (int(discord_user_id),),
            )
            return cur.rowcount > 0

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

    # ---------- 玩家選單名冊 ----------
    def upsert_user(
        self,
        user_id: str,
        name: str,
        alias: str = "",
        pinned: bool = False,
        rank_pos: int | None = None,
        rank_wealth: int = 0,
        roles: list[str] | None = None,
    ) -> None:
        now = time.time()
        roles_json = json.dumps(list(roles), ensure_ascii=False) if roles is not None else None
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO saved_users (user_id, name, alias, pinned, rank_pos, rank_wealth, roles, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    name = excluded.name,
                    alias = CASE WHEN excluded.alias != '' THEN excluded.alias ELSE saved_users.alias END,
                    pinned = CASE WHEN excluded.pinned = 1 THEN 1 ELSE saved_users.pinned END,
                    rank_pos = COALESCE(excluded.rank_pos, saved_users.rank_pos),
                    rank_wealth = CASE WHEN excluded.rank_wealth > 0 THEN excluded.rank_wealth ELSE saved_users.rank_wealth END,
                    roles = CASE WHEN ? IS NOT NULL THEN ? ELSE saved_users.roles END,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    name,
                    alias.strip(),
                    1 if pinned else 0,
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
                INSERT INTO saved_users (user_id, name, alias, pinned, rank_pos, rank_wealth, updated_at)
                VALUES (?, ?, '', 0, ?, ?, ?)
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

    def remove_user(self, user_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM saved_users WHERE user_id = ?", (user_id,))
            return cur.rowcount > 0

    def search_users(self, query: str = "", limit: int = 25) -> list[SavedUser]:
        q = query.strip()
        order_clause = (
            "ORDER BY pinned DESC, "
            "CASE WHEN rank_pos IS NULL THEN 1 ELSE 0 END ASC, "
            "rank_pos ASC, updated_at DESC"
        )
        with self._connect() as conn:
            if q:
                like = f"%{q}%"
                rows = conn.execute(
                    f"""
                    SELECT user_id, name, alias, pinned, rank_pos, rank_wealth, roles, updated_at
                    FROM saved_users
                    WHERE name LIKE ? OR alias LIKE ? OR user_id LIKE ?
                    {order_clause}
                    LIMIT ?
                    """,
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT user_id, name, alias, pinned, rank_pos, rank_wealth, roles, updated_at
                    FROM saved_users
                    {order_clause}
                    LIMIT ?
                    """,
                    (limit,),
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
            return cur.rowcount > 0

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
            return cur.rowcount > 0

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
            return cur.rowcount > 0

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
            return cur.rowcount > 0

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
            return cur.rowcount > 0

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