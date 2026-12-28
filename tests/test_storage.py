"""
ACGN Stock Bot 核心資料庫單元測試（零外部依賴，可直接由 GitHub Actions CI 執行）。
執行方式：python -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path
import time
import unittest

from storage import SubQuotaExceededError, SubscriptionStore


class TestSubscriptionStore(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._td.name, "test.db")
        self.store = SubscriptionStore(self.db_path)

    def tearDown(self) -> None:
        self._td.cleanup()

    @staticmethod
    @contextlib.contextmanager
    def _open_db(path: str | Path):
        """開啟暫時 SQLite 連線，離開區塊時自動提交並確實 close()（避免 Windows WinError 32 與 ResourceWarning）。"""
        with contextlib.closing(sqlite3.connect(path)) as conn:
            with conn:
                yield conn

    def test_wal_and_unique_binding_index(self) -> None:
        with self._open_db(self.db_path) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(str(mode).lower(), "wal")
            idx_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_user_bindings_acgn_user_id'"
            ).fetchone()[0]
            self.assertIn("UNIQUE", idx_sql.upper())

    def test_one_to_one_account_binding_and_conflict(self) -> None:
        status, existing = self.store.bind_account(1001, "acgn_a", "PlayerA")
        self.assertEqual(status, "ok")
        self.assertIsNone(existing)

        # 同一 Discord 重複綁同一 ACGN
        status, existing = self.store.bind_account(1001, "acgn_a", "PlayerA")
        self.assertEqual(status, "already_bound_same")
        self.assertIsNotNone(existing)

        # 同一 Discord 嘗試改綁不同 ACGN
        status, existing = self.store.bind_account(1001, "acgn_b", "PlayerB")
        self.assertEqual(status, "already_bound_other")
        self.assertEqual(existing.acgn_user_id, "acgn_a")

        # 其他 Discord 嘗試搶綁同一個 ACGN
        status, existing = self.store.bind_account(2002, "acgn_a", "PlayerA")
        self.assertEqual(status, "acgn_taken")
        self.assertEqual(existing.discord_user_id, 1001)

        # 資料庫層 UNIQUE 約束應直接攔截重複插入
        with self._open_db(self.db_path) as conn:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO user_bindings (discord_user_id, acgn_user_id, acgn_user_name, updated_at) "
                    "VALUES (3003, 'acgn_a', 'PlayerA', 1.0)"
                )

    def test_legacy_duplicate_bindings_dedup_on_migration(self) -> None:
        legacy_db = os.path.join(self._td.name, "legacy_dup.db")
        with self._open_db(legacy_db) as conn:
            conn.execute(
                """
                CREATE TABLE user_bindings (
                    discord_user_id INTEGER PRIMARY KEY,
                    acgn_user_id TEXT NOT NULL,
                    acgn_user_name TEXT NOT NULL,
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute("CREATE INDEX idx_user_bindings_acgn_user_id ON user_bindings(acgn_user_id)")
            conn.execute("INSERT INTO user_bindings VALUES (1001, 'acgn_dup', 'OldOwner', 100.0)")
            conn.execute("INSERT INTO user_bindings VALUES (2002, 'acgn_dup', 'NewOwner', 200.0)")

        migrated = SubscriptionStore(legacy_db)
        self.assertIsNone(migrated.get_bound_account(1001))
        kept = migrated.get_bound_account(2002)
        self.assertIsNotNone(kept)
        self.assertEqual(kept.acgn_user_id, "acgn_dup")

    def test_per_discord_user_roster_prefs_isolation(self) -> None:
        self.store.upsert_user(user_id="u1", name="Alice", roles=["fscMember"])
        self.store.upsert_user(user_id="u2", name="Bob")
        self.store.set_user_roster_pref(1001, "u1", alias="大佬A", pinned=True)
        self.store.set_user_roster_pref(2002, "u2", alias="好友B", pinned=True)

        r1 = self.store.search_users("", limit=10, discord_user_id=1001)
        self.assertEqual(r1[0].user_id, "u1")
        self.assertTrue(r1[0].pinned)
        self.assertEqual(r1[0].alias, "大佬A")
        self.assertFalse(r1[1].pinned)
        self.assertEqual(r1[1].alias, "")

        # 彼此別稱互不可見
        self.assertEqual(self.store.search_users("好友B", limit=10, discord_user_id=1001), [])
        r2 = self.store.search_users("好友B", limit=10, discord_user_id=2002)
        self.assertEqual(len(r2), 1)
        self.assertEqual(r2[0].user_id, "u2")

        # 移除不影響另一位使用者
        self.assertTrue(self.store.remove_user_roster_pref(1001, "u1"))
        self.assertFalse(self.store.remove_user_roster_pref(1001, "u1"))
        r2_after = self.store.search_users("", limit=10, discord_user_id=2002)
        self.assertEqual(r2_after[0].user_id, "u2")
        self.assertTrue(r2_after[0].pinned)

    def test_cleanup_for_new_round_retention(self) -> None:
        self.store.upsert_user(user_id="u_bound", name="BoundUser", rank_pos=1, rank_wealth=9000)
        self.store.upsert_user(user_id="u_pinned", name="PinnedUser", rank_pos=2, rank_wealth=8000)
        self.store.upsert_user(user_id="u_plain", name="PlainUser", rank_pos=3, rank_wealth=7000)
        self.store.bind_account(1001, "u_bound", "BoundUser")
        self.store.set_user_roster_pref(2002, "u_pinned", alias="釘選", pinned=True)
        self.store.upsert_scheduled_sub(100, 1001, "c1", "Co1", 60)

        res = self.store.cleanup_for_new_round()
        self.assertEqual(res["deleted_scheduled"], 1)
        self.assertEqual(res["deleted_users"], 1)
        self.assertEqual(res["kept_users"], 2)
        self.assertEqual(res["affected_channels"], {100: {1001: {"scheduled": 1}}})

    def test_cleanup_for_new_round_collects_affected_channels_excluding_blacklist(self) -> None:
        self.store.upsert_scheduled_sub(100, 1001, "c1", "Co1", 60)
        self.store.upsert_price_alert(100, 1001, "c1", "Co1", 100, 100)
        self.store.add_target_price_alert(100, 1002, "c2", "Co2", "last", "above", 200)
        self.store.upsert_order_alert(100, 1002, "c2", "Co2", "both")
        self.store.upsert_trade_alert(200, 1003, "c3", "Co3", 0)
        self.store.upsert_vip_alert(200, 1003, "company", "c3", "Co3")
        self.store.upsert_foundation_invest_alert(200, 1003, "f1", "新創一", ["price"])
        # 黑名單使用者（不應出現在受影響通知清單中）
        self.store.add_blacklisted_user(9999, reason="spam", added_by=1)
        self.store.upsert_price_alert(100, 9999, "c9", "Co9", 50, 50)
        self.store.upsert_trade_alert(300, 9999, "c9", "Co9", 0)

        res = self.store.cleanup_for_new_round()
        self.assertEqual(res["deleted_price_alerts"], 2)
        self.assertEqual(res["deleted_trade_alerts"], 2)
        self.assertEqual(
            res["affected_channels"],
            {
                100: {
                    1001: {"scheduled": 1, "price": 1},
                    1002: {"target": 1, "order": 1},
                },
                200: {
                    1003: {"trade": 1, "vip": 1, "foundation_invest": 1},
                },
            },
        )

    def test_cleanup_for_new_round_persists_outbox_and_recovers_without_clobbering(self) -> None:
        self.store.add_blacklisted_user(9999, reason="blocked")
        self.store.upsert_scheduled_sub(201, 1001, "c1", "Co1", 60)
        self.store.upsert_price_alert(201, 1002, "c1", "Co1", 100, 100)
        self.store.upsert_trade_alert(201, 9999, "c1", "Co1")
        self.store.upsert_foundation_invest_alert(202, 1003, "f1", "Found1", ("price",))

        self.store.cleanup_for_new_round("r_old", "r_new", "2026-01-01 ～ 2026-04-01")
        outbox = self.store.get_pending_new_round_unsub_notice()
        self.assertIsNotNone(outbox)
        self.assertEqual(outbox["old_round_id"], "r_old")
        self.assertEqual(outbox["new_round_id"], "r_new")
        self.assertEqual(outbox["channels"]["201"]["user_ids"], [1001, 1002])
        self.assertEqual(outbox["channels"]["201"]["counts"], {"scheduled": 1, "price": 1})
        self.assertEqual(outbox["channels"]["202"]["user_ids"], [1003])
        self.assertEqual(outbox["channels"]["202"]["counts"], {"foundation_invest": 1})

        # 同賽季空表重跑不得覆蓋尚未送完的 outbox
        self.store.cleanup_for_new_round("r_old", "r_new", "2026-01-01 ～ 2026-04-01")
        self.assertEqual(set(self.store.get_pending_new_round_unsub_notice()["channels"].keys()), {"201", "202"})

        # 逐頻道標記完成後自動清除 outbox
        self.assertTrue(self.store.mark_new_round_unsub_channel_handled("r_new", 201))
        self.assertEqual(set(self.store.get_pending_new_round_unsub_notice()["channels"].keys()), {"202"})
        self.assertTrue(self.store.mark_new_round_unsub_channel_handled("r_new", 202))
        self.assertIsNone(self.store.get_pending_new_round_unsub_notice())

    def test_cleanup_for_new_round_preserves_multi_round_outbox_queue(self) -> None:
        # 第一賽季換季產生 201、202 兩個待發頻道，先完成 201 保留 202
        self.store.upsert_scheduled_sub(201, 1001, "c1", "Co1", 60)
        self.store.upsert_price_alert(202, 1002, "c2", "Co2", 100, 100)
        self.store.cleanup_for_new_round("r0", "r1", "P1")
        self.assertTrue(self.store.mark_new_round_unsub_channel_handled("r1", 201))

        # 第二賽季有新受影響頻道 203：不可覆蓋尚未完成的 r1 (202)
        self.store.upsert_trade_alert(203, 1003, "c3", "Co3")
        self.store.cleanup_for_new_round("r1", "r2", "P2")
        pending = self.store.list_pending_new_round_unsub_notices()
        self.assertEqual([item["new_round_id"] for item in pending], ["r1", "r2"])
        self.assertEqual(list(pending[0]["channels"].keys()), ["202"])
        self.assertEqual(list(pending[1]["channels"].keys()), ["203"])

        # 第三賽季無受影響訂閱者：仍不可刪除 r1 與 r2
        self.store.cleanup_for_new_round("r2", "r3", "P3")
        pending_after_empty = self.store.list_pending_new_round_unsub_notices()
        self.assertEqual([item["new_round_id"] for item in pending_after_empty], ["r1", "r2"])

        # 依序完成 r1 與 r2 後自動清空 outbox key
        self.assertTrue(self.store.mark_new_round_unsub_channel_handled("r1", 202))
        self.assertEqual([item["new_round_id"] for item in self.store.list_pending_new_round_unsub_notices()], ["r2"])
        self.assertTrue(self.store.mark_new_round_unsub_channel_handled("r2", 203))
        self.assertEqual(self.store.list_pending_new_round_unsub_notices(), [])
        self.assertIsNone(self.store.get_pending_new_round_unsub_notice())

    def test_cleanup_for_new_round_keeps_legacy_channel_wide_user_zero_and_unsub_deliveries(self) -> None:
        self.store.upsert_scheduled_sub(301, 0, "c1", "LegacyCo", 60)
        self.store.upsert_price_alert(302, 0, "c2", "MixedCo", 100, 100)
        self.store.upsert_price_alert(302, 1005, "c2", "MixedCo", 100, 100)
        self.store.mark_notification_delivery("new_round_unsub:r0", 301, "delivered")
        self.store.mark_notification_delivery("trade:c1:t1", 301, "delivered")

        res = self.store.cleanup_for_new_round("r0", "r1", "P1")
        self.assertEqual(res["affected_channels"][301], {0: {"scheduled": 1}})
        self.assertEqual(res["affected_channels"][302], {0: {"price": 1}, 1005: {"price": 1}})

        outbox = self.store.get_pending_new_round_unsub_notice()
        self.assertIsNotNone(outbox)
        self.assertEqual(outbox["channels"]["301"], {"user_ids": [], "counts": {"scheduled": 1}})
        self.assertEqual(outbox["channels"]["302"], {"user_ids": [1005], "counts": {"price": 2}})
        # 一般通知送達紀錄應清除，但換季通知送達紀錄應保留供去重／補發
        self.assertEqual(self.store.get_delivered_channel_ids("trade:c1:t1"), set())
        self.assertEqual(self.store.get_delivered_channel_ids("new_round_unsub:r0"), {301})

    def test_blacklist_and_remove_all_user_subscriptions(self) -> None:
        self.store.upsert_scheduled_sub(100, 5001, "c1", "Co1", 60)
        self.store.upsert_price_alert(100, 5001, "c1", "Co1", 100, 100)
        self.store.upsert_trade_alert(100, 5001, "c1", "Co1", min_total=1000)

        self.assertTrue(self.store.add_blacklisted_user(5001, reason="spam", added_by=9999))
        self.assertIsNotNone(self.store.get_blacklisted_user(5001))
        self.assertIn(5001, self.store.list_blacklisted_user_ids())
        removed_total = self.store.remove_all_user_subscriptions(5001)
        self.assertEqual(removed_total, 3)

        self.assertTrue(self.store.remove_blacklisted_user(5001))
        self.assertIsNone(self.store.get_blacklisted_user(5001))

    def test_optimize_database_dry_run_and_real_run(self) -> None:
        self.store.upsert_user(user_id="u1", name="Alice")
        self.store.set_user_roster_pref(1001, "u1", alias="有效", pinned=True)
        self.store.set_user_roster_pref(1002, "u_ghost", alias="孤兒", pinned=True)
        self.store.set_user_roster_pref(1003, "u1", alias="", pinned=False)

        with self._open_db(self.db_path) as conn:
            conn.execute(
                "INSERT INTO target_price_alerts (channel_id, user_id, company_id, company_name, price_field, direction, target_price, one_shot, triggered) "
                "VALUES (100, 1, 'c1', 'Co1', 'listPrice', 'gte', 100, 1, 1)"
            )
            conn.execute(
                "INSERT INTO bot_meta (key, value) VALUES ('interval_round_watch_min', '5')"
            )
            stale_tf = {"f1": {"end_ts": int(time.time()) - 90000}}
            conn.execute(
                "INSERT INTO bot_meta (key, value) VALUES ('tracked_foundations', ?)",
                (json.dumps(stale_tf),),
            )
            conn.execute(
                "INSERT INTO scheduled_subs (channel_id, user_id, company_id, company_name, interval_minutes) "
                "VALUES (999, 1, 'c1', 'Co1', 60)"
            )

        dry = self.store.optimize_database(dead_channel_ids={999}, dry_run=True)
        self.assertEqual(dry["integrity"], "ok")
        self.assertEqual(dry["deleted_triggered_targets"], 1)
        self.assertEqual(dry["deleted_deprecated_meta"], 1)
        self.assertEqual(dry["deleted_stale_foundations"], 1)
        self.assertEqual(dry["deleted_dead_channel_subs"], 1)
        self.assertEqual(dry["deleted_orphan_roster_prefs"], 2)

        real = self.store.optimize_database(dead_channel_ids={999}, dry_run=False)
        self.assertEqual(real["integrity"], "ok")
        self.assertEqual(real["deleted_orphan_roster_prefs"], 2)
        self.assertEqual(real["indexes_ensured"], 13)

        second = self.store.optimize_database(dead_channel_ids={999}, dry_run=False)
        self.assertEqual(second["deleted_triggered_targets"], 0)
        self.assertEqual(second["deleted_orphan_roster_prefs"], 0)



    def test_channel_guilds_persistence_and_cleanup(self):
        self.store.upsert_channel_guild(6101, 801)
        self.store.upsert_channel_guilds_batch([(6102, 801), (6201, 802), (0, 801), (6103, 0)])
        self.assertEqual(sorted(self.store.get_channel_ids_by_guild(801)), [6101, 6102])
        self.assertEqual(self.store.get_channel_ids_by_guild(802), [6201])

        # Updating an existing channel_id overwrites guild_id
        self.store.upsert_channel_guild(6102, 802)
        self.assertEqual(self.store.get_channel_ids_by_guild(801), [6101])
        self.assertEqual(sorted(self.store.get_channel_ids_by_guild(802)), [6102, 6201])

        # remove_channels_subscriptions cleans up channel_guilds entries too
        self.store.upsert_price_alert(6101, 10, "c1", "公司1", 50, 50)
        res = self.store.remove_channels_subscriptions([6101])
        self.assertEqual(res["total_subs"], 1)
        self.assertEqual(self.store.get_channel_ids_by_guild(801), [])
    def test_per_channel_notification_deliveries_and_prune(self) -> None:
        ev = "trade:c1:t_100"
        # 頻道 A 送達、頻道 B 暫時失敗（pending）、頻道 C 永久失效（permanent）
        self.store.mark_notification_delivery(ev, 1001, "delivered")
        self.store.mark_notification_delivery(ev, 1002, "pending")
        self.store.mark_notification_delivery(ev, 1003, "permanent")

        self.assertTrue(self.store.has_pending_delivery(ev))
        self.assertEqual(self.store.list_pending_delivery_event_keys(), [ev])
        done_chs = self.store.get_delivered_channel_ids(ev)
        self.assertEqual(done_chs, {1001, 1003})
        self.assertNotIn(1002, done_chs)

        # 頻道 B 補發成功後不再有 pending，且 A/C 皆已標記完成不重發
        self.store.mark_notification_delivery(ev, 1002, "delivered")
        self.assertFalse(self.store.has_pending_delivery(ev))
        self.assertEqual(self.store.list_pending_delivery_event_keys(), [])

        # 超過 6 小時的過期 pending 會自動過期清除
        stale_ts = time.time() - 7 * 3600
        with self._open_db(self.db_path) as conn:
            conn.execute(
                "INSERT INTO notification_deliveries (event_key, channel_id, status, updated_at) "
                "VALUES ('order:c1:o_stale', 1002, 'pending', ?)",
                (stale_ts,),
            )
        # 重複標記 pending 不應刷新原始 updated_at，確保 6 小時後能正確過期
        self.store.mark_notification_delivery("order:c1:o_stale", 1002, "pending")
        self.assertEqual(self.store.expire_stale_pending_deliveries(max_age_sec=6 * 3600), 1)
        self.assertFalse(self.store.has_pending_delivery("order:c1:o_stale"))
        self.assertEqual(self.store.get_delivered_channel_ids(ev), {1001, 1002, 1003})

        # 過期送達紀錄可透過 optimize_database 清理
        old_ts = time.time() - 10 * 86400
        with self._open_db(self.db_path) as conn:
            conn.execute(
                "INSERT INTO notification_deliveries (event_key, channel_id, status, updated_at) "
                "VALUES ('trade:c1:t_old', 1001, 'delivered', ?)",
                (old_ts,),
            )
        dry = self.store.optimize_database(dry_run=True)
        self.assertEqual(dry["deleted_old_deliveries"], 1)
        real = self.store.optimize_database(dry_run=False)
        self.assertEqual(real["deleted_old_deliveries"], 1)
        self.assertEqual(self.store.get_delivered_channel_ids(ev), {1001, 1002, 1003})


    def test_persisted_payload_queue_fairness_and_dead_letter(self) -> None:
        payload_old = json.dumps({"content": "old", "embed": {"title": "Old Alert"}})
        payload_new = json.dumps({"content": "new", "embed": {"title": "New Alert"}})

        # 寫入兩筆 pending（模擬跨重啟：重新建立 SubscriptionStore）
        self.store.mark_notification_delivery(
            "market:price_update:triggered:100:0", 1001, "pending",
            payload_json=payload_old, retry_delay_sec=0.0,
        )
        self.store.mark_notification_delivery(
            "price:c1:100:110", 1002, "pending",
            payload_json=payload_new, retry_delay_sec=0.0,
        )

        # 模擬 Bot 重啟重新開啟同一 SQLite 檔案
        restarted = SubscriptionStore(self.db_path)
        due = restarted.list_due_pending_deliveries(limit=10)
        self.assertEqual(len(due), 2)
        self.assertEqual(due[0]["payload_json"], payload_old)

        # 舊事件再次失敗 -> next_retry_at 往後退避（60s），不阻塞新事件
        st = restarted.mark_notification_delivery(
            "market:price_update:triggered:100:0", 1001, "pending",
            retry_delay_sec=120.0, max_retries=3,
        )
        self.assertEqual(st, "pending")
        due_after_backoff = restarted.list_due_pending_deliveries(limit=10)
        self.assertEqual([r["event_key"] for r in due_after_backoff], ["price:c1:100:110"])

        # 舊事件達重試上限（第 3 次）自動轉 dead_letter 並清空 payload
        st3 = restarted.mark_notification_delivery(
            "market:price_update:triggered:100:0", 1001, "pending",
            max_retries=3,
        )
        self.assertEqual(st3, "dead_letter")
        self.assertFalse(restarted.has_pending_delivery("market:price_update:triggered:100:0"))

        # 新事件送達後立即清空 payload_json
        restarted.mark_notification_delivery("price:c1:100:110", 1002, "delivered")
        with self._open_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT status, payload_json FROM notification_deliveries WHERE event_key='price:c1:100:110' AND channel_id=1002"
            ).fetchone()
            self.assertEqual(row, ("delivered", ""))


    def test_get_saved_user_name(self) -> None:
        self.store.upsert_user("u_alice", "愛麗絲")
        self.store.upsert_user("u_bob", "鮑伯")
        self.assertEqual(self.store.get_saved_user_name("u_alice"), "愛麗絲")
        self.assertIsNone(self.store.get_saved_user_name("u_missing"))
        self.assertIsNone(self.store.get_saved_user_name(""))
        self.assertEqual(
            self.store.get_saved_user_names(["u_alice", "u_missing", "u_bob", "u_alice", ""]),
            {"u_alice": "愛麗絲", "u_bob": "鮑伯"},
        )
        self.assertEqual(self.store.get_saved_user_names([]), {})
        counts = self.store.get_status_db_counts()
        self.assertEqual(counts["saved_users"], 2)
        self.assertEqual(counts["blacklisted_users"], 0)


    def test_bulk_upsert_discovered_users_preserves_rank(self) -> None:
        self.store.upsert_user("u_ranked", "OldRanked", rank_pos=3, rank_wealth=50000)
        inserted = self.store.bulk_upsert_discovered_users([
            {"userId": "u_ranked", "name": "NewRanked"},
            {"userId": "u_new", "name": "FreshPlayer"},
            {"userId": "", "name": "InvalidEmpty"},
            {"userId": "u_noname", "name": ""},
        ])
        self.assertEqual(inserted, 2)
        self.assertEqual(self.store.get_saved_user_name("u_ranked"), "NewRanked")
        self.assertEqual(self.store.get_saved_user_name("u_new"), "FreshPlayer")
        with self._open_db(self.db_path) as conn:
            row_ranked = conn.execute(
                "SELECT rank_pos, rank_wealth FROM saved_users WHERE user_id='u_ranked'"
            ).fetchone()
            row_new = conn.execute(
                "SELECT rank_pos, rank_wealth FROM saved_users WHERE user_id='u_new'"
            ).fetchone()
        self.assertEqual(row_ranked, (3, 50000))
        self.assertEqual(row_new, (None, 0))

        # nameFallback=True 不得覆蓋既有真實暱稱，但應可寫入尚無紀錄的新玩家
        inserted_fb = self.store.bulk_upsert_discovered_users([
            {"userId": "u_ranked", "name": "u_ranked", "nameFallback": True},
            {"userId": "u_fallback_only_1234", "name": "u_fallba", "nameFallback": True},
        ])
        self.assertEqual(inserted_fb, 2)
        self.assertEqual(self.store.get_saved_user_name("u_ranked"), "NewRanked")
        self.assertEqual(self.store.get_saved_user_name("u_fallback_only_1234"), "u_fallba")

    def test_vip_alerts_crud_snapshots_cleanup_and_lifecycle(self) -> None:
        # 1. 三種 scope（all_vip / all_holdings / company）建立、列表與重複覆寫
        self.store.upsert_vip_alert(1001, 501, "all_vip")
        self.store.upsert_vip_alert(1001, 501, "all_holdings")
        self.store.upsert_vip_alert(1001, 501, "company", "comp_a", "公司A")
        self.store.upsert_vip_alert(1001, 501, "company", "comp_a", "公司A改名")
        self.store.upsert_vip_alert(1002, 502, "company", "comp_b", "公司B")

        with self.assertRaises(ValueError):
            self.store.upsert_vip_alert(1001, 501, "company", "")
        with self.assertRaises(ValueError):
            self.store.upsert_vip_alert(1001, 501, "invalid_scope")

        ch1_subs = self.store.list_channel_vip_alerts(1001, user_id=501)
        self.assertEqual([(s.scope, s.company_id, s.company_name) for s in ch1_subs], [
            ("all_holdings", "", ""),
            ("all_vip", "", ""),
            ("company", "comp_a", "公司A改名"),
        ])
        self.assertEqual(len(self.store.list_all_vip_alerts()), 4)
        self.assertEqual(self.store.get_status_db_counts()["vip_alerts"], 4)
        self.assertEqual(self.store.list_all_subscribed_channel_ids(), {1001, 1002})

        # 2. filter_active_recipients_for_event 應正確支援 vip: 事件鍵
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:lv5:comp_a:abc:1", 1001, [501, 999]),
            [501],
        )
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:lv5:comp_b:abc:1", 1002, [502, 501]),
            [502],
        )

        # 3. 個人與公司快照讀寫驗證
        init_before, snap_before = self.store.get_vip_user_snapshot("acgn_u1")
        self.assertFalse(init_before)
        self.assertEqual(snap_before, {})
        self.store.replace_vip_user_snapshot("acgn_u1", {"comp_a": (3, 120.5), "comp_b": (5, 900.0)})
        init_after, snap_after = self.store.get_vip_user_snapshot("acgn_u1")
        self.assertTrue(init_after)
        self.assertEqual(snap_after, {"comp_a": (3, 120.5), "comp_b": (5, 900.0)})

        self.assertIsNone(self.store.get_vip_company_snapshot("comp_a"))
        lv5_data = [{"userId": "acgn_u1", "score": 900.0, "createdAtMs": 1000, "rank": 1}]
        self.store.upsert_vip_company_snapshot("comp_a", lv5_data, {"lv4_u": 450.25})
        comp_snap = self.store.get_vip_company_snapshot("comp_a")
        self.assertIsNotNone(comp_snap)
        self.assertEqual(comp_snap.lv5_entries, lv5_data)
        self.assertEqual(comp_snap.lv4_scores, {"lv4_u": 450.25})

        self.store.upsert_vip_company_snapshot("comp_a", lv5_data, None)
        comp_snap_no_lv4 = self.store.get_vip_company_snapshot("comp_a")
        self.assertIsNotNone(comp_snap_no_lv4)
        self.assertIsNone(comp_snap_no_lv4.lv4_scores)

        # 4. 單筆移除、黑名單清除與失效頻道清理
        self.assertTrue(self.store.remove_vip_alert(1001, 501, "company", "comp_a"))
        self.assertFalse(self.store.remove_vip_alert(1001, 501, "company", "comp_a"))
        self.assertEqual(len(self.store.list_channel_vip_alerts(1001, user_id=501)), 2)

        opt = self.store.optimize_database(dead_channel_ids={1002}, dry_run=False)
        self.assertEqual(opt["deleted_dead_channel_subs"], 1)
        self.assertEqual(self.store.list_channel_vip_alerts(1002), [])

        self.store.upsert_vip_alert(1003, 503, "all_vip")
        self.assertEqual(self.store.remove_all_user_subscriptions(503), 1)
        self.assertEqual(self.store.list_channel_vip_alerts(1003), [])

        # 5. 新賽季清理應僅清除單一公司 vip_alerts，保留 all_vip／all_holdings，並清空三張快照表
        self.store.upsert_vip_alert(1001, 501, "company", "comp_a", "公司A")
        cleanup = self.store.cleanup_for_new_round()
        self.assertEqual(cleanup["deleted_vip_alerts"], 1)
        remaining_scopes = sorted(s.scope for s in self.store.list_all_vip_alerts())
        self.assertEqual(remaining_scopes, ["all_holdings", "all_vip"])
        self.assertEqual(self.store.get_vip_user_snapshot("acgn_u1"), (False, {}))
        self.assertIsNone(self.store.get_vip_company_snapshot("comp_a"))


    def test_vip_binding_recheck_snapshot_cleanup_and_rank7_holder(self) -> None:
        # 1. 個人 VIP（vip:level: / vip:rank7:）重試收件人複查必須驗證帳號仍綁定同一 ACGN ID
        self.store.bind_account(601, "acgn_old", "舊帳號")
        self.store.upsert_vip_alert(2001, 601, "company", "comp_x", "公司X")
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:level:comp_x:acgn_old:2:3:100", 2001, [601]),
            [601],
        )
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:rank7:comp_x:acgn_old:deadbeef:100", 2001, [601]),
            [601],
        )
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:level:comp_x:acgn_other:2:3:100", 2001, [601]),
            [],
        )

        # 建立個人快照與 pending 個人 VIP 補發紀錄
        self.store.replace_vip_user_snapshot("acgn_old", {"comp_x": (2, 100.0)})
        self.store.mark_notification_delivery(
            event_key="vip:level:comp_x:acgn_old:2:3:100",
            channel_id=2001,
            status="pending",
            payload_json='{"content": "upgrade", "recipient_user_ids": [601]}',
            retry_delay_sec=0.0,
        )

        # 解綁後：公司訂閱仍在，但個人 VIP 補發被修剪、filter_active_recipients 過濾舊帳號、且個人快照清除
        self.assertTrue(self.store.unbind_account(601))
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:level:comp_x:acgn_old:2:3:100", 2001, [601]),
            [],
        )
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:rank7:comp_x:acgn_old:deadbeef:100", 2001, [601]),
            [],
        )
        # 非個人公司 Lv.5 名單異動仍不受解綁影響
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:lv5:comp_x:abc:100", 2001, [601]),
            [601],
        )
        self.assertEqual(self.store.get_vip_user_snapshot("acgn_old"), (False, {}))
        self.assertFalse(self.store.has_pending_delivery("vip:level:comp_x:acgn_old:2:3:100"))

        # 改綁新帳號後仍不得收到舊帳號的 vip:level: 事件
        self.store.bind_account(601, "acgn_new", "新帳號")
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:level:comp_x:acgn_old:2:3:100", 2001, [601]),
            [],
        )
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:level:comp_x:acgn_new:2:3:100", 2001, [601]),
            [601],
        )

        # 2. 移除最後一筆 VIP 訂閱時，應同步清除個人基線快照
        self.store.replace_vip_user_snapshot("acgn_new", {"comp_x": (4, 500.0)})
        self.assertTrue(self.store.remove_vip_alert(2001, 601, "company", "comp_x"))
        self.assertEqual(self.store.get_vip_user_snapshot("acgn_new"), (False, {}))

        # 3. 公司快照應保存與清空 lv4_rank7_uid
        lv5_rows = [{"userId": "u7", "score": 900.0, "createdAtMs": 1, "rank": 7}]
        self.store.upsert_vip_company_snapshot("comp_x", lv5_rows, {"u_lv4": 400.0}, lv4_rank7_uid="u7")
        snap = self.store.get_vip_company_snapshot("comp_x")
        self.assertIsNotNone(snap)
        self.assertEqual(snap.lv4_rank7_uid, "u7")
        self.store.upsert_vip_company_snapshot("comp_x", lv5_rows, None)
        snap_cleared = self.store.get_vip_company_snapshot("comp_x")
        self.assertIsNotNone(snap_cleared)
        self.assertIsNone(snap_cleared.lv4_scores)
        self.assertIsNone(snap_cleared.lv4_rank7_uid)


    def test_vip_lv5_delivery_rechecks_binding_for_broad_scopes_after_unbind(self) -> None:
        # 訂閱 all_vip 且有待重試 vip:lv5: 通知 -> 解綁後應修剪且複查回空
        self.store.bind_account(701, "acgn_broad", "廣域玩家")
        self.store.upsert_vip_alert(2101, 701, "all_vip")
        self.store.mark_notification_delivery(
            event_key="vip:lv5:comp_z:abc123:100",
            channel_id=2101,
            status="pending",
            payload_json='{"content": "lv5", "recipient_user_ids": [701]}',
            retry_delay_sec=0.0,
        )
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:lv5:comp_z:abc123:100", 2101, [701]),
            [701],
        )

        # 解綁後：all_vip 訂閱仍在，但未綁定者不得再收到 vip:lv5: 補發通知
        self.assertTrue(self.store.unbind_account(701))
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:lv5:comp_z:abc123:100", 2101, [701]),
            [],
        )
        self.assertFalse(self.store.has_pending_delivery("vip:lv5:comp_z:abc123:100"))

        # 單一公司訂閱（scope='company'）即使未綁定仍可正常接收 vip:lv5: 通知
        self.store.upsert_vip_alert(2101, 702, "company", "comp_z", "公司Z")
        self.assertEqual(
            self.store.filter_active_recipients_for_event("vip:lv5:comp_z:abc123:100", 2101, [701, 702]),
            [702],
        )

        # 移除最後一筆單一公司訂閱（且無廣域訂閱）時，立即清理該公司快照
        self.store.upsert_vip_company_snapshot("comp_z", [{"userId": "u1", "score": 100.0}], None)
        self.store.remove_vip_alert(2101, 701, "all_vip")
        self.assertTrue(self.store.remove_vip_alert(2101, 702, "company", "comp_z"))
        self.assertIsNone(self.store.get_vip_company_snapshot("comp_z"))


    def test_force_bind_overwrite_prunes_broad_lv5_but_keeps_explicit_company_lv5(self) -> None:
        # 使用者同時訂閱 all_vip 與單一公司 comp_explicit，並有兩筆 pending vip:lv5: 通知
        self.store.bind_account(711, "acgn_a", "帳號A")
        self.store.upsert_vip_alert(2201, 711, "all_vip")
        self.store.upsert_vip_alert(2201, 711, "company", "comp_explicit", "明確公司")
        self.store.mark_notification_delivery(
            event_key="vip:lv5:comp_broad_only:h1:100",
            channel_id=2201,
            status="pending",
            payload_json='{"content": "broad", "recipient_user_ids": [711]}',
            retry_delay_sec=0.0,
        )
        self.store.mark_notification_delivery(
            event_key="vip:lv5:comp_explicit:h2:100",
            channel_id=2201,
            status="pending",
            payload_json='{"content": "explicit", "recipient_user_ids": [711]}',
            retry_delay_sec=0.0,
        )

        # 強制改綁至帳號 B：廣域 comp_broad_only 的 vip:lv5: 應被修剪，但明確單一公司 comp_explicit 應保留
        status, replaced = self.store.force_bind_account(711, "acgn_b", "帳號B", overwrite=True)
        self.assertEqual(status, "ok")
        self.assertEqual(len(replaced), 1)
        self.assertFalse(self.store.has_pending_delivery("vip:lv5:comp_broad_only:h1:100"))
        self.assertTrue(self.store.has_pending_delivery("vip:lv5:comp_explicit:h2:100"))


    def test_foundation_invest_alerts_crud_pruning_and_lifecycle(self) -> None:
        self.store.upsert_foundation_invest_alert(
            channel_id=7001,
            user_id=101,
            foundation_id="fid_alpha",
            company_name="新創 Alpha",
            auto_follow_types=["vip", "price", "invalid_type", "price"],
        )
        self.store.upsert_foundation_invest_alert(
            channel_id=7001,
            user_id=102,
            foundation_id="fid_alpha",
            company_name="新創 Alpha",
            auto_follow_types=[],
        )
        self.store.upsert_foundation_invest_alert(
            channel_id=7002,
            user_id=101,
            foundation_id="fid_beta",
            company_name="新創 Beta",
            auto_follow_types=["order", "trade"],
        )

        sub1 = self.store.get_foundation_invest_alert(7001, 101, "fid_alpha")
        self.assertIsNotNone(sub1)
        assert sub1 is not None
        self.assertEqual(sub1.auto_follow_types, ("price", "vip"))

        sub2 = self.store.get_foundation_invest_alert(7001, 102, "fid_alpha")
        self.assertIsNotNone(sub2)
        assert sub2 is not None
        self.assertEqual(sub2.auto_follow_types, ())

        # 狀態面板與訂閱頻道清單均須納入 foundation_invest_alerts
        counts = self.store.get_status_db_counts()
        self.assertEqual(counts["foundation_invest_alerts"], 3)
        self.assertIn(7001, self.store.list_all_subscribed_channel_ids())
        self.assertIn(7002, self.store.list_all_subscribed_channel_ids())

        # filter_active_recipients_for_event 複查特定新創投資訂閱
        active = self.store.filter_active_recipients_for_event(
            "foundation_invest:fid_alpha:deadbeef",
            7001,
            [101, 102, 999],
        )
        self.assertEqual(active, [101, 102])

        # 模擬 pending 通知：退訂 102 後應僅從 fid_alpha pending 移除 102
        self.store.mark_notification_delivery(
            "foundation_invest:fid_alpha:ev1",
            7001,
            "pending",
            payload_json='{"content": "<@101> <@102>", "recipient_user_ids": [101, 102]}',
            retry_delay_sec=0.0,
        )
        self.store.mark_notification_delivery(
            "foundation_invest:fid_beta:ev2",
            7002,
            "pending",
            payload_json='{"content": "<@101>", "recipient_user_ids": [101]}',
            retry_delay_sec=0.0,
        )
        self.assertTrue(self.store.remove_foundation_invest_alert(7001, 102, "fid_alpha"))
        self.assertEqual(
            self.store.filter_active_recipients_for_event(
                "foundation_invest:fid_alpha:ev1", 7001, [101, 102]
            ),
            [101],
        )
        self.assertTrue(self.store.has_pending_delivery("foundation_invest:fid_alpha:ev1"))

        # 結算清理 fid_alpha：應刪除所有 fid_alpha 訂閱與待重試投資異動，但不影響 fid_beta
        deleted = self.store.remove_foundation_invest_alerts_by_foundation("fid_alpha")
        self.assertEqual(deleted, 1)
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_alpha"), [])
        self.assertFalse(self.store.has_pending_delivery("foundation_invest:fid_alpha:ev1"))
        self.assertTrue(self.store.has_pending_delivery("foundation_invest:fid_beta:ev2"))

        # remove_all_user_subscriptions 與 reset_season_data 皆須正確清除
        self.assertEqual(self.store.remove_all_user_subscriptions(101), 1)
        self.assertEqual(self.store.list_all_foundation_invest_alerts(), [])

        self.store.upsert_foundation_invest_alert(7003, 201, "fid_gamma", "新創 Gamma", ["price"])
        stats = self.store.cleanup_for_new_round()
        self.assertEqual(stats["deleted_foundation_invest_alerts"], 1)
        self.assertEqual(self.store.list_all_foundation_invest_alerts(), [])


    def test_company_daily_prices_upsert_noop_bars_and_round_cleanup(self) -> None:
        # 2026-12-10 09:00:00+08:00 與同日 15:00:00+08:00、21:00:00+08:00
        day1_t1 = 1_796_864_400_000
        day1_t2 = day1_t1 + 6 * 3600_000
        day1_t3 = day1_t1 + 12 * 3600_000
        day2_t1 = day1_t1 + 86_400_000

        self.assertEqual(
            self.store._tw_day_start_ms(day1_t1),
            self.store._tw_day_start_ms(day1_t3),
        )
        self.assertEqual(
            self.store._tw_day_start_ms(day2_t1) - self.store._tw_day_start_ms(day1_t1),
            86_400_000,
        )

        # 首次寫入（含無效值應自動過濾）
        written = self.store.record_company_prices_batch(
            [("c1", 100), ("c2", 50), ("", 10), ("c3", 0)],
            ts_ms=day1_t1,
        )
        self.assertEqual(written, 2)

        # 同日同價不應觸發實際寫入（rowcount == 0）
        noop = self.store.record_company_prices_batch(
            [("c1", 100), ("c2", 50)],
            ts_ms=day1_t2,
        )
        self.assertEqual(noop, 0)

        # 同日價格變動：先漲後跌，驗證 OHLC 聚合
        self.assertEqual(self.store.record_company_prices_batch([("c1", 125)], ts_ms=day1_t2), 1)
        self.assertEqual(self.store.record_company_prices_batch([("c1", 92)], ts_ms=day1_t3), 1)

        # 跨日寫入
        self.assertEqual(self.store.record_company_prices_batch([("c1", 110)], ts_ms=day2_t1), 1)

        rows = self.store.get_company_daily_prices("c1")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["open"], 100.0)
        self.assertEqual(rows[0]["high"], 125.0)
        self.assertEqual(rows[0]["low"], 92.0)
        self.assertEqual(rows[0]["close"], 92.0)
        self.assertEqual(rows[0]["time_ms"], day1_t3)
        self.assertEqual(rows[1]["open"], 110.0)
        self.assertEqual(rows[1]["close"], 110.0)

        # 官方日 K 回填：與既有快照同日時，以官方 OHLC（含不同開盤價與收盤價）覆蓋快照並新增前一日
        day0_t = day1_t1 - 86_400_000
        backfilled = self.store.record_company_daily_bars(
            "c1",
            [
                {"time_ms": day0_t, "open": 80, "high": 95, "low": 78, "close": 90},
                {"time_ms": day1_t3, "open": 95, "high": 130, "low": 90, "close": 98},
            ],
        )
        self.assertEqual(backfilled, 2)
        rows2 = self.store.get_company_daily_prices("c1")
        self.assertEqual(len(rows2), 3)
        self.assertEqual(rows2[0]["open"], 80.0)
        self.assertEqual(rows2[1]["open"], 95.0)
        self.assertEqual(rows2[1]["high"], 130.0)
        self.assertEqual(rows2[1]["low"], 90.0)
        self.assertEqual(rows2[1]["close"], 98.0)

        self.assertEqual(rows2[0]["source"], "official")
        self.assertEqual(rows2[1]["source"], "official")

        # 重複回填相同官方日 K 應為 no-op（零額外寫入）
        noop_backfill = self.store.record_company_daily_bars(
            "c1",
            [{"time_ms": day1_t3, "open": 95, "high": 130, "low": 90, "close": 98}],
        )
        self.assertEqual(noop_backfill, 0)

        # 真實 API 日 K 區間時間戳語義：time_ms 為當日區間起點（00:00:00+08:00），
        # 新舊判斷必須依據實際抓取時間 fetched_ts_ms（observed_ts_ms），而非 bar 區間起點 time_ms
        day2_start = self.store._tw_day_start_ms(day2_t1)
        day2_t2 = day2_t1 + 4 * 3600_000  # 13:00:00+08:00 盤中快照
        self.assertEqual(self.store.record_company_prices_batch([("c1", 130)], ts_ms=day2_t2), 1)

        # 較舊的 60 秒官方快取（fetched_ts_ms 早於快照 30 秒）回填時，不得覆蓋較新的本機快照高低價與收盤價
        stale_official = self.store.record_company_daily_bars(
            "c1",
            [{"time_ms": day2_start, "fetched_ts_ms": day2_t2 - 30_000, "open": 105, "high": 120, "low": 102, "close": 118}],
        )
        self.assertEqual(stale_official, 1)
        rows3 = self.store.get_company_daily_prices("c1")
        self.assertEqual(rows3[2]["open"], 105.0)
        self.assertEqual(rows3[2]["high"], 130.0)
        self.assertEqual(rows3[2]["low"], 102.0)
        self.assertEqual(rows3[2]["close"], 130.0)
        self.assertEqual(rows3[2]["time_ms"], day2_t2)
        self.assertEqual(rows3[2]["source"], "mixed")

        # 重複回填相同的較舊官方日 K 應維持 mixed 且為 no-op
        self.assertEqual(
            self.store.record_company_daily_bars(
                "c1",
                [{"time_ms": day2_start, "fetched_ts_ms": day2_t2 - 30_000, "open": 105, "high": 120, "low": 102, "close": 118}],
            ),
            0,
        )

        # 較新的官方日 K（即使 time_ms 仍為當日 00:00 區間起點，但 fetched_ts_ms 晚於快照）應完整覆蓋並升級回純 official
        fresh_official_ts = day2_t2 + 60_000
        self.assertEqual(
            self.store.record_company_daily_bars(
                "c1",
                [{"time_ms": day2_start, "fetched_ts_ms": fresh_official_ts, "open": 105, "high": 130, "low": 102, "close": 128}],
            ),
            1,
        )
        rows4 = self.store.get_company_daily_prices("c1")
        self.assertEqual(rows4[2]["close"], 128.0)
        self.assertEqual(rows4[2]["observed_ts_ms"], fresh_official_ts)
        self.assertEqual(rows4[2]["source"], "official")

        # 反向時序：較新官方日 K 寫入後，若再收到較舊的 60 秒快取官方日 K（含不同開盤價與極值），
        # 應完全略過（0 列寫入），不得覆蓋開盤價或降級來源
        self.assertEqual(
            self.store.record_company_daily_bars(
                "c1",
                [{"time_ms": day2_start, "fetched_ts_ms": day2_t2, "open": 99, "high": 120, "low": 90, "close": 115}],
            ),
            0,
        )
        rows4b = self.store.get_company_daily_prices("c1")
        self.assertEqual(rows4b[2]["open"], 105.0)
        self.assertEqual(rows4b[2]["high"], 130.0)
        self.assertEqual(rows4b[2]["low"], 102.0)
        self.assertEqual(rows4b[2]["close"], 128.0)
        self.assertEqual(rows4b[2]["source"], "official")

        # 延遲抵達的較舊快照（ts_ms 早於 official observed_ts_ms）不應破壞或降級純 official 列
        self.assertEqual(
            self.store.record_company_prices_batch([("c1", 140)], ts_ms=day2_t2),
            0,
        )
        self.assertEqual(self.store.get_company_daily_prices("c1")[2]["source"], "official")

        # 純 official 列若後續被較新快照改寫極值，應自動降級標記為 mixed
        self.assertEqual(
            self.store.record_company_prices_batch([("c1", 135)], ts_ms=fresh_official_ts + 60_000),
            1,
        )
        rows5 = self.store.get_company_daily_prices("c1")
        self.assertEqual(rows5[2]["high"], 135.0)
        self.assertEqual(rows5[2]["source"], "mixed")

        # mixed 列若再收到更舊的官方快取（含不同開盤價），亦不得覆蓋既有官方開盤價
        self.assertEqual(
            self.store.record_company_daily_bars(
                "c1",
                [{"time_ms": day2_start, "fetched_ts_ms": day2_t2, "open": 108, "high": 120, "low": 102, "close": 118}],
            ),
            0,
        )
        self.assertEqual(self.store.get_company_daily_prices("c1")[2]["open"], 105.0)

        # begin_ms 範圍過濾
        filtered = self.store.get_company_daily_prices("c1", begin_ms=day1_t1)
        self.assertEqual(len(filtered), 2)

        # 換賽季自動清空
        stats = self.store.cleanup_for_new_round()
        self.assertEqual(stats["deleted_daily_prices"], 4)
        self.assertEqual(self.store.get_company_daily_prices("c1"), [])


    def test_optimize_database_preserves_invest_tracked_foundations_and_counts_all_prunes(self) -> None:
        now_s = time.time()
        expired_end = int(now_s - 48 * 3600)
        active_end = int(now_s + 3600)

        # 1) 準備 tracked_foundations：一個過期但仍有投資追蹤（應保留）、一個過期無訂閱（應清理）、一個進行中（應保留）
        self.store.set_meta(
            "tracked_foundations",
            json.dumps(
                {
                    "fid_protected": {"name": "保護新創", "end_ts": expired_end},
                    "fid_stale": {"name": "過期無訂閱", "end_ts": expired_end},
                    "fid_active": {"name": "進行中新創", "end_ts": active_end},
                },
                ensure_ascii=False,
            ),
        )
        self.store.upsert_foundation_invest_alert(
            1001,
            2001,
            "fid_protected",
            "保護新創",
            ["price"],
        )

        # 2) 準備超過 7 天的 order_source_links 與超過 180 天的 company_daily_prices（各 1 筆過期＋1 筆有效）
        old_ts_s = now_s - 10 * 86400
        old_day_ms = int((now_s - 200 * 86400) * 1000)
        recent_day_ms = int((now_s - 2 * 86400) * 1000)
        with self.store._connect() as conn:
            conn.execute(
                "INSERT INTO order_source_links (event_key, source, company_id, order_type, user_id, unit_price, amount, remain, created_ms, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("ev_old", "order", "c1", "購入", "u1", "100", 10, 10, int(old_ts_s * 1000), old_ts_s),
            )
            conn.execute(
                "INSERT INTO order_source_links (event_key, source, company_id, order_type, user_id, unit_price, amount, remain, created_ms, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("ev_new", "order", "c1", "購入", "u1", "100", 10, 10, int(now_s * 1000), now_s),
            )
        self.store.record_company_prices_batch([("c1", 80)], ts_ms=old_day_ms)
        self.store.record_company_prices_batch([("c1", 120)], ts_ms=recent_day_ms)

        # 3) 乾跑模式應完整計入三項清理筆數且不實際刪除任何資料
        preview = self.store.optimize_database(dry_run=True)
        self.assertEqual(preview["deleted_stale_foundations"], 1)
        self.assertEqual(preview["deleted_old_order_links"], 1)
        self.assertEqual(preview["deleted_old_daily_prices"], 1)
        tracked_after_dry = json.loads(self.store.get_meta("tracked_foundations") or "{}")
        self.assertEqual(set(tracked_after_dry.keys()), {"fid_protected", "fid_stale", "fid_active"})
        self.assertEqual(len(self.store.get_company_daily_prices("c1")), 2)

        # 4) 實際執行：保留 fid_protected 與 fid_active，僅清理 fid_stale、舊掛單關聯與舊每日股價
        applied = self.store.optimize_database(dry_run=False)
        self.assertEqual(applied["deleted_stale_foundations"], 1)
        self.assertEqual(applied["deleted_old_order_links"], 1)
        self.assertEqual(applied["deleted_old_daily_prices"], 1)
        tracked_after_run = json.loads(self.store.get_meta("tracked_foundations") or "{}")
        self.assertEqual(set(tracked_after_run.keys()), {"fid_protected", "fid_active"})
        self.assertEqual(len(self.store.get_company_daily_prices("c1")), 1)
        with self.store._connect() as conn:
            remaining_links = [
                r["event_key"]
                for r in conn.execute("SELECT event_key FROM order_source_links").fetchall()
            ]
        self.assertEqual(remaining_links, ["ev_new"])

        # 5) fail-closed 驗證：若查詢 foundation_invest_alerts 失敗，不得刪除過期 tracked_foundations
        with tempfile.TemporaryDirectory() as td:
            fc_store = SubscriptionStore(f"{td}/fc.db")
            fc_store.set_meta(
                "tracked_foundations",
                json.dumps({"fid_expired": {"name": "過期", "end_ts": expired_end}}, ensure_ascii=False),
            )
            with fc_store._connect() as conn:
                conn.execute("DROP TABLE foundation_invest_alerts")
            fc_preview = fc_store.optimize_database(dry_run=True)
            self.assertEqual(fc_preview["deleted_stale_foundations"], 0)



    def test_remove_channels_subscriptions_clears_all_9_tables_pending_and_vip_snapshots(self) -> None:
        ch_dead = 91001
        ch_keep = 91002
        u1 = 71001
        u2 = 71002

        self.store.bind_account(u1, "acgn_u1", "玩家一")
        self.store.bind_account(u2, "acgn_u2", "玩家二")
        with self.store._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO vip_user_monitors (acgn_user_id, initialized_at, holdings_json, updated_at) VALUES (?, 100.0, '{}', 100.0)",
                ("acgn_u1",),
            )
            conn.execute(
                "INSERT OR REPLACE INTO vip_user_monitors (acgn_user_id, initialized_at, holdings_json, updated_at) VALUES (?, 100.0, '{}', 100.0)",
                ("acgn_u2",),
            )

        # Populate all 9 tables for ch_dead and ch_keep
        for ch in (ch_dead, ch_keep):
            self.store.upsert_scheduled_sub(ch, u1, "c1", "公司A", 60)
            self.store.upsert_price_alert(ch, u1, "c1", "公司A", 100, 100)
            self.store.add_target_price_alert(ch, u1, "c1", "公司A", "lastPrice", "above", 100)
            self.store.upsert_order_alert(ch, u1, "c1", "公司A", "both")
            self.store.upsert_trade_alert(ch, u1, "c1", "公司A", 10)
            self.store.upsert_foundation_alert(ch, u1)
            self.store.upsert_foundation_invest_alert(ch, u1, "fid1", "新創A")
            self.store.upsert_market_event_alert(ch, u1, "dividend")
        # VIP alerts: u1 only on ch_dead; u2 on both ch_dead and ch_keep
        self.store.upsert_vip_alert(ch_dead, u1, "all_vip")
        self.store.upsert_vip_alert(ch_dead, u2, "all_vip")
        self.store.upsert_vip_alert(ch_keep, u2, "all_vip")

        # Pending vs delivered notification_deliveries
        self.store.mark_notification_delivery("ev_p1", ch_dead, "pending", payload_json='{"a":1}')
        self.store.mark_notification_delivery("ev_d1", ch_dead, "delivered")
        self.store.mark_notification_delivery("ev_p2", ch_keep, "pending", payload_json='{"a":2}')

        res = self.store.remove_channels_subscriptions([ch_dead])
        self.assertEqual(res["total_subs"], 10)  # 8 for u1 + 2 vip_alerts (u1 & u2)
        self.assertEqual(res["pruned_pending"], 1)

        # ch_keep untouched
        self.assertEqual(len(self.store.list_channel_scheduled_subs(ch_keep)), 1)
        self.assertEqual(len(self.store.list_channel_vip_alerts(ch_keep)), 1)
        # ch_dead cleared across all 9 tables
        self.assertEqual(self.store.list_channel_scheduled_subs(ch_dead), [])
        self.assertEqual(self.store.list_channel_price_alerts(ch_dead), [])
        self.assertEqual(self.store.list_channel_target_price_alerts(ch_dead), [])
        self.assertEqual(self.store.list_channel_order_alerts(ch_dead), [])
        self.assertEqual(self.store.list_channel_trade_alerts(ch_dead), [])
        self.assertEqual(self.store.list_channel_foundation_alerts(ch_dead), [])
        self.assertEqual(self.store.list_channel_foundation_invest_alerts(ch_dead), [])
        self.assertEqual(self.store.list_channel_market_event_alerts(ch_dead), [])
        self.assertEqual(self.store.list_channel_vip_alerts(ch_dead), [])

        # u1 VIP monitor cleaned (no remaining vip_alerts); u2 VIP monitor kept (still on ch_keep)
        with self.store._connect() as conn:
            mon_ids = {r["acgn_user_id"] for r in conn.execute("SELECT acgn_user_id FROM vip_user_monitors").fetchall()}
        self.assertNotIn("acgn_u1", mon_ids)
        self.assertIn("acgn_u2", mon_ids)

        # Pending delivery for ch_dead pruned; delivered for ch_dead & pending for ch_keep retained
        with self.store._connect() as conn:
            rows = conn.execute(
                "SELECT event_key, channel_id, status FROM notification_deliveries ORDER BY event_key"
            ).fetchall()
        self.assertEqual(
            [(r["event_key"], int(r["channel_id"]), r["status"]) for r in rows],
            [("ev_d1", ch_dead, "delivered"), ("ev_p2", ch_keep, "pending")],
        )

        # Chunking > 400 channel IDs works cleanly
        many_res = self.store.remove_channels_subscriptions(list(range(92000, 92500)))
        self.assertEqual(many_res, {"total_subs": 0, "pruned_pending": 0})



    def test_hot_backup_integrity_and_retention(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "live.db"
            bdir = Path(td) / "backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            store.upsert_price_alert(1001, 2001, "c1", "公司甲", 50, 50)
            store.set_meta("current_round_id", "round_backup_test")

            info = store.create_hot_backup(prefix="daily", retention_days=7)
            gz_path = Path(info["path"])
            sha_path = Path(info["sha256_path"])
            self.assertTrue(gz_path.is_file())
            self.assertTrue(sha_path.is_file())
            self.assertGreater(info["size_bytes"], 0)
            self.assertEqual(sha_path.read_text(encoding="utf-8").split()[0], info["sha256"])

            # Create an old daily backup (10 days old) + a pre_round backup (20 days old)
            old_daily = bdir / "daily_20200101_000000_000.db.gz"
            old_daily.write_bytes(gz_path.read_bytes())
            old_daily_sha = bdir / f"{old_daily.name}.sha256"
            old_daily_sha.write_text("deadbeef  old\n", encoding="utf-8")
            old_ts = time.time() - 10 * 86400
            os.utime(old_daily, (old_ts, old_ts))

            pre_round = bdir / "pre_round_20200101_000000_000.db.gz"
            pre_round.write_bytes(gz_path.read_bytes())
            os.utime(pre_round, (old_ts, old_ts))

            info2 = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertEqual(info2["pruned"], 1)
            self.assertFalse(old_daily.exists())
            self.assertFalse(old_daily_sha.exists())
            # pre_round snapshot is not pruned by daily retention
            self.assertTrue(pre_round.exists())

    def test_startup_auto_restore_on_corruption_quarantines_wal_and_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "corrupt_test.db"
            bdir = Path(td) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            store.upsert_price_alert(3001, 4001, "c_keep", "保留公司", 88, 88)
            bk1 = store.create_hot_backup(prefix="daily", retention_days=7)

            # Create a newer backup whose .sha256 is intentionally tampered so startup falls back to bk1
            time.sleep(0.02)
            bk2 = store.create_hot_backup(prefix="daily", retention_days=7)
            Path(bk2["sha256_path"]).write_text("0" * 64 + f"  {bk2['filename']}\n", encoding="utf-8")

            # Corrupt main DB AND plant stale -wal / -shm files
            db_path.write_bytes(b"NOT_A_VALID_SQLITE_HEADER_GARBAGE" * 100)
            wal_path = Path(f"{db_path}-wal")
            shm_path = Path(f"{db_path}-shm")
            wal_path.write_bytes(b"POISON_WAL_BYTES")
            shm_path.write_bytes(b"POISON_SHM_BYTES")

            restored = SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=True)
            self.assertIsNotNone(restored.last_restore_info)
            self.assertEqual(restored.last_restore_info["backup_name"], bk1["filename"])
            # Quarantined corrupted DB; verify _quarantine_db_files also moves -wal/-shm when present
            qdir = Path(restored.last_restore_info["quarantine_dir"])
            self.assertTrue((qdir / db_path.name).is_file())
            dummy_db = Path(td) / "wal_q.db"
            dummy_db.write_bytes(b"db")
            Path(f"{dummy_db}-wal").write_bytes(b"wal")
            Path(f"{dummy_db}-shm").write_bytes(b"shm")
            qdir2 = restored._quarantine_db_files(dummy_db, subdir_name="wal_check")
            self.assertTrue((qdir2 / "wal_q.db").is_file())
            self.assertTrue((qdir2 / "wal_q.db-wal").is_file())
            self.assertTrue((qdir2 / "wal_q.db-shm").is_file())
            self.assertFalse(Path(f"{dummy_db}-wal").exists())
            # Data restored intact!
            alerts = restored.list_channel_price_alerts(3001)
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0].company_id, "c_keep")

    def test_p2_auto_restore_handles_cross_filesystem_exdev(self) -> None:
        import errno
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as db_td, tempfile.TemporaryDirectory() as bak_td:
            db_path = Path(db_td) / "prod.db"
            bak_dir = Path(bak_td) / "external_backups"
            store = SubscriptionStore(db_path=str(db_path), backup_dir=str(bak_dir))
            store.upsert_price_alert(8101, 101, "c_exdev", "跨磁碟測試公司", 250, 250)
            store.create_hot_backup(prefix="daily")

            # 損毀原資料庫以觸發啟動自動還原
            db_path.write_bytes(b"corrupted-not-sqlite")
            orig_replace = os.replace

            def fake_replace(src, dst):
                if Path(src).parent.resolve() != Path(dst).parent.resolve():
                    raise OSError(errno.EXDEV, "Invalid cross-device link", str(src), str(dst))
                return orig_replace(src, dst)

            with patch("storage.os.replace", side_effect=fake_replace):
                restored = SubscriptionStore(db_path=str(db_path), backup_dir=str(bak_dir))

            self.assertIsNotNone(restored.last_restore_info)
            alerts = restored.list_channel_price_alerts(8101)
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0].company_id, "c_exdev")
            qdir = Path(restored.last_restore_info["quarantine_dir"])
            self.assertTrue((qdir / "prod.db").is_file())

    def test_startup_auto_restore_skips_transient_error_and_aborts_if_all_backups_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "locked_test.db"
            bdir = Path(td) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            store.upsert_price_alert(4001, 5001, "c_live", "線上公司", 99, 99)
            bk = store.create_hot_backup(prefix="daily", retention_days=7)

            # Simulate transient error during startup quick_check: MUST NOT restore
            orig_verify = SubscriptionStore._verify_sqlite_file
            try:
                SubscriptionStore._verify_sqlite_file = classmethod(lambda cls, p, quick=False: ("transient", "database is locked"))
                s2 = SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=True)
                self.assertIsNone(s2.last_restore_info)
            finally:
                SubscriptionStore._verify_sqlite_file = orig_verify

            # Corrupt DB AND corrupt the only backup -> MUST raise RuntimeError
            db_path.write_bytes(b"CORRUPTED_BYTES" * 100)
            Path(bk["path"]).write_bytes(b"NOT_GZIP")
            with self.assertRaises(RuntimeError):
                SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=True)



    def test_get_user_all_subscriptions_spans_multiple_channels_and_all_9_tables(self) -> None:
        uid = 88101
        other = 88102
        ch1, ch2 = 30101, 30102
        self.store.upsert_scheduled_sub(ch1, uid, "c1", "公司1", 30)
        self.store.upsert_price_alert(ch1, uid, "c1", "公司1", 10, 10)
        self.store.add_target_price_alert(ch1, uid, "c1", "公司1", "lastPrice", "above", 20)
        self.store.upsert_order_alert(ch2, uid, "c2", "公司2", "buy")
        self.store.upsert_trade_alert(ch2, uid, "c2", "公司2", 100)
        self.store.upsert_foundation_alert(ch2, uid)
        self.store.upsert_foundation_invest_alert(ch2, uid, "fid_x", "新創X")
        self.store.upsert_market_event_alert(ch1, uid, "price_update")
        self.store.upsert_vip_alert(ch2, uid, "all_vip")
        # Other user's sub should not appear
        self.store.upsert_price_alert(ch1, other, "c9", "他人公司", 5, 5)

        res = self.store.get_user_all_subscriptions(uid)
        self.assertEqual(len(res["scheduled"]), 1)
        self.assertEqual(len(res["price"]), 1)
        self.assertEqual(len(res["target"]), 1)
        self.assertEqual(len(res["order"]), 1)
        self.assertEqual(len(res["trade"]), 1)
        self.assertEqual(len(res["foundation"]), 1)
        self.assertEqual(len(res["foundation_invest"]), 1)
        self.assertEqual(len(res["market_event"]), 1)
        self.assertEqual(len(res["vip"]), 1)
        self.assertEqual(res["order"][0].channel_id, ch2)



    def test_user_sub_quota_counts_allows_existing_update_and_blocks_new_over_limit(self) -> None:
        uid = 77201
        self.store.upsert_price_alert(1001, uid, "c1", "公司1", 10, 10)
        self.store.upsert_price_alert(1002, uid, "c2", "公司2", 20, 20)

        counts = self.store.count_user_subscriptions_by_type(uid)
        self.assertEqual(counts["price"], 2)
        self.assertEqual(counts["trade"], 0)

        # At limit=2: new company blocked
        allowed_new, cur, lim = self.store.check_user_sub_quota(uid, "price", 2, channel_id=1001, existing_key="c3")
        self.assertFalse(allowed_new)
        self.assertEqual((cur, lim), (2, 2))

        # At limit=2: updating existing (1001, c1) is ALLOWED
        allowed_upd, cur2, lim2 = self.store.check_user_sub_quota(uid, "price", 2, channel_id=1001, existing_key="c1")
        self.assertTrue(allowed_upd)
        self.assertEqual((cur2, lim2), (2, 2))

        # limit=0 means unlimited
        allowed_inf, _, lim3 = self.store.check_user_sub_quota(uid, "price", 0, channel_id=1001, existing_key="c3")
        self.assertTrue(allowed_inf)
        self.assertEqual(lim3, 0)


    def test_atomic_quota_prevents_concurrent_oversubscription(self) -> None:
        import threading

        uid = 77901
        self.store.upsert_price_alert(1001, uid, "c1", "公司1", 10, 10, quota_limit=2)

        barrier = threading.Barrier(2)
        results: list[str] = []
        res_lock = threading.Lock()

        def _worker(cid: str) -> None:
            barrier.wait()
            try:
                self.store.upsert_price_alert(1001, uid, cid, f"公司{cid}", 20, 20, quota_limit=2)
                outcome = "ok"
            except SubQuotaExceededError:
                outcome = "quota"
            with res_lock:
                results.append(outcome)

        t1 = threading.Thread(target=_worker, args=("c2",))
        t2 = threading.Thread(target=_worker, args=("c3",))
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        self.assertEqual(sorted(results), ["ok", "quota"])
        self.assertEqual(self.store.count_user_subscriptions_by_type(uid)["price"], 2)

        # Updating existing c1 at limit=2 must still succeed
        self.store.upsert_price_alert(1001, uid, "c1", "公司1更新", 99, 99, quota_limit=2)
        self.assertEqual(self.store.count_user_subscriptions_by_type(uid)["price"], 2)

        # Batch market events: 3 new events with quota_limit=2 must fail atomically with 0 inserted
        with self.assertRaises(SubQuotaExceededError):
            self.store.upsert_market_event_alerts_batch(
                1001,
                uid,
                ["price_update", "high_release", "low_release"],
                quota_limit=2,
            )
        self.assertEqual(self.store.count_user_subscriptions_by_type(uid)["market_event"], 0)

        # 2 new events succeed, and updating them again at quota_limit=2 also succeeds
        self.store.upsert_market_event_alerts_batch(
            1001,
            uid,
            ["price_update", "high_release"],
            quota_limit=2,
        )
        self.assertEqual(self.store.count_user_subscriptions_by_type(uid)["market_event"], 2)
        self.store.upsert_market_event_alerts_batch(
            1001,
            uid,
            ["price_update", "high_release"],
            notify_mode="triggered",
            quota_limit=2,
        )
        self.assertEqual(self.store.count_user_subscriptions_by_type(uid)["market_event"], 2)

    def test_missing_or_empty_db_aborts_on_deployed_sentinel_or_require_existing(self) -> None:
        # 1) Fresh install with require_existing_db=False succeeds and writes initialized sentinel
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "prod.db"
            bdir = Path(td) / "backups"
            s1 = SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=True)
            s1.upsert_price_alert(1001, 101, "c1", "公司1", 10, 10)
            sentinel = Path(td) / ".prod.db.initialized"
            self.assertTrue(sentinel.exists())

            # Remove main DB (no backups exist) -> sentinel must abort startup instead of creating empty DB
            for suffix in ("", "-wal", "-shm"):
                p = Path(f"{db_path}{suffix}")
                if p.exists():
                    p.unlink()
            with self.assertRaises(RuntimeError):
                SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=True)
            self.assertFalse(db_path.exists())

            # 0-byte DB file with sentinel and no backups -> must also abort
            db_path.write_bytes(b"")
            with self.assertRaises(RuntimeError):
                SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=True)

        # 2) Even on a completely fresh directory (no sentinel), require_existing_db=True must abort
        with tempfile.TemporaryDirectory() as td2:
            db_path2 = Path(td2) / "missing.db"
            bdir2 = Path(td2) / "backups"
            with self.assertRaises(RuntimeError):
                SubscriptionStore(
                    db_path2,
                    backup_dir=bdir2,
                    auto_restore_on_startup=True,
                    require_existing_db=True,
                )
            self.assertFalse(db_path2.exists())


    def test_bound_display_name_set_clear_and_lookup(self):
        # Unbound user returns None
        self.assertIsNone(self.store.set_bound_display_name(9991, "Alice"))
        self.assertEqual(self.store.get_all_bound_display_names(), {})

        status, conflicts = self.store.force_bind_account(
            discord_user_id=9991,
            acgn_user_id="acgn_u1",
            acgn_user_name="5210e90f48@gmail.com",
            overwrite=True,
        )
        self.assertEqual(status, "ok")
        self.assertEqual(conflicts, [])

        # Set display name with extra spaces/newlines and >40 chars
        updated = self.store.set_bound_display_name(
            9991,
            "  Hang   Gor\n" + "X" * 50,
        )
        self.assertIsNotNone(updated)
        self.assertEqual(len(updated.display_name), 40)
        self.assertTrue(updated.display_name.startswith("Hang   Gor "))

        # Set concise display name
        updated2 = self.store.set_bound_display_name(9991, "  Hang Gor  ")
        self.assertIsNotNone(updated2)
        self.assertEqual(updated2.display_name, "Hang Gor")
        self.assertEqual(self.store.get_all_bound_display_names(), {"acgn_u1": "Hang Gor"})
        fetched = self.store.get_bound_account(9991)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.display_name, "Hang Gor")
        by_acgn = self.store.get_bound_account_by_acgn_id("acgn_u1")
        self.assertIsNotNone(by_acgn)
        self.assertEqual(by_acgn.display_name, "Hang Gor")

        # Clear display name
        cleared = self.store.set_bound_display_name(9991, "   ")
        self.assertIsNotNone(cleared)
        self.assertEqual(cleared.display_name, "")
        self.assertEqual(self.store.get_all_bound_display_names(), {})

    def test_bound_display_name_rejects_urls_and_filters_legacy_rows(self):
        status, _ = self.store.force_bind_account(
            discord_user_id=9992,
            acgn_user_id="acgn_u_url",
            acgn_user_name="safe@gmail.com",
            overwrite=True,
        )
        self.assertEqual(status, "ok")
        self.store.set_bound_display_name(9992, "Dr. Strange v2.0")
        self.assertEqual(self.store.get_all_bound_display_names().get("acgn_u_url"), "Dr. Strange v2.0")

        for bad in (
            "https://evil.example",
            "HTTP://phish.test/login",
            "點我看 www.evil.example/promo",
            "加入 discord.gg/abc123",
            "discord.com/invite/xyz",
            "ht\u200btps://evil.example",
            "[官方客服](https://evil.example)",
            "<support@evil.example>",
            "<\u200bsupport@evil.example>",
            "<+852 9123 4567>",
            "mailto:support@evil.example",
            "tel:+85291234567",
        ):
            with self.assertRaises(ValueError, msg=f"should reject: {bad!r}"):
                self.store.set_bound_display_name(9992, bad)

        # Existing valid display name remains unchanged after rejections
        self.assertEqual(self.store.get_all_bound_display_names().get("acgn_u_url"), "Dr. Strange v2.0")

        # Preserve legitimate ZWJ/ZWNJ Unicode sequences (e.g. composite emoji) while stripping BiDi overrides
        zwj_emoji = "工程師 \U0001f469\u200d\U0001f4bb"
        updated_zwj = self.store.set_bound_display_name(9992, f"\u202e{zwj_emoji}")
        self.assertIsNotNone(updated_zwj)
        self.assertEqual(updated_zwj.display_name, zwj_emoji)
        self.assertIn("\u200d", updated_zwj.display_name)
        self.assertNotIn("\u202e", updated_zwj.display_name)

        # Defense-in-depth: legacy DB rows with URLs or angle-bracket email/phone autolinks are filtered out
        for legacy_bad in (
            "https://legacy-evil.example",
            "<support@evil.example>",
            "<+852 9123 4567>",
        ):
            with self.store._connect() as conn:
                conn.execute(
                    "UPDATE user_bindings SET display_name = ? WHERE discord_user_id = ?",
                    (legacy_bad, 9992),
                )
            self.assertNotIn("acgn_u_url", self.store.get_all_bound_display_names())

    def test_hot_backup_gzip_header_uses_clean_db_filename(self):
        info = self.store.create_hot_backup(prefix="manual")
        gz_path = Path(info["path"])
        raw = gz_path.read_bytes()
        # RFC 1952: ID1=0x1f, ID2=0x8b, CM=8, FLG bit 3 (0x08) = FNAME present at byte 10 (NUL-terminated)
        self.assertEqual(raw[:2], b"\x1f\x8b")
        self.assertTrue(raw[3] & 0x08)
        nul_idx = raw.index(b"\x00", 10)
        fname = raw[10:nul_idx].decode("latin-1")
        self.assertEqual(fname, gz_path.name[:-3])
        self.assertTrue(fname.endswith(".db"))
        self.assertNotIn(".tmp", fname)

    def test_bound_display_name_schema_migration(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "legacy.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    """
                    CREATE TABLE user_bindings (
                        discord_user_id INTEGER PRIMARY KEY,
                        acgn_user_id TEXT NOT NULL UNIQUE,
                        acgn_user_name TEXT NOT NULL DEFAULT '',
                        updated_at REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO user_bindings (discord_user_id, acgn_user_id, acgn_user_name, updated_at) VALUES (?, ?, ?, ?)",
                    (12345, "legacy_u1", "old@gmail.com", 1700000000.0),
                )
                conn.commit()
            finally:
                conn.close()

            migrated = SubscriptionStore(db_path, auto_restore_on_startup=False)
            acct = migrated.get_bound_account(12345)
            self.assertIsNotNone(acct)
            self.assertEqual(acct.acgn_user_id, "legacy_u1")
            self.assertEqual(acct.display_name, "")
            updated = migrated.set_bound_display_name(12345, "老玩家")
            self.assertIsNotNone(updated)
            self.assertEqual(updated.display_name, "老玩家")

    def test_get_user_roster_aliases_isolation(self):
        self.store.set_user_roster_pref(1001, "u_a", alias="大佬A")
        self.store.set_user_roster_pref(1001, "u_b", alias="   ")
        self.store.set_user_roster_pref(2002, "u_a", alias="別人的備註")
        self.assertEqual(self.store.get_user_roster_aliases(1001), {"u_a": "大佬A"})
        self.assertEqual(self.store.get_user_roster_aliases(2002), {"u_a": "別人的備註"})
        self.assertEqual(self.store.get_user_roster_aliases(9999), {})


    def test_prune_old_manual_and_pre_round_backups_by_30_day_max_age(self):
        import os, time
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "db_backups"
            bdir.mkdir()
            now = time.time()
            for prefix in ("manual", "pre_round"):
                old_gz = bdir / f"{prefix}_20260101_000000_000.db.gz"
                old_sha = bdir / f"{prefix}_20260101_000000_000.db.gz.sha256"
                fresh_gz = bdir / f"{prefix}_20261218_000000_000.db.gz"
                fresh_sha = bdir / f"{prefix}_20261218_000000_000.db.gz.sha256"
                for fp in (old_gz, old_sha, fresh_gz, fresh_sha):
                    fp.write_bytes(b"stub")
                old_ts = now - 35 * 86400.0
                os.utime(old_gz, (old_ts, old_ts))
                os.utime(old_sha, (old_ts, old_ts))
                pruned = SubscriptionStore._prune_old_backups(bdir, prefix=prefix, retention_days=7)
                self.assertEqual(pruned, 1)
                self.assertFalse(old_gz.exists())
                self.assertFalse(old_sha.exists())
                self.assertTrue(fresh_gz.exists())
                self.assertTrue(fresh_sha.exists())


    def test_prune_manual_and_pre_round_capped_at_30_days_regardless_of_retention_days(self):
        import os, time
        from pathlib import Path
        now = time.time()
        for ret_days in (1, 7, 30, 90):
            with tempfile.TemporaryDirectory() as td:
                bdir = Path(td) / "db_backups"
                bdir.mkdir()
                for prefix in ("manual", "pre_round"):
                    old_gz = bdir / f"{prefix}_20260101_000000_000.db.gz"
                    old_sha = bdir / f"{prefix}_20260101_000000_000.db.gz.sha256"
                    fresh_gz = bdir / f"{prefix}_20261210_000000_000.db.gz"
                    fresh_sha = bdir / f"{prefix}_20261210_000000_000.db.gz.sha256"
                    for fp in (old_gz, old_sha, fresh_gz, fresh_sha):
                        fp.write_bytes(b"stub")
                    old_ts = now - 35 * 86400.0
                    fresh_ts = now - 10 * 86400.0
                    os.utime(old_gz, (old_ts, old_ts))
                    os.utime(old_sha, (old_ts, old_ts))
                    os.utime(fresh_gz, (fresh_ts, fresh_ts))
                    os.utime(fresh_sha, (fresh_ts, fresh_ts))
                pruned = SubscriptionStore.prune_all_backups(bdir, retention_days=ret_days)
                self.assertEqual(len(pruned), 2, f"ret_days={ret_days} should prune both 35-day manual & pre_round")
                for prefix in ("manual", "pre_round"):
                    self.assertFalse((bdir / f"{prefix}_20260101_000000_000.db.gz").exists())
                    self.assertFalse((bdir / f"{prefix}_20260101_000000_000.db.gz.sha256").exists())
                    self.assertTrue((bdir / f"{prefix}_20261210_000000_000.db.gz").exists())

    def test_daily_hot_backup_prunes_expired_manual_and_pre_round_across_prefixes(self):
        import os, time
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "bot.db"
            bdir = Path(td) / "backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            bdir.mkdir(exist_ok=True)
            now = time.time()
            m_info = store.create_hot_backup(prefix="manual", retention_days=90)
            p_info = store.create_hot_backup(prefix="pre_round", retention_days=90)
            old_manual = Path(m_info["path"])
            old_pre = Path(p_info["path"])
            for fp in (old_manual, old_pre):
                os.utime(fp, (now - 40 * 86400.0, now - 40 * 86400.0))
            info = store.create_hot_backup(prefix="daily", retention_days=90)
            self.assertEqual(info["pruned"], 2)
            self.assertFalse(old_manual.exists())
            self.assertFalse(old_pre.exists())

    def test_select_expired_remote_backups_pairs_and_strict_30_day_cap(self):
        from datetime import datetime, timezone
        now_ts = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc).timestamp()
        uris = [
            # daily: 1 fresh (keep), 1 old (expire when retention_days=7)
            "gs://my-bucket/daily_20261217_000000_001.db.gz",
            "gs://my-bucket/daily_20261217_000000_001.db.gz.sha256",
            "gs://my-bucket/daily_20261201_000000_001.db.gz",
            "gs://my-bucket/daily_20261201_000000_001.db.gz.sha256",
            # manual: 1 fresh (10 days old, keep), 1 expired (40 days old, expire even if retention_days=90)
            "gs://my-bucket/manual_20261208_000000_001.db.gz",
            "gs://my-bucket/manual_20261208_000000_001.db.gz.sha256",
            "gs://my-bucket/manual_20261105_000000_001.db.gz",
            "gs://my-bucket/manual_20261105_000000_001.db.gz.sha256",
            # pre_round: 1 expired (45 days old)
            "gs://my-bucket/pre_round_20261101_000000_001.db.gz",
            "gs://my-bucket/pre_round_20261101_000000_001.db.gz.sha256",
            # unrelated file must be ignored
            "gs://my-bucket/README.txt",
        ]
        expired_7 = set(SubscriptionStore.select_expired_remote_backups(uris, now=now_ts, retention_days=7))
        self.assertEqual(
            expired_7,
            {
                "gs://my-bucket/daily_20261201_000000_001.db.gz",
                "gs://my-bucket/daily_20261201_000000_001.db.gz.sha256",
                "gs://my-bucket/manual_20261105_000000_001.db.gz",
                "gs://my-bucket/manual_20261105_000000_001.db.gz.sha256",
                "gs://my-bucket/pre_round_20261101_000000_001.db.gz",
                "gs://my-bucket/pre_round_20261101_000000_001.db.gz.sha256",
            },
        )
        # Even with retention_days=90, manual_ & pre_round_ > 30 days still expire
        expired_90 = set(SubscriptionStore.select_expired_remote_backups(uris, now=now_ts, retention_days=90))
        self.assertEqual(
            expired_90,
            {
                "gs://my-bucket/manual_20261105_000000_001.db.gz",
                "gs://my-bucket/manual_20261105_000000_001.db.gz.sha256",
                "gs://my-bucket/pre_round_20261101_000000_001.db.gz",
                "gs://my-bucket/pre_round_20261101_000000_001.db.gz.sha256",
            },
        )

    def test_select_expired_remote_backups_handles_versioned_uris(self):
        from datetime import datetime, timezone
        now_ts = datetime(2026, 12, 18, 12, 0, 0, tzinfo=timezone.utc).timestamp()
        uris = [
            "gs://my-bucket/manual_20261101_000000_001.db.gz#1700000000000001",
            "gs://my-bucket/manual_20261101_000000_001.db.gz#1700000000000002",
            "gs://my-bucket/manual_20261101_000000_001.db.gz.sha256#1700000000000003",
            "gs://my-bucket/manual_20261215_000000_001.db.gz#1700000000000004",
        ]
        expired = SubscriptionStore.select_expired_remote_backups(uris, now=now_ts, retention_days=7)
        self.assertEqual(
            expired,
            [
                "gs://my-bucket/manual_20261101_000000_001.db.gz",
                "gs://my-bucket/manual_20261101_000000_001.db.gz.sha256",
            ],
        )

    def test_prune_all_backups_cleans_expired_and_excess_pre_restore_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            now = time.time()
            # 建立 6 個近期 pre_restore_ 目錄 + 1 個超過 7 天的舊目錄
            dirs = []
            for i in range(6):
                d = bdir / f"pre_restore_2026121{i}_000000"
                d.mkdir()
                (d / "acgn_bot.db").write_bytes(b"old-db")
                mtime = now - (i + 1) * 3600
                os.utime(d, (mtime, mtime))
                dirs.append(d)
            old_dir = bdir / "pre_restore_20261201_000000"
            old_dir.mkdir()
            (old_dir / "acgn_bot.db").write_bytes(b"expired-db")
            old_mtime = now - 10 * 86400
            os.utime(old_dir, (old_mtime, old_mtime))

            pruned = SubscriptionStore.prune_all_backups(bdir, retention_days=7)
            self.assertIn(old_dir.name, pruned)
            self.assertIn(dirs[5].name, pruned)  # 第 6 新（超過 max_keep=5）應被清除
            self.assertFalse(old_dir.exists())
            self.assertFalse(dirs[5].exists())
            for kept in dirs[:5]:
                self.assertTrue(kept.exists())

    def test_concurrent_prune_all_backups_is_thread_safe(self) -> None:
        import concurrent.futures

        with tempfile.TemporaryDirectory() as td:
            bdir = Path(td) / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            now = time.time()
            for i in range(12):
                d = bdir / f"pre_restore_202612{i:02d}_000000"
                d.mkdir()
                (d / "acgn_bot.db").write_bytes(b"old")
                mtime = now - (i + 1) * 86400
                os.utime(d, (mtime, mtime))
                f = bdir / f"manual_202612{i:02d}_000000.db.gz"
                f.write_bytes(b"gz")
                os.utime(f, (mtime, mtime))

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                futs = [ex.submit(SubscriptionStore.prune_all_backups, bdir, retention_days=7) for _ in range(4)]
                results = [f.result() for f in futs]

            remaining_dirs = list(bdir.glob("pre_restore_*"))
            self.assertLessEqual(len(remaining_dirs), 5)
            self.assertGreaterEqual(sum(len(r) for r in results), 7)

    def test_concurrent_same_millisecond_hot_backups_do_not_collide(self) -> None:
        import concurrent.futures
        from unittest.mock import patch
        import storage as storage_mod

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "prod.db"
            bdir = Path(td) / "backups"
            store = SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=False)
            store.upsert_price_alert(1001, 101, "c1", "公司1", 10, 10)

            frozen_ts = 1766000000.123
            with (
                patch.object(storage_mod.time, "time", return_value=frozen_ts),
                patch.object(storage_mod.time, "strftime", return_value="20261218_120000"),
            ):
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                    futs = [
                        ex.submit(store.create_hot_backup, prefix="manual", retention_days=7)
                        for _ in range(4)
                    ]
                    infos = [f.result() for f in futs]

            filenames = [info["filename"] for info in infos]
            self.assertEqual(len(set(filenames)), 4)
            for info in infos:
                self.assertTrue(Path(info["path"]).is_file())
                self.assertTrue(Path(info["sha256_path"]).is_file())
                self.assertIsNotNone(SubscriptionStore._REMOTE_BACKUP_NAME_RE.match(info["filename"]))

    def test_startup_cleans_stale_tmp_and_prunes_corrupted_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            bdir.mkdir(parents=True, exist_ok=True)
            stale1 = bdir / ".daily_20261218_000000_000_abcd1234.db.tmp"
            stale2 = bdir / ".daily_20261218_000000_000_abcd1234.db.gz.tmp"
            stale1.write_bytes(b"partial")
            stale2.write_bytes(b"partial")

            store = SubscriptionStore(db_path, backup_dir=bdir)
            self.assertFalse(stale1.exists())
            self.assertFalse(stale2.exists())

            # 建立 7 個 corrupted 隔離目錄，驗證保留最新 5 份
            croot = bdir / "corrupted"
            croot.mkdir(parents=True, exist_ok=True)
            now = time.time()
            for i in range(7):
                d = croot / f"20261218_00000{i}_100"
                d.mkdir()
                (d / "acgn_bot.db").write_bytes(b"bad")
                ts = now - i * 60
                os.utime(d, (ts, ts))
            pruned = SubscriptionStore.prune_all_backups(bdir, retention_days=7)
            self.assertEqual(len([x for x in pruned if x.startswith("corrupted/")]), 2)
            self.assertEqual(len(list(croot.iterdir())), 5)

    def test_backup_anomaly_and_restore_age_and_extract_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            info = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIn("duration_sec", info)
            self.assertIsNone(info["prune_skipped_reason"])

            # 驗證異常體積驟降檢查會觸發暫停清理
            big_prev = bdir / "daily_20261210_000000_000_aaaa1111.db.gz"
            big_prev.write_bytes(b"x" * 20000)
            reason = SubscriptionStore._check_backup_prune_anomaly(
                bdir,
                newest_path=Path(info["path"]),
                newest_size=1000,
                core_records=0,
            )
            self.assertIsNotNone(reason)
            big_prev.unlink()

            # 驗證解壓大小上限保護
            orig_cap = SubscriptionStore._MAX_BACKUP_EXTRACT_BYTES
            try:
                SubscriptionStore._MAX_BACKUP_EXTRACT_BYTES = 128
                ok, detail = store._verify_and_extract_backup(Path(info["path"]), bdir / ".cap_test.tmp")
                self.assertFalse(ok)
                self.assertIn("size limit", detail)
            finally:
                SubscriptionStore._MAX_BACKUP_EXTRACT_BYTES = orig_cap

            # 驗證啟動自動還原會附帶 backup_age_sec
            db_path.write_bytes(b"corrupted-not-sqlite")
            restored = SubscriptionStore(db_path, backup_dir=bdir, auto_restore_on_startup=True)
            self.assertIsNotNone(restored.last_restore_info)
            self.assertIn("backup_age_sec", restored.last_restore_info)
            self.assertGreaterEqual(float(restored.last_restore_info["backup_age_sec"]), 0.0)

    def test_core_record_tables_match_schema_and_count_accurately(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            with self._open_db(db_path) as conn:
                tables = {
                    str(r[0])
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }
                for tbl in SubscriptionStore._CORE_RECORD_TABLES:
                    self.assertIn(tbl, tables, f"Core table {tbl} missing from schema")
                self.assertEqual(SubscriptionStore._count_core_records_conn(conn), 0)

            store.bind_account(1001, "uid_1", "Alice")
            store.upsert_price_alert(1001, 2001, "c1", "Comp1", 100.0, 5.0)
            store.add_target_price_alert(1001, 2001, "c1", "Comp1", "lastPrice", "above", 120)
            with self._open_db(db_path) as conn:
                self.assertEqual(SubscriptionStore._count_core_records_conn(conn), 3)

    def test_backup_prune_hold_persists_across_second_anomaly_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            store.bind_account(1001, "uid_1", "Alice")
            store.upsert_price_alert(1001, 2001, "c1", "Comp1", 100.0, 5.0)

            # 1. 先建立一份健康備份（同時建立健康基準），再放一份 15 天前的舊健康備份
            healthy_1 = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(healthy_1["prune_skipped_reason"])
            self.assertIsNone(store.is_backup_prune_held())

            old_healthy = bdir / "daily_20261101_000000_000_old00001.db.gz"
            old_healthy.write_bytes(Path(healthy_1["path"]).read_bytes())
            old_ts = time.time() - 15 * 86400
            os.utime(old_healthy, (old_ts, old_ts))

            # 2. 模擬資料庫關鍵資料表異常歸零 -> 第 1 次異常備份觸發持久化保護鎖
            with self._open_db(db_path) as conn:
                conn.execute("DELETE FROM user_bindings")
                conn.execute("DELETE FROM price_alerts")
                conn.commit()
            anom_1 = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(anom_1["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())
            self.assertTrue(old_healthy.exists())

            # 3. 第 2 次相同異常備份仍應比對健康基準，不可解除鎖或刪除舊健康備份
            anom_2 = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(anom_2["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())
            self.assertTrue(old_healthy.exists())

            # 4. 模擬服務重啟後的 recent_daily 路徑直接呼叫 prune_expired_backups，仍不可刪除舊健康備份
            restarted_store = SubscriptionStore(db_path, backup_dir=bdir)
            self.assertIsNotNone(restarted_store.is_backup_prune_held())
            pruned_while_held = restarted_store.prune_expired_backups(retention_days=7)
            self.assertEqual(pruned_while_held, [])
            self.assertTrue(old_healthy.exists())

            # 5. 恢復資料並建立健康備份後，自動解除保護鎖並恢復正常過期清理
            restarted_store.bind_account(1001, "uid_1", "Alice")
            restarted_store.upsert_price_alert(1001, 2001, "c1", "Comp1", 100.0, 5.0)
            healthy_2 = restarted_store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(healthy_2["prune_skipped_reason"])
            self.assertIsNone(restarted_store.is_backup_prune_held())
            self.assertFalse(old_healthy.exists())

    def test_prune_hold_fail_closed_on_invalid_metadata_or_missing_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            store.bind_account(1001, "uid_1", "Alice")
            healthy_1 = store.create_hot_backup(prefix="daily", retention_days=7)

            old_healthy = bdir / "daily_20261101_000000_000_old00002.db.gz"
            old_healthy.write_bytes(Path(healthy_1["path"]).read_bytes())
            old_ts = time.time() - 15 * 86400
            os.utime(old_healthy, (old_ts, old_ts))

            hold_file = bdir / SubscriptionStore._PRUNE_HOLD_FILENAME
            # 合法 JSON 但缺少有效 reason / 非 dict 皆必須 fail-closed
            for bad_payload in ("{}", '{"reason": "   "}', '["not-a-dict"]', "{broken-json"):
                hold_file.write_text(bad_payload, encoding="utf-8")
                self.assertIsNotNone(SubscriptionStore.get_backup_prune_hold(bdir))
                self.assertEqual(store.prune_expired_backups(retention_days=7), [])
                self.assertTrue(old_healthy.exists())

            # 保護鎖存在但健康基準檔遺失或損壞時，即使新備份體積未低於 70% 也不可自動解除保護鎖
            base_file = bdir / SubscriptionStore._HEALTHY_BASELINE_FILENAME
            base_file.unlink(missing_ok=True)
            with self._open_db(db_path) as conn:
                conn.execute("DELETE FROM user_bindings")
                conn.commit()
            info_missing_base = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(info_missing_base["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())
            self.assertTrue(old_healthy.exists())

            # 健康基準檔為損壞/無效數值時亦禁止解除保護鎖
            base_file.write_text('{"filename": "", "size_bytes": 0, "core_records": -1}', encoding="utf-8")
            info_bad_base = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(info_bad_base["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())
            self.assertTrue(old_healthy.exists())

    def test_first_baseline_migration_probes_previous_backup_core_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            store.bind_account(1001, "uid_1", "Alice")
            store.upsert_price_alert(1001, 2001, "c1", "Comp1", 100.0, 5.0)
            prev = store.create_hot_backup(prefix="daily", retention_days=7)

            # 模擬從舊版升級：尚無 .backup_healthy_baseline.json，但目錄有舊健康備份
            base_file = bdir / SubscriptionStore._HEALTHY_BASELINE_FILENAME
            base_file.unlink(missing_ok=True)
            self.assertFalse(base_file.exists())

            # 刪除關鍵資料列（SQLite 檔案大小未必大幅縮水），首次建基準必須探查舊備份 core_records 並攔截
            with self._open_db(db_path) as conn:
                conn.execute("DELETE FROM user_bindings")
                conn.execute("DELETE FROM price_alerts")
                conn.commit()
            anom = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(anom["prune_skipped_reason"])
            self.assertIn("異常歸零", anom["prune_skipped_reason"])
            self.assertFalse(base_file.exists())
            self.assertIsNotNone(store.is_backup_prune_held())
            self.assertTrue(Path(prev["path"]).exists())

    def test_protected_filenames_exempt_from_local_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)
            b1 = store.create_hot_backup(prefix="daily", retention_days=7)
            b2 = store.create_hot_backup(prefix="daily", retention_days=7)
            b3 = store.create_hot_backup(prefix="daily", retention_days=7)
            old_ts = time.time() - 15 * 86400.0
            os.utime(b1["path"], (old_ts, old_ts))
            os.utime(b2["path"], (old_ts - 60, old_ts - 60))

            pruned = store.prune_expired_backups(
                retention_days=7,
                protected_filenames={b1["filename"]},
            )
            self.assertIn(b2["filename"], pruned)
            self.assertNotIn(b1["filename"], pruned)
            self.assertTrue(Path(b1["path"]).exists())
            self.assertFalse(Path(b2["path"]).exists())
            self.assertTrue(Path(b3["path"]).exists())

    def test_partial_core_data_loss_1000_to_1_and_per_table_drop_triggers_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "acgn_bot.db"
            bdir = Path(tmp) / "db_backups"
            store = SubscriptionStore(db_path, backup_dir=bdir)

            # 寫入 1,000 筆 price_alerts 與 20 筆 user_bindings
            with self._open_db(db_path) as conn:
                conn.executemany(
                    """
                    INSERT INTO price_alerts (
                        channel_id, user_id, company_id, company_name,
                        last_price, list_price
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [(1001, 2000 + i, f"c{i}", f"Comp{i}", 100, 100) for i in range(1000)],
                )
                conn.commit()
            for i in range(20):
                store.bind_account(3000 + i, f"uid_{i}", f"User{i}")

            healthy_1 = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(healthy_1["prune_skipped_reason"])
            self.assertEqual(healthy_1["core_records"], 1020)

            old_healthy = bdir / "daily_20261101_000000_000_old1000.db.gz"
            old_healthy.write_bytes(Path(healthy_1["path"]).read_bytes())
            old_ts = time.time() - 15 * 86400.0
            os.utime(old_healthy, (old_ts, old_ts))

            # 1. 模擬 1,000 筆驟降至 1 筆（未執行 VACUUM，SQLite 檔大小幾乎不變）
            with self._open_db(db_path) as conn:
                conn.execute("DELETE FROM price_alerts WHERE company_id != 'c0'")
                conn.execute("DELETE FROM user_bindings")
                conn.commit()
            anom_partial = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertEqual(anom_partial["core_records"], 1)
            self.assertIsNotNone(anom_partial["prune_skipped_reason"])
            self.assertIn("驟降", anom_partial["prune_skipped_reason"])
            self.assertIsNotNone(store.is_backup_prune_held())
            self.assertTrue(old_healthy.exists())
            # 健康基準不可被這份殘缺備份覆蓋
            base_after = SubscriptionStore._read_backup_healthy_baseline(bdir)
            self.assertEqual(base_after["filename"], healthy_1["filename"])
            self.assertEqual(base_after["core_records"], 1020)

            # 2. 模擬單一核心表（user_bindings）由 20 歸零，但總筆數仍有 1,000 筆 -> 逐表檢查仍須攔截
            with self._open_db(db_path) as conn:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO price_alerts (
                        channel_id, user_id, company_id, company_name,
                        last_price, list_price
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [(1001, 2000 + i, f"c{i}", f"Comp{i}", 100, 100) for i in range(1000)],
                )
                conn.commit()
            anom_single_tbl = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertEqual(anom_single_tbl["core_records"], 1000)
            self.assertIsNotNone(anom_single_tbl["prune_skipped_reason"])
            self.assertIn("user_bindings", anom_single_tbl["prune_skipped_reason"])
            self.assertTrue(old_healthy.exists())


    def test_round_cleanup_after_pre_round_backup_does_not_trigger_false_prune_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)

            # 1. 賽季中：建立跨賽季核心資料（user_bindings=20）與大量賽季訂閱（price_alerts=200、scheduled_subs=30）
            for i in range(20):
                store.bind_account(5000 + i, f"acgn_u_{i}", f"User {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 1000 + i, f"comp_{i}", f"Comp {i}", 100, 100) for i in range(200)],
                )
                conn.executemany(
                    "INSERT INTO scheduled_subs (channel_id, user_id, company_id, company_name, interval_minutes) VALUES (?, ?, ?, ?, ?)",
                    [(100, 1000 + i, f"scomp_{i}", f"SComp {i}", 60) for i in range(30)],
                )

            # 2. 換季前建立 pre_round 備份成為舊賽季健康基準
            pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b["prune_skipped_reason"])
            self.assertIsNone(store.is_backup_prune_held())

            # 3. 執行正常換季清理（清空所有賽季訂閱表，保留 user_bindings）
            cleanup_stats = store.cleanup_for_new_round("round_old", "round_new", "新賽季")
            self.assertEqual(cleanup_stats["deleted_price_alerts"], 200)
            self.assertEqual(cleanup_stats["deleted_scheduled"], 30)
            self.assertEqual(cleanup_stats["kept_bindings"], 20)

            # 4. 換季後首次日備份不應誤觸發保護鎖，且應更新健康基準並消費換季標記
            daily_b = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(daily_b["prune_skipped_reason"])
            self.assertIsNone(store.is_backup_prune_held())
            self.assertIsNone(store._read_backup_round_reset(bdir))

            # 5. 新賽季累積訂閱後，若非換季情境下無故清空 price_alerts，仍必須觸發保護鎖
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 2000 + i, f"ncomp_{i}", f"NComp {i}", 100, 100) for i in range(20)],
                )
            mid_b = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNone(mid_b["prune_skipped_reason"])
            with store._connect() as conn:
                conn.execute("DELETE FROM price_alerts")
            bad_mid_b = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(bad_mid_b["prune_skipped_reason"])
            self.assertIn("price_alerts", str(bad_mid_b["prune_skipped_reason"]))
            self.assertIsNotNone(store.is_backup_prune_held())

            # 6. 若換季清理後跨賽季核心表 user_bindings 異常歸零，仍必須觸發保護鎖
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 3000 + i, f"rcomp_{i}", f"RComp {i}", 100, 100) for i in range(20)],
                )
            store.clear_backup_prune_hold(bdir)
            pre_b2 = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b2["prune_skipped_reason"])
            store.cleanup_for_new_round("round_new", "round_3", "第三賽季")
            with store._connect() as conn:
                conn.execute("DELETE FROM user_bindings")
            bad_post_round = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(bad_post_round["prune_skipped_reason"])
            self.assertIn("跨賽季核心資料表", str(bad_post_round["prune_skipped_reason"]))
            self.assertIsNotNone(store.is_backup_prune_held())


    def test_round_reset_marker_write_failure_is_reported_and_expected_floor_enforced(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "backups"
            store = SubscriptionStore(Path(tmp) / "test.db", backup_dir=bdir)
            for i in range(10):
                store.bind_account(7000 + i, f"u_{i}", f"U {i}")
            with store._connect() as conn:
                conn.executemany(
                    "INSERT INTO price_alerts (channel_id, user_id, company_id, company_name, last_price, list_price) VALUES (?, ?, ?, ?, ?, ?)",
                    [(100, 7000 + i, f"c_{i}", f"C {i}", 100, 100) for i in range(50)],
                )
            pre_b = store.create_hot_backup(prefix="pre_round", retention_days=7)
            self.assertIsNone(pre_b["prune_skipped_reason"])

            # 1. 換季標記寫入失敗必須明確回報 round_reset_marker_written=False（不可靜默忽略）
            with patch.object(store, "_write_backup_round_reset", return_value=False):
                stats_fail = store.cleanup_for_new_round("r1", "r2", "新賽季")
            self.assertFalse(stats_fail["round_reset_marker_written"])

            # 2. 若標記中的 deleted_counts 只記錄刪除 10 筆（前基準有 50 筆），實際卻歸零，仍必須觸發異常
            store.set_meta(store._META_ROUND_RESET_ACTIVE_TOKEN, "tok_partial_floor")
            self.assertTrue(
                store._write_backup_round_reset(
                    bdir,
                    old_round_id="r1",
                    new_round_id="r2",
                    reset_token="tok_partial_floor",
                    deleted_counts={"price_alerts": 10},
                )
            )
            bad_b = store.create_hot_backup(prefix="daily", retention_days=7)
            self.assertIsNotNone(bad_b["prune_skipped_reason"])
            self.assertIn("price_alerts", str(bad_b["prune_skipped_reason"]))


    def test_order_alert_watch_cancel_persistence_migration_and_filter(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            # 1. 驗證 company_daily_prices 舊表缺少 observed_ts_ms 時（即使 order_alerts 由新表建立已含 watch_cancel）仍會回填 last_ts_ms
            legacy_price_db = Path(tmpdir) / "legacy_daily_price.db"
            with self._open_db(legacy_price_db) as conn:
                conn.execute(
                    """
                    CREATE TABLE company_daily_prices (
                        company_id TEXT NOT NULL,
                        day_ms INTEGER NOT NULL,
                        open_price REAL NOT NULL,
                        high_price REAL NOT NULL,
                        low_price REAL NOT NULL,
                        close_price REAL NOT NULL,
                        last_ts_ms INTEGER NOT NULL,
                        source TEXT NOT NULL DEFAULT 'snapshot',
                        PRIMARY KEY (company_id, day_ms)
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO company_daily_prices (company_id, day_ms, open_price, high_price, low_price, close_price, last_ts_ms, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("compP", 1700000000000, 100.0, 120.0, 95.0, 110.0, 1700012345000, "snapshot"),
                )
            p_store = SubscriptionStore(legacy_price_db)
            with self._open_db(legacy_price_db) as conn:
                raw_p_obs = conn.execute(
                    "SELECT observed_ts_ms FROM company_daily_prices WHERE company_id = ?",
                    ("compP",),
                ).fetchone()[0]
            self.assertEqual(raw_p_obs, 1700012345000)

            # 2. 建立舊版缺少 watch_cancel 欄位的 order_alerts 表（且 company_daily_prices 已含 observed_ts_ms=0 紀錄），驗證遷移互不干擾
            db_path = Path(tmpdir) / "legacy_cancel.db"
            with self._open_db(db_path) as conn:
                conn.execute(
                    """
                    CREATE TABLE order_alerts (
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
                    "INSERT INTO order_alerts (channel_id, user_id, company_id, company_name, watch_type, seen_order_ids) VALUES (?, ?, ?, ?, ?, ?)",
                    (9001, 101, "compA", "公司A", "buy", "[]"),
                )
                conn.execute(
                    """
                    CREATE TABLE company_daily_prices (
                        company_id TEXT NOT NULL,
                        day_ms INTEGER NOT NULL,
                        open_price REAL NOT NULL,
                        high_price REAL NOT NULL,
                        low_price REAL NOT NULL,
                        close_price REAL NOT NULL,
                        last_ts_ms INTEGER NOT NULL,
                        observed_ts_ms INTEGER NOT NULL DEFAULT 0,
                        source TEXT NOT NULL DEFAULT 'official',
                        PRIMARY KEY (company_id, day_ms)
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO company_daily_prices (company_id, day_ms, open_price, high_price, low_price, close_price, last_ts_ms, observed_ts_ms, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ("compA", 1700000000000, 100.0, 110.0, 90.0, 105.0, 1700099999000, 0, "official"),
                )
            store = SubscriptionStore(db_path)
            subs = store.list_all_order_alerts()
            self.assertEqual(len(subs), 1)
            self.assertFalse(subs[0].watch_cancel)
            # order_alerts 遷移不應跨表改寫已具備 observed_ts_ms 欄位的 company_daily_prices 原始欄位值
            with self._open_db(db_path) as conn:
                raw_a_obs = conn.execute(
                    "SELECT observed_ts_ms FROM company_daily_prices WHERE company_id = ?",
                    ("compA",),
                ).fetchone()[0]
            self.assertEqual(raw_a_obs, 0)

            # 開啟撤單追蹤並新增另一位未指定 watch_cancel（預設為 False）的使用者
            store.upsert_order_alert(9001, 101, "compA", "公司A", watch_type="buy", watch_cancel=True)
            store.upsert_order_alert(9001, 202, "compA", "公司A", watch_type="both")
            by_uid = {s.user_id: s for s in store.list_channel_order_alerts(9001)}
            self.assertTrue(by_uid[101].watch_cancel)
            self.assertFalse(by_uid[202].watch_cancel)

            # 未傳入 watch_cancel（如面板快速訂閱按鈕、新創自動轉追蹤擴大為 both）時，必須保留既有的 watch_cancel=True
            store.upsert_order_alert(9001, 101, "compA", "公司A", watch_type="both")
            by_uid_preserved = {s.user_id: s for s in store.list_channel_order_alerts(9001)}
            self.assertEqual(by_uid_preserved[101].watch_type, "both")
            self.assertTrue(by_uid_preserved[101].watch_cancel)

            # get_user_all_subscriptions 也必須帶出 watch_cancel
            u101_subs = store.get_user_all_subscriptions(101)
            self.assertTrue(u101_subs["order"][0].watch_cancel)

            # filter_active_recipients_for_event 對 cancel: 與 catchup_overflow:cancel: 須同時檢查 watch_cancel=1 與 watch_type 方向
            store.upsert_order_alert(9001, 303, "compA", "公司A", watch_type="buy", watch_cancel=True)
            store.upsert_order_alert(9001, 404, "compA", "公司A", watch_type="sell", watch_cancel=True)
            self.assertEqual(
                store.filter_active_recipients_for_event("cancel:compA:buy:log1", 9001, [101, 202, 303, 404]),
                [101, 303],
            )
            self.assertEqual(
                store.filter_active_recipients_for_event("cancel:compA:sell:log2", 9001, [101, 202, 303, 404]),
                [101, 404],
            )
            self.assertEqual(
                store.filter_active_recipients_for_event("cancel:compA:unknown:log3", 9001, [101, 202, 303, 404]),
                [101],
            )
            self.assertEqual(
                store.filter_active_recipients_for_event("catchup_overflow:cancel:compA:buy:1:log1", 9001, [101, 202, 303, 404]),
                [101, 303],
            )
            self.assertEqual(
                store.filter_active_recipients_for_event("catchup_overflow:cancel:compA:sell:1:log2", 9001, [101, 202, 303, 404]),
                [101, 404],
            )
            # 向下相容舊版 3 段／5 段式無方向鍵
            self.assertEqual(
                store.filter_active_recipients_for_event("cancel:compA:log1", 9001, [101, 202]),
                [101],
            )
            self.assertEqual(
                store.filter_active_recipients_for_event("catchup_overflow:cancel:compA:1:log1", 9001, [101, 202]),
                [101],
            )

            # 變更追蹤方向（例如 buy -> sell，仍維持 watch_cancel=True）時，應即時修剪不再追蹤方向的 pending 撤單與超額摘要，保留相符方向
            store.mark_notification_delivery(
                "cancel:compA:buy:log_dir_buy",
                9001,
                "pending",
                payload_json=json.dumps({"recipient_user_ids": [303]}),
            )
            store.mark_notification_delivery(
                "catchup_overflow:cancel:compA:buy:1:log_dir_buy",
                9001,
                "pending",
                payload_json=json.dumps({"recipient_user_ids": [303]}),
            )
            store.mark_notification_delivery(
                "cancel:compA:sell:log_dir_sell",
                9001,
                "pending",
                payload_json=json.dumps({"recipient_user_ids": [303]}),
            )
            store.upsert_order_alert(9001, 303, "compA", "公司A", watch_type="sell", watch_cancel=True)
            self.assertFalse(store.has_pending_delivery("cancel:compA:buy:log_dir_buy"))
            self.assertFalse(store.has_pending_delivery("catchup_overflow:cancel:compA:buy:1:log_dir_buy"))
            self.assertTrue(store.has_pending_delivery("cancel:compA:sell:log_dir_sell"))
            self.assertTrue(store.remove_order_alert(9001, 303, "compA"))
            self.assertTrue(store.remove_order_alert(9001, 404, "compA"))

            # 明確關閉 watch_cancel=False 時，應立即清理 cancel: / catchup_overflow:cancel: pending，但保留 order: pending
            store.mark_notification_delivery(
                "cancel:compA:log_toggle",
                9001,
                "pending",
                payload_json=json.dumps({"recipient_user_ids": [101]}),
            )
            store.mark_notification_delivery(
                "catchup_overflow:cancel:compA:1:log_toggle",
                9001,
                "pending",
                payload_json=json.dumps({"recipient_user_ids": [101]}),
            )
            store.mark_notification_delivery(
                "order:compA:ord_keep",
                9001,
                "pending",
                payload_json=json.dumps({"recipient_user_ids": [101]}),
            )
            store.upsert_order_alert(9001, 101, "compA", "公司A", watch_type="both", watch_cancel=False)
            self.assertFalse(store.has_pending_delivery("cancel:compA:log_toggle"))
            self.assertFalse(store.has_pending_delivery("catchup_overflow:cancel:compA:1:log_toggle"))
            self.assertTrue(store.has_pending_delivery("order:compA:ord_keep"))

            # 重新開啟後再完整退訂，應一併清理 order: 與 cancel: pending 佇列
            store.upsert_order_alert(9001, 101, "compA", "公司A", watch_type="buy", watch_cancel=True)
            store.mark_notification_delivery(
                "cancel:compA:log1",
                9001,
                "pending",
                payload_json=json.dumps({"recipient_user_ids": [101]}),
            )
            self.assertTrue(store.remove_order_alert(9001, 101, "compA"))
            self.assertFalse(store.has_pending_delivery("cancel:compA:log1"))
            self.assertFalse(store.has_pending_delivery("order:compA:ord_keep"))

if __name__ == "__main__":
    unittest.main()