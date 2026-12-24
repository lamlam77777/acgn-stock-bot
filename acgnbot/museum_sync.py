"""ACGNStockBot 歷史博物館賽季同步、快取預熱與公告排程 Mixin（Phase 9）。

抽出原 ``bot.py`` 內 17 個歷史博物館基準遷移、驗證快取、本地磁碟預熱與
``sites.ts`` 自動更新／公告發送方法，遵循嚴格單向相依原則（執行期禁止
``import bot``），並透過 ``install(...)`` 注入動態常數與建構器委派函式，
以完整保留測試對 ``bot_mod`` 的 monkeypatch 相容性。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import json
import time
from typing import TYPE_CHECKING, Any

import discord

from acgnbot.config import (
    MUSEUM_PREFETCH_DELAY_SEC as _DEFAULT_MUSEUM_PREFETCH_DELAY_SEC,
    MUSEUM_PREFETCH_ENABLED as _DEFAULT_MUSEUM_PREFETCH_ENABLED,
    MUSEUM_SITES_CHECK_HOURS as _DEFAULT_MUSEUM_SITES_CHECK_HOURS,
)
from acgnbot.formatting import build_allowed_mentions, format_mentions
from acgnbot.logsetup import log
from acgnbot.museum import (
    MuseumTop3View as _default_museum_top3_view_cls,
    build_museum_top3_embeds as _default_build_museum_top3_embeds,
)

if TYPE_CHECKING:
    from typing import Protocol
    from acgnbot.protocols import BotHost

    class _MuseumSyncHost(BotHost, Protocol):
        def _complete_announced_museum_round(self, announced_key: str, remaining_queue: list[dict]) -> None: ...
        async def _flush_pending_museum_announcement(self, *, prefetched: dict[str, tuple[list[dict], dict[str, str]]] | None = None) -> bool: ...
        def _get_museum_cache_lock(self) -> asyncio.Lock: ...
        def _load_pending_museum_announcements(self) -> list[dict]: ...
        def _load_silent_museum_baseline_keys(self) -> set[str]: ...
        def _load_verified_museum_round_keys(self) -> set[str] | None: ...
        async def _migrate_legacy_museum_baseline(self, *, legacy_overdue: bool = False) -> None: ...
        async def _run_museum_disk_prefetch(self, initial_delay: float = 20.0) -> None: ...
        def _save_pending_museum_announcements(self, queue: list[dict]) -> None: ...
        @staticmethod
        def _serialize_pending_museum_announcements(queue: list[dict]) -> str: ...
        def is_museum_prefetch_running(self) -> bool: ...
        def start_museum_prefetch(self, initial_delay: float = 20.0) -> bool: ...

_build_museum_top3_embeds: Callable[..., Any] = _default_build_museum_top3_embeds
_museum_top3_view_cls: Callable[..., Any] = _default_museum_top3_view_cls
_get_museum_prefetch_enabled: Callable[[], bool] = lambda: _DEFAULT_MUSEUM_PREFETCH_ENABLED
_get_museum_prefetch_delay_sec: Callable[[], float] = lambda: _DEFAULT_MUSEUM_PREFETCH_DELAY_SEC
_get_museum_sites_check_hours: Callable[[], int] = lambda: _DEFAULT_MUSEUM_SITES_CHECK_HOURS


def install(
    *,
    build_museum_top3_embeds: Callable[..., Any],
    museum_top3_view_cls: Callable[..., Any],
    get_museum_prefetch_enabled: Callable[[], bool],
    get_museum_prefetch_delay_sec: Callable[[], float],
    get_museum_sites_check_hours: Callable[[], int],
) -> None:
    """由 bot.py 啟動階段注入動態常數讀取器與 Top3 建構器委派函式。"""
    global _build_museum_top3_embeds
    global _museum_top3_view_cls
    global _get_museum_prefetch_enabled
    global _get_museum_prefetch_delay_sec
    global _get_museum_sites_check_hours
    _build_museum_top3_embeds = build_museum_top3_embeds
    _museum_top3_view_cls = museum_top3_view_cls
    _get_museum_prefetch_enabled = get_museum_prefetch_enabled
    _get_museum_prefetch_delay_sec = get_museum_prefetch_delay_sec
    _get_museum_sites_check_hours = get_museum_sites_check_hours


class MuseumSyncMixin:
    """ACGNStockBot 歷史博物館驗證基準、本地快取預熱與自動更新同步 Mixin。"""

    async def _migrate_legacy_museum_baseline(self: _MuseumSyncHost, *, legacy_overdue: bool = False) -> None:
        """從舊版升級且尚未建立已驗證基準時，逐期驗證舊展示快取所有賽季再凍結基準。"""
        if self._museum_migration_lock is None:
            self._museum_migration_lock = asyncio.Lock()
        async with self._museum_migration_lock:
            existing_verified = await self._run_db(self._load_verified_museum_round_keys)
            if existing_verified is not None:
                return
            prev_cached = await self._run_db(self._load_json_meta, "cache_museum_rounds")
            prev_valid = [
                r
                for r in prev_cached
                if isinstance(r, dict) and str(r.get("round") or "").strip()
            ]
            if not prev_valid:
                return

            if not legacy_overdue:
                raw_legacy_due = (await self._run_db(self.store.get_meta, "museum_refresh_due_ts") or "").strip()
                if raw_legacy_due:
                    try:
                        legacy_overdue = float(raw_legacy_due) <= time.time()
                    except ValueError:
                        legacy_overdue = False

            prev_valid.sort(key=lambda r: int(r.get("num") or 0), reverse=True)
            latest_key = str(prev_valid[0]["round"]).strip()
            existing_pending = (await self._run_db(self.store.get_meta, "museum_pending_round_key") or "").strip()

            verified_keys: list[str] = []
            unready_keys: list[str] = []
            can_verify = hasattr(self.api, "get_museum_round_companies")

            for cand in prev_valid:
                rkey = str(cand["round"]).strip()
                if not rkey:
                    continue
                if existing_pending and rkey == existing_pending:
                    unready_keys.append(rkey)
                    continue
                if legacy_overdue and rkey == latest_key:
                    unready_keys.append(rkey)
                    continue
                if can_verify:
                    try:
                        cand_companies = await self.api.get_museum_round_companies(rkey, use_cache=False)
                    except Exception as exc:
                        log.info(
                            "舊版博物館快取遷移時賽季 %s 站點資料尚未就緒（%s），排除於基準並轉為待重試。",
                            rkey,
                            exc,
                        )
                        unready_keys.append(rkey)
                        continue
                    if not cand_companies:
                        log.info(
                            "舊版博物館快取遷移時賽季 %s 公司清單為空，排除於基準並轉為待重試。",
                            rkey,
                        )
                        unready_keys.append(rkey)
                        continue
                verified_keys.append(rkey)

            verified_clean = sorted({str(k).strip() for k in verified_keys if str(k).strip()})
            verified_set = set(verified_clean)
            verified_cached_rounds = [
                r for r in prev_valid if str(r.get("round") or "").strip() in verified_set
            ]
            migrate_meta_updates: dict[str, str] = {
                "museum_verified_rounds_json": json.dumps(verified_clean, ensure_ascii=False),
                "cache_museum_rounds": json.dumps(verified_cached_rounds, ensure_ascii=False),
            }
            if not verified_clean and unready_keys:
                silent_keys = [
                    k for k in unready_keys if not (legacy_overdue and k == latest_key)
                ]
                if silent_keys:
                    existing_silent = await self._run_db(self._load_silent_museum_baseline_keys)
                    merged_silent = sorted(
                        existing_silent | {str(k).strip() for k in silent_keys if str(k).strip()}
                    )
                    migrate_meta_updates["museum_silent_baseline_rounds_json"] = (
                        json.dumps(merged_silent, ensure_ascii=False) if merged_silent else ""
                    )
            if unready_keys and not existing_pending:
                migrate_meta_updates["museum_pending_round_key"] = unready_keys[0]
            async with self._get_museum_cache_lock():
                await self._run_db(self.store.set_meta_many, migrate_meta_updates)
                if hasattr(self.api, "_set_museum_cached"):
                    await self.api._set_museum_cached("museum:rounds", verified_cached_rounds, ttl=21600.0)

    def _get_museum_cache_lock(self: _MuseumSyncHost) -> asyncio.Lock:
        if self._museum_cache_lock is None:
            self._museum_cache_lock = asyncio.Lock()
        return self._museum_cache_lock

    async def _preload_museum_rounds(self: _MuseumSyncHost) -> None:
        try:
            # 預載僅更新展示快取，不可覆寫 ETag 檢查專用的已驗證賽季基準；
            # 若從舊版升級且尚未寫入基準，先逐期驗證舊展示快取再凍結基準。
            await self._migrate_legacy_museum_baseline()

            fetched_rounds = await self.api.get_museum_rounds(use_cache=True)
            async with self._get_museum_cache_lock():
                verified_baseline = await self._run_db(self._load_verified_museum_round_keys)
                if verified_baseline is not None:
                    publish_rounds = [
                        r
                        for r in fetched_rounds
                        if isinstance(r, dict) and str(r.get("round") or "").strip() in verified_baseline
                    ]
                else:
                    publish_rounds = fetched_rounds
                    self._museum_rounds_from_preload = True
                await self._run_db(self._save_json_meta, "cache_museum_rounds", publish_rounds)
                self.museum_rounds = publish_rounds
                if hasattr(self.api, "_set_museum_cached"):
                    await self.api._set_museum_cached("museum:rounds", publish_rounds, ttl=21600.0)
            log.info("已載入歷史博物館賽季清單，共 %d 期。", len(self.museum_rounds))
        except Exception as exc:
            log.warning("預載歷史博物館賽季清單失敗: %s", exc)

    async def get_verified_museum_rounds(self: _MuseumSyncHost, *, timeout: float | None = None) -> list[dict]:
        """統一取得已驗證的博物館賽季清單；先核對已驗證基準，且在鎖內重讀最新狀態避免舊快照覆蓋新賽季。"""
        verified_baseline = await self._run_db(self._load_verified_museum_round_keys)
        if verified_baseline is None:
            # 尚未完成首次基準建立或舊版遷移，不可回傳未驗證的記憶體／舊快取清單
            return []

        # 僅在基準非空且記憶體清單與已驗證基準完全一致（無未驗證期別、也無漏掉新期別）時走快速路徑
        if verified_baseline and self.museum_rounds and not self._museum_rounds_from_preload:
            mem_keys = {
                str(r.get("round") or "").strip()
                for r in self.museum_rounds
                if isinstance(r, dict) and str(r.get("round") or "").strip()
            }
            if mem_keys == verified_baseline:
                return self.museum_rounds

        # 先在鎖內重讀最新基準與 SQLite 展示快取，避免空基準短暫競態或舊快照覆蓋新賽季
        async with self._get_museum_cache_lock():
            latest_verified = await self._run_db(self._load_verified_museum_round_keys)
            if latest_verified is None:
                return []
            if not latest_verified:
                # 鎖內再次確認仍為空基準 []（所有賽季資料均尚未就緒），才清空記憶體清單並直接返回
                self.museum_rounds = []
                self._museum_rounds_from_preload = False
                return []
            persisted = await self._run_db(self._load_json_meta, "cache_museum_rounds")
            persisted_filtered = [
                r
                for r in persisted
                if isinstance(r, dict) and str(r.get("round") or "").strip() in latest_verified
            ]
            persisted_keys = {str(r["round"]).strip() for r in persisted_filtered}
            if persisted_keys == latest_verified:
                self.museum_rounds = persisted_filtered
                self._museum_rounds_from_preload = False
                return persisted_filtered

        # 僅當 SQLite 展示快取缺少部分已驗證賽季時才從 API 補抓，並在鎖內以最新基準與最新 SQLite 快取合併
        coro = self.api.get_museum_rounds(use_cache=True)
        fetched = await (asyncio.wait_for(coro, timeout=timeout) if timeout is not None else coro)

        async with self._get_museum_cache_lock():
            latest_verified = await self._run_db(self._load_verified_museum_round_keys)
            if latest_verified is None:
                return []
            if not latest_verified:
                self.museum_rounds = []
                self._museum_rounds_from_preload = False
                if hasattr(self.api, "_set_museum_cached"):
                    await self.api._set_museum_cached("museum:rounds", [], ttl=21600.0)
                return []

            latest_persisted = await self._run_db(self._load_json_meta, "cache_museum_rounds")
            by_key: dict[str, dict] = {}
            for r in fetched:
                if isinstance(r, dict):
                    rk = str(r.get("round") or "").strip()
                    if rk and rk in latest_verified:
                        by_key[rk] = r
            # 以鎖內最新 SQLite 展示快取為優先，避免舊快照覆蓋 ETag 剛提交的新賽季
            for r in latest_persisted:
                if isinstance(r, dict):
                    rk = str(r.get("round") or "").strip()
                    if rk and rk in latest_verified:
                        by_key[rk] = r

            final_rounds = sorted(by_key.values(), key=lambda r: int(r.get("num") or 0), reverse=True)
            self.museum_rounds = final_rounds
            self._museum_rounds_from_preload = False
            await self._run_db(self._save_json_meta, "cache_museum_rounds", final_rounds)
            if hasattr(self.api, "_set_museum_cached"):
                await self.api._set_museum_cached("museum:rounds", final_rounds, ttl=21600.0)
        return final_rounds

    def is_museum_prefetch_running(self: _MuseumSyncHost) -> bool:
        return bool(self._museum_prefetch_task and not self._museum_prefetch_task.done())

    def start_museum_prefetch(self: _MuseumSyncHost, initial_delay: float = 20.0) -> bool:
        """啟動博物館本地磁碟快取背景預熱任務（若已在執行中則回傳 False）。"""
        if self.is_museum_prefetch_running():
            return False
        self._museum_prefetch_state = f"準備中（{int(initial_delay)} 秒後開始）"
        self._museum_prefetch_task = asyncio.create_task(
            self._run_museum_disk_prefetch(initial_delay=initial_delay)
        )
        return True

    async def _run_museum_disk_prefetch(self: _MuseumSyncHost, initial_delay: float = 20.0) -> None:
        """
        背景低速預熱所有歷史賽季的本地壓縮快取（companies / users / wealth）：
        - 由最新賽季往舊賽季逐期檢查，已存於本地磁碟的檔案直接跳過（重啟自動續傳）
        - 單執行緒限流＋寫入磁碟後即時釋放 RAM，確保 1GB RAM VM 零卡頓
        """
        try:
            if initial_delay > 0:
                await asyncio.sleep(initial_delay)
            await self.api.ensure_legacy_museum_disk_cache_pruned()
            rounds = await self.get_verified_museum_rounds()
            if not rounds:
                self._museum_prefetch_state = "查無賽季清單"
                return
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
                    and self.api.has_museum_disk_cache(f"museum:users:v2:{rkey}")
                    and self.api.has_museum_disk_cache(f"museum:wealth:v2:{rkey}")
                )
                if all_cached:
                    done_rounds += 1
                    continue

                self._museum_prefetch_state = f"進行中（已完成 {done_rounds}/{total} 期｜目前 {rkey}）"
                res = await self.api.prefetch_museum_round(
                    rkey, delay_sec=_get_museum_prefetch_delay_sec()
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

    def _load_verified_museum_round_keys(self: _MuseumSyncHost) -> set[str] | None:
        """讀取已通過資料驗證的博物館賽季基準清單；未初始化時回傳 None。"""
        raw = (self.store.get_meta("museum_verified_rounds_json") or "").strip()
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except Exception as exc:
            log.warning("博物館已驗證賽季基準 JSON 解析失敗，將重新建立基準: %s", exc)
            return None
        if not isinstance(parsed, list):
            return None
        return {str(x).strip() for x in parsed if isinstance(x, str) and str(x).strip()}

    def _save_verified_museum_round_keys(self: _MuseumSyncHost, keys: list[str] | set[str]) -> None:
        """持久化已通過資料驗證的博物館賽季基準鍵清單（去重並穩定排序）。"""
        cleaned = sorted({str(x).strip() for x in keys if str(x).strip()})
        self.store.set_meta("museum_verified_rounds_json", json.dumps(cleaned, ensure_ascii=False))

    def _load_silent_museum_baseline_keys(self: _MuseumSyncHost) -> set[str]:
        """讀取初始化全面故障時需靜默補齊基準（不重複公告）的賽季鍵集合。"""
        raw = (self.store.get_meta("museum_silent_baseline_rounds_json") or "").strip()
        if not raw:
            return set()
        try:
            parsed = json.loads(raw)
        except Exception:
            return set()
        if not isinstance(parsed, list):
            return set()
        return {str(x).strip() for x in parsed if isinstance(x, str) and str(x).strip()}

    def _save_silent_museum_baseline_keys(self: _MuseumSyncHost, keys: list[str] | set[str]) -> None:
        """持久化初始化需靜默補齊基準的賽季鍵清單；清空時寫回空字串。"""
        cleaned = sorted({str(x).strip() for x in keys if str(x).strip()})
        self.store.set_meta(
            "museum_silent_baseline_rounds_json",
            json.dumps(cleaned, ensure_ascii=False) if cleaned else "",
        )

    def _load_pending_museum_announcements(self: _MuseumSyncHost) -> list[dict]:
        """讀取持久化待發送博物館公告佇列（相容舊版單一 dict 格式）。"""
        raw = (self.store.get_meta("museum_pending_announce_json") or "").strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except Exception as exc:
            log.warning("博物館待發送公告 outbox JSON 解析失敗，已重置異常內容: %s", exc)
            self.store.set_meta("museum_pending_announce_json", "")
            return []
        items = [parsed] if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
        valid: list[dict] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            rkey = str(item.get("round") or "").strip()
            if not rkey or rkey in seen:
                continue
            seen.add(rkey)
            valid.append(item)
        if not valid:
            self.store.set_meta("museum_pending_announce_json", "")
        return valid

    @staticmethod
    def _serialize_pending_museum_announcements(queue: list[dict]) -> str:
        """序列化待發送博物館公告佇列（依 round 去重，空佇列回傳空字串）。"""
        deduped: list[dict] = []
        seen: set[str] = set()
        for item in queue:
            if not isinstance(item, dict):
                continue
            rkey = str(item.get("round") or "").strip()
            if not rkey or rkey in seen:
                continue
            seen.add(rkey)
            deduped.append(item)
        return json.dumps(deduped, ensure_ascii=False) if deduped else ""

    def _save_pending_museum_announcements(self: _MuseumSyncHost, queue: list[dict]) -> None:
        """持久化待發送博物館公告佇列（依 round 去重，空佇列則清除 meta）。"""
        self.store.set_meta("museum_pending_announce_json", self._serialize_pending_museum_announcements(queue))

    def _complete_announced_museum_round(self: _MuseumSyncHost, announced_key: str, remaining_queue: list[dict]) -> None:
        """單一交易移除已送出公告並確保該賽季已記錄於已驗證基準，避免異常中斷後重複公告。"""
        updates: dict[str, str] = {
            "museum_pending_announce_json": self._serialize_pending_museum_announcements(remaining_queue)
        }
        verified = self._load_verified_museum_round_keys()
        if announced_key and (verified is None or announced_key not in verified):
            merged = sorted((verified or set()) | {announced_key})
            updates["museum_verified_rounds_json"] = json.dumps(merged, ensure_ascii=False)
        self.store.set_meta_many(updates)

    async def _flush_pending_museum_announcement(
        self: _MuseumSyncHost,
        *,
        prefetched: dict[str, tuple[list[dict], dict[str, str]]] | None = None,
    ) -> bool:
        """依序補發持久化中的歷史博物館新賽季更新公告（at-least-once 語意：Discord 送達後才從 SQLite outbox 移除）。"""
        queue = await self._run_db(self._load_pending_museum_announcements)
        if not queue:
            return False

        sys_cfg = await self._run_db(self.get_system_notify_config)
        if not sys_cfg:
            log.info("未開啟系統監控通知頻道，略過發送歷史博物館自動更新公告")
            await self._run_db(self._save_pending_museum_announcements, [])
            return False

        ch_id = sys_cfg["channel_id"]
        uid = sys_cfg.get("user_id") or 0
        mention_suffix = f" {format_mentions([uid])}" if uid else ""
        channel = self.get_channel(ch_id) or await self.fetch_channel(ch_id)
        if not isinstance(channel, discord.abc.Messageable):
            raise RuntimeError(f"系統監控頻道 {ch_id} 無法發送訊息")

        sent_any = False
        for idx, latest in enumerate(queue):
            round_key = str(latest["round"])
            if prefetched and round_key in prefetched:
                companies, user_map = prefetched[round_key]
            else:
                companies, user_map = await asyncio.gather(
                    self.api.get_museum_round_companies(round_key, use_cache=True),
                    self.api.get_museum_round_users(round_key, use_cache=True),
                )
            if not companies:
                raise RuntimeError(f"博物館補發公告時公司清單為空 ({round_key})")

            wealth_data: dict | None = None
            if hasattr(self.api, "get_museum_round_wealth_rank"):
                try:
                    wealth_data = await self.api.get_museum_round_wealth_rank(round_key, use_cache=True)
                except Exception as exc:
                    log.warning("博物館自動更新公告讀取玩家財富排行失敗 (%s)，將降級顯示: %s", round_key, exc)

            embeds = _build_museum_top3_embeds(
                latest,
                companies,
                sort_key="totalValue",
                title_prefix="[自動更新] ",
                user_map=user_map,
                wealth_data=wealth_data,
            )
            view = _museum_top3_view_cls(
                latest,
                companies,
                active_tab="totalValue",
                user_map=user_map,
                wealth_data=wealth_data,
                api=self.api,
            )
            await channel.send(
                content=(
                    f"📢 [博物館自動更新] 偵測到歷史博物館已新增 **{latest.get('title') or round_key}**"
                    f"（`{round_key}`），已更新賽季清單與最新一期歷史前 3 名{mention_suffix}"
                ),
                embeds=embeds,
                view=view,
                allowed_mentions=build_allowed_mentions([uid] if uid else []),
            )
            sent_any = True
            await self._run_db(self._complete_announced_museum_round, round_key, queue[idx + 1 :])

        return sent_any

    async def _check_and_run_museum_refresh(self: _MuseumSyncHost, *, force: bool = False) -> bool:
        """透過 ETag 輕量檢查博物館 sites.ts；逐期驗證新賽季資料就緒後才提交快取並可靠發送公告。"""
        now = time.time()
        legacy_due = (await self._run_db(self.store.get_meta, "museum_refresh_due_ts") or "").strip()
        legacy_overdue = False
        if legacy_due:
            try:
                legacy_overdue = float(legacy_due) <= now
            except ValueError:
                legacy_overdue = False
        await self._migrate_legacy_museum_baseline(legacy_overdue=legacy_overdue)
        if legacy_due:
            await self._run_db(self.store.set_meta, "museum_refresh_due_ts", "")

        pending_announce = (await self._run_db(self.store.get_meta, "museum_pending_announce_json") or "").strip()
        if pending_announce:
            raw_last_announce = (await self._run_db(self.store.get_meta, "museum_last_announce_try_ts") or "").strip()
            last_announce_ts: float | None = None
            if raw_last_announce:
                try:
                    last_announce_ts = float(raw_last_announce)
                except ValueError:
                    last_announce_ts = None
            if force or last_announce_ts is None or (now - last_announce_ts) >= 540.0:
                await self._run_db(self.store.set_meta, "museum_last_announce_try_ts", str(int(now)))
                try:
                    flushed = await self._flush_pending_museum_announcement()
                    if flushed:
                        return True
                except Exception as ann_exc:
                    log.warning("補發歷史博物館自動更新公告失敗，將於 10 分鐘後重試: %s", ann_exc)
                    return False

        pending_round_key = (await self._run_db(self.store.get_meta, "museum_pending_round_key") or "").strip()
        raw_last_check = (await self._run_db(self.store.get_meta, "museum_last_sites_check_ts") or "").strip()
        last_check_ts: float | None = None
        if raw_last_check:
            try:
                last_check_ts = float(raw_last_check)
            except ValueError:
                last_check_ts = None

        if not force and last_check_ts is not None:
            min_wait = 540.0 if pending_round_key else max(60.0, _get_museum_sites_check_hours() * 3600.0 - 60.0)
            if (now - last_check_ts) < min_wait:
                return False

        pre_check_memory_rounds = [] if getattr(self, "_museum_rounds_from_preload", False) else list(self.museum_rounds or [])
        saved_etag = (await self._run_db(self.store.get_meta, "museum_sites_etag") or "").strip()
        check_res = await self.api.check_museum_sites_update(etag="" if pending_round_key else saved_etag)
        status = str(check_res.get("status") or "")
        new_etag = str(check_res.get("etag") or "").strip()

        if status == "not_modified":
            await self._run_db(self.store.set_meta, "museum_last_sites_check_ts", str(int(now)))
            if new_etag and new_etag != saved_etag:
                await self._run_db(self.store.set_meta, "museum_sites_etag", new_etag)
            return False

        rounds = check_res.get("rounds") or []
        if not rounds:
            log.warning("博物館 sites.ts 檢查回傳空賽季清單，保留目前快取待下次重試。")
            await self._run_db(self.store.set_meta, "museum_last_sites_check_ts", str(int(now)))
            return False

        verified_baseline = await self._run_db(self._load_verified_museum_round_keys)
        if verified_baseline is not None:
            known_keys = verified_baseline
        else:
            known_keys = {
                str(r["round"]).strip()
                for r in pre_check_memory_rounds
                if isinstance(r, dict) and str(r.get("round") or "").strip()
            }
            if pending_round_key:
                known_keys.discard(pending_round_key)

        # 首次基線：本地尚無任何已驗證／快取賽季且無待驗證新賽季時，逐期驗證後靜默建立基準（未就緒期別不納入基準）
        if verified_baseline is None and not known_keys and not pending_round_key:
            verified_init_rounds: list[dict] = []
            verified_init_keys: list[str] = []
            unready_init_keys: list[str] = []
            for cand in rounds:
                if not isinstance(cand, dict):
                    continue
                rkey = str(cand.get("round") or "").strip()
                if not rkey:
                    continue
                try:
                    cand_companies = await self.api.get_museum_round_companies(rkey, use_cache=False)
                except Exception as init_exc:
                    log.info(
                        "首次建立博物館基線時賽季 %s 站點資料尚未就緒（%s），先排除該期並於 10 分鐘後重試。",
                        rkey,
                        init_exc,
                    )
                    unready_init_keys.append(rkey)
                    continue
                if not cand_companies:
                    log.info(
                        "首次建立博物館基線時賽季 %s 公司清單為空，先排除該期並於 10 分鐘後重試。",
                        rkey,
                    )
                    unready_init_keys.append(rkey)
                    continue
                verified_init_rounds.append(cand)
                verified_init_keys.append(rkey)

            verified_init_clean = sorted({str(k).strip() for k in verified_init_keys if str(k).strip()})
            init_meta_updates: dict[str, str] = {
                "museum_verified_rounds_json": json.dumps(verified_init_clean, ensure_ascii=False),
                "cache_museum_rounds": json.dumps(verified_init_rounds, ensure_ascii=False),
                "museum_last_sites_check_ts": str(int(now)),
            }
            if not verified_init_clean and unready_init_keys:
                existing_silent = await self._run_db(self._load_silent_museum_baseline_keys)
                merged_silent = sorted(
                    existing_silent | {str(k).strip() for k in unready_init_keys if str(k).strip()}
                )
                init_meta_updates["museum_silent_baseline_rounds_json"] = (
                    json.dumps(merged_silent, ensure_ascii=False) if merged_silent else ""
                )
            if not unready_init_keys:
                if new_etag:
                    init_meta_updates["museum_sites_etag"] = new_etag
            else:
                init_meta_updates["museum_pending_round_key"] = unready_init_keys[0]

            async with self._get_museum_cache_lock():
                await self._run_db(self.store.set_meta_many, init_meta_updates)
                self._museum_rounds_from_preload = False
                self.museum_rounds = verified_init_rounds
                if hasattr(self.api, "_set_museum_cached"):
                    await self.api._set_museum_cached("museum:rounds", verified_init_rounds, ttl=21600.0)

            if not unready_init_keys:
                log.info(
                    "首次同步歷史博物館 sites.ts 基線（共 %d 期，最新：%s）",
                    len(verified_init_rounds),
                    verified_init_rounds[0]["round"] if verified_init_rounds else "",
                )
            return False

        # 若有 pending_round_key，即使該賽季已出現在快取中也必須重新驗證；同時收集所有尚未確認的新賽季並依期別由舊到新逐期處理
        target_rounds = [
            r
            for r in rounds
            if (pending_round_key and str(r.get("round") or "") == pending_round_key)
            or str(r.get("round") or "") not in known_keys
        ]
        if not target_rounds:
            # sites.ts 有非新增賽季的調整（例如註解、標題修正或待驗證賽季已被移除／disabled），靜默同步不發公告
            noop_meta_updates: dict[str, str] = {
                "cache_museum_rounds": json.dumps(rounds, ensure_ascii=False),
                "museum_last_sites_check_ts": str(int(now)),
            }
            if verified_baseline is None:
                noop_meta_updates["museum_verified_rounds_json"] = json.dumps(
                    sorted({str(k).strip() for k in known_keys if str(k).strip()}),
                    ensure_ascii=False,
                )
            if new_etag:
                noop_meta_updates["museum_sites_etag"] = new_etag
            if pending_round_key:
                noop_meta_updates["museum_pending_round_key"] = ""
            async with self._get_museum_cache_lock():
                await self._run_db(self.store.set_meta_many, noop_meta_updates)
                self._museum_rounds_from_preload = False
                self.museum_rounds = rounds
                if hasattr(self.api, "_set_museum_cached"):
                    await self.api._set_museum_cached("museum:rounds", rounds, ttl=21600.0)
            return False

        target_rounds.sort(
            key=lambda r: (
                0 if (pending_round_key and str(r.get("round") or "") == pending_round_key) else 1,
                int(r.get("num") or 0),
            )
        )

        verified_rounds: list[dict] = []
        still_pending: list[str] = []
        prefetched: dict[str, tuple[list[dict], dict[str, str]]] = {}

        for cand in target_rounds:
            rkey = str(cand["round"])
            try:
                companies, user_map = await asyncio.gather(
                    self.api.get_museum_round_companies(rkey, use_cache=False),
                    self.api.get_museum_round_users(rkey, use_cache=False),
                )
            except Exception as fetch_exc:
                log.info(
                    "偵測到博物館 sites.ts 新增賽季 %s，但站點資料尚未就緒（%s），將於 10 分鐘後重試。",
                    rkey,
                    fetch_exc,
                )
                still_pending.append(rkey)
                continue

            if not companies:
                log.info(
                    "偵測到博物館 sites.ts 新增賽季 %s，但公司清單仍為空，將於 10 分鐘後重試。",
                    rkey,
                )
                still_pending.append(rkey)
                continue

            verified_rounds.append(cand)
            prefetched[rkey] = (companies, user_map)

        if not verified_rounds:
            pending_meta_updates: dict[str, str] = {
                "museum_pending_round_key": still_pending[0],
                "museum_last_sites_check_ts": str(int(now)),
            }
            if verified_baseline is None and known_keys:
                pending_meta_updates["museum_verified_rounds_json"] = json.dumps(
                    sorted({str(k).strip() for k in known_keys if str(k).strip()}),
                    ensure_ascii=False,
                )
            filtered_known_keys = known_keys - set(still_pending)
            filtered_display_rounds = [
                r for r in rounds if str(r.get("round") or "").strip() in filtered_known_keys
            ]
            async with self._get_museum_cache_lock():
                await self._run_db(self.store.set_meta_many, pending_meta_updates)
                needs_cache_sync = self._museum_rounds_from_preload or self.museum_rounds != filtered_display_rounds
                self._museum_rounds_from_preload = False
                if needs_cache_sync:
                    self.museum_rounds = filtered_display_rounds
                    if hasattr(self.api, "_set_museum_cached"):
                        await self.api._set_museum_cached("museum:rounds", filtered_display_rounds, ttl=21600.0)
            return False

        # 僅將「已驗證通過的賽季 + 既有已確認賽季」寫入正式快取，絕不將尚未就緒的賽季標記為已知
        still_pending_set = set(still_pending)
        verified_keys = {str(r["round"]) for r in verified_rounds}
        committed_keys = (known_keys - still_pending_set) | verified_keys
        committed_rounds = [r for r in rounds if str(r.get("round") or "") in committed_keys]

        silent_baseline_keys = await self._run_db(self._load_silent_museum_baseline_keys)
        announce_rounds = [
            r for r in verified_rounds if str(r.get("round") or "").strip() not in silent_baseline_keys
        ]

        async with self._get_museum_cache_lock():
            cleaned_committed = sorted({str(x).strip() for x in committed_keys if str(x).strip()})
            meta_updates: dict[str, str] = {
                "museum_verified_rounds_json": json.dumps(cleaned_committed, ensure_ascii=False),
                "cache_museum_rounds": json.dumps(committed_rounds, ensure_ascii=False),
                "museum_last_sites_check_ts": str(int(now)),
            }
            if announce_rounds:
                existing_queue = await self._run_db(self._load_pending_museum_announcements)
                meta_updates["museum_pending_announce_json"] = self._serialize_pending_museum_announcements(
                    existing_queue + announce_rounds
                )
            if silent_baseline_keys:
                remaining_silent = sorted({str(x).strip() for x in (silent_baseline_keys - verified_keys) if str(x).strip()})
                meta_updates["museum_silent_baseline_rounds_json"] = (
                    json.dumps(remaining_silent, ensure_ascii=False) if remaining_silent else ""
                )
            if still_pending:
                # 尚有其他新賽季未就緒：保留待重試賽季，且不推進 ETag 以便 10 分鐘後繼續補齊
                meta_updates["museum_pending_round_key"] = still_pending[0]
            else:
                if new_etag:
                    meta_updates["museum_sites_etag"] = new_etag
                if pending_round_key:
                    meta_updates["museum_pending_round_key"] = ""

            # 在單一 SQLite 交易內原子提交公告 outbox、已驗證基準、展示快取與 ETag，防止崩潰造成重複公告
            await self._run_db(self.store.set_meta_many, meta_updates)
            self._museum_rounds_from_preload = False
            self.museum_rounds = committed_rounds
            if hasattr(self.api, "_set_museum_cached"):
                await self.api._set_museum_cached("museum:rounds", committed_rounds, ttl=21600.0)

        log.info(
            "已透過 sites.ts 自動更新歷史博物館清單（共 %d 期），本次驗證新增：%s%s",
            len(committed_rounds),
            ", ".join(str(r["round"]) for r in verified_rounds),
            f"（待部署重試：{', '.join(still_pending)}）" if still_pending else "",
        )
        if _get_museum_prefetch_enabled():
            self.start_museum_prefetch(initial_delay=5.0)

        if announce_rounds:
            await self._run_db(self.store.set_meta, "museum_last_announce_try_ts", str(int(now)))
            try:
                await self._flush_pending_museum_announcement(prefetched=prefetched)
            except Exception as ann_exc:
                log.warning("發送歷史博物館自動更新公告失敗，已保留 outbox 將於 10 分鐘後重試: %s", ann_exc)
        return True
