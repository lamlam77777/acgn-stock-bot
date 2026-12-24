"""ACGNStockBot 新創計畫執行期排程、結算與投資異動快照 Mixin（Phase 8）。

抽出原 ``bot.py`` 內 31 個新創追蹤／到期結算／自動轉追蹤／投資快照方法，
遵循嚴格單向相依原則（執行期禁止 ``import bot``），並透過 ``install(...)``
動態注入 ``_resolve_foundation_user_names`` 讀取器以保留測試 monkeypatch 相容性。
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
import hashlib
import json
import time
from typing import TYPE_CHECKING, Any

import discord

from acgnbot.config import FOUNDATION_EXPIRE_SECONDS
from acgnbot.formatting import (
    _build_push_content,
    build_allowed_mentions,
    _ejson_unix_sec,
    _moegirl_search_link,
    _set_timed_footer,
    fmt_num,
    format_mentions,
    truncate_label,
)
from acgnbot.foundations import (
    _format_foundation_threshold_status,
    _join_foundation_lines_within_limit,
    _resolve_foundation_user_names as _default_resolve_foundation_user_names,
    build_foundation_invest_alert_embed,
    diff_foundation_investments,
    format_auto_follow_summary,
    summarize_foundation_investors,
)
from acgnbot.logsetup import log
from ddp_client import BASE_URL
from storage import SubQuotaExceededError

if TYPE_CHECKING:
    from typing import Protocol
    from acgnbot.protocols import BotHost

    class _FoundationRuntimeHost(BotHost, Protocol):
        @staticmethod
        def _clean_foundation_invest_list(invest_list: list[dict] | None) -> list[dict]: ...
        def _ensure_foundation_end_task(self, fid: str, end_ts: int, record: dict) -> int: ...
        def _ensure_foundation_snapshot_state(self) -> None: ...
        def _flush_dirty_foundation_invest_snapshots(self) -> bool: ...
        def _get_foundation_invest_lock(self, fid: str) -> asyncio.Lock: ...
        def _get_foundation_invest_sub_baselines(self, fid: str) -> dict[str, list[dict]]: ...
        async def _handle_foundation_invest_settlement(self, fid: str, *, cname: str, outcome: str='unknown', company: dict | None=None, picture: str='', end_ts: int=0) -> None: ...
        def _load_foundation_invest_snapshots(self) -> dict[str, list[dict]]: ...
        def _load_foundation_invest_sub_baselines_from_db(self) -> dict[str, dict[str, list[dict]]]: ...
        def _load_tracked_foundations(self) -> dict[str, dict]: ...
        async def _on_realtime_foundation_added(self, foundation: dict) -> None: ...
        async def _on_realtime_foundation_changed(self, foundation: dict, old_invest: list[dict]) -> None: ...
        def _persist_tracked_foundation(self, foundation: dict) -> tuple[str, int, dict] | None: ...
        def _prune_expired_tracked_foundations(self, now_ts: float) -> list[dict]: ...
        def _prune_foundation_invest_sub_baselines(self, fid: str, sub_keys: list[str]) -> bool: ...
        def _remove_foundation_invest_snapshot(self, fid: str) -> bool: ...
        def _remove_tracked_foundation(self, fid: str) -> bool: ...
        def _reschedule_foundation_end_check(self, fid: str, next_info: dict) -> asyncio.Task | None: ...
        def _restore_foundation_invest_snapshots_for_realtime(self) -> dict[str, list[dict]]: ...
        def _save_foundation_invest_snapshots(self, snapshots: dict[str, list[dict]]) -> bool: ...
        def _save_foundation_invest_sub_baselines_to_db(self, baselines: dict[str, dict[str, list[dict]]]) -> bool: ...
        def _save_tracked_foundations(self, tracked: dict[str, dict]) -> None: ...
        def _update_foundation_invest_snapshot(self, fid: str, invest_list: list[dict] | None, *, only_if_missing: bool = False) -> bool: ...
        async def _wait_and_check_foundation_result(self, fid: str, info: dict) -> None: ...
        async def schedule_foundation_end_check_async(self, foundation: dict) -> int | None: ...

_ResolveFoundationUserNamesFn = Callable[[set[str]], Awaitable[dict[str, str]]]
_resolve_foundation_user_names: _ResolveFoundationUserNamesFn = _default_resolve_foundation_user_names


def install(
    *,
    resolve_foundation_user_names: _ResolveFoundationUserNamesFn,
) -> None:
    """注入動態名稱解析函式委派器，使測試覆寫 bot._resolve_foundation_user_names 即時生效。"""
    global _resolve_foundation_user_names
    _resolve_foundation_user_names = resolve_foundation_user_names


class FoundationRuntimeMixin:
    """ACGNStockBot 新創計畫到期排程、結算自動轉追蹤與即時投資異動快照 Mixin。"""

    # ---------- 即時長連線回呼 3：新創計畫推播與到期結果排程 ----------
    def _load_tracked_foundations(self: _FoundationRuntimeHost) -> dict[str, dict]:
        raw = self.store.get_meta("tracked_foundations")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_tracked_foundations(self: _FoundationRuntimeHost, tracked: dict[str, dict]) -> None:
        try:
            self.store.set_meta("tracked_foundations", json.dumps(tracked, ensure_ascii=False))
        except Exception as exc:
            log.debug("儲存 tracked_foundations 失敗: %s", exc)

    def _persist_tracked_foundation(self: _FoundationRuntimeHost, foundation: dict) -> tuple[str, int, dict] | None:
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

    def _prune_expired_tracked_foundations(self: _FoundationRuntimeHost, now_ts: float) -> list[dict]:
        """在鎖內原子清理超過 24 小時的過期新創紀錄；仍有投資追蹤或查詢失敗時採 fail-closed 保留紀錄以便繼續覆查。"""
        active_invest_fids: set[str] = set()
        invest_query_ok = True
        store = getattr(self, "store", None)
        if store is not None and hasattr(store, "list_all_foundation_invest_alerts"):
            try:
                active_invest_fids = {
                    str(s.foundation_id)
                    for s in store.list_all_foundation_invest_alerts()
                    if getattr(s, "foundation_id", None)
                }
            except Exception as exc:
                invest_query_ok = False
                log.warning("啟動清理查詢新創投資追蹤失敗，採 fail-closed 保留所有追蹤紀錄: %s", exc)

        with self._get_meta_json_lock():
            tracked = self._load_tracked_foundations()
            if not invest_query_ok:
                return [dict(info) for info in tracked.values()]
            pruned = False
            active: list[dict] = []
            for fid, info in list(tracked.items()):
                end_ts = int(info.get("end_ts") or 0)
                has_invest_subs = fid in active_invest_fids
                if (not end_ts or (now_ts - end_ts) > 86400) and not has_invest_subs:
                    tracked.pop(fid, None)
                    pruned = True
                else:
                    active.append(dict(info))
            if pruned:
                self._save_tracked_foundations(tracked)
            return active

    def _remove_tracked_foundation(self: _FoundationRuntimeHost, fid: str) -> bool:
        """在鎖內原子移除單筆已結算的新創追蹤紀錄，避免覆蓋同時新增的其他新創。"""
        with self._get_meta_json_lock():
            tracked = self._load_tracked_foundations()
            if fid not in tracked:
                return False
            tracked.pop(fid, None)
            self._save_tracked_foundations(tracked)
            return True

    def _ensure_foundation_end_task(self: _FoundationRuntimeHost, fid: str, end_ts: int, record: dict) -> int:
        existing = self._foundation_end_tasks.get(fid)
        if existing and not existing.done():
            return end_ts
        self._foundation_end_tasks[fid] = asyncio.create_task(
            self._wait_and_check_foundation_result(fid, record)
        )
        return end_ts

    def _reschedule_foundation_end_check(self: _FoundationRuntimeHost, fid: str, next_info: dict) -> asyncio.Task | None:
        """當新創延遲結算或 API 暫時異常時，排程下一輪背景覆查任務。"""
        if self.is_closed():
            return None
        self._ensure_foundation_end_task(fid, int(next_info.get("end_ts") or 0), next_info)
        return self._foundation_end_tasks.get(fid)

    def schedule_foundation_end_check(self: _FoundationRuntimeHost, foundation: dict) -> int | None:
        """依據新創發起時間（createdAt + 12 小時）排定到期結果檢查任務。"""
        persisted = self._persist_tracked_foundation(foundation)
        if not persisted:
            return None
        fid, end_ts, record = persisted
        return self._ensure_foundation_end_task(fid, end_ts, record)

    async def schedule_foundation_end_check_async(self: _FoundationRuntimeHost, foundation: dict) -> int | None:
        """非同步版本：先於背景執行緒持久化追蹤紀錄，再於事件迴圈建立到期檢查任務。"""
        persisted = await self._run_db(self._persist_tracked_foundation, foundation)
        if not persisted:
            return None
        fid, end_ts, record = persisted
        return self._ensure_foundation_end_task(fid, end_ts, record)

    async def _bootstrap_foundation_schedules(self: _FoundationRuntimeHost) -> None:
        """啟動時恢復未結算的新創到期排程，並掃描盤面現有進行中的新創計畫。"""
        await self.wait_until_ready()
        try:
            now = time.time()
            # 1) 恢復 SQLite 裡先前已追蹤但尚未結算的新創（鎖內原子清理超過 24 小時的過期舊紀錄）
            active_infos = await self._run_db(self._prune_expired_tracked_foundations, now)
            for info in active_infos:
                await self.schedule_foundation_end_check_async(info)

            # 2) 主動抓取一次盤面目前進行中的新創並排入到期檢查，同時補發斷線期間剛發起且未通知的新創
            try:
                items = await self.api.get_all_foundations(keyword="", use_cache=False)
            except AttributeError:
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

    async def _wait_and_check_foundation_result(self: _FoundationRuntimeHost, fid: str, info: dict) -> None:
        """休眠至新創結束時間（+20 秒緩衝），檢查是否成功上市並通知訂閱者與補查公司快取。"""
        outcome = "unknown"  # "success" | "failed" | "unknown"
        reschedule_info: dict | None = None
        settlement_completed = False
        retry_round = max(0, int(info.get("retry_round") or 0))
        cname = str(info.get("companyName") or fid)

        def _build_reschedule_info() -> tuple[dict, int, int]:
            next_round = retry_round + 1
            delay_sec = min(300 * (2 ** min(retry_round, 3)), 1800) if retry_round < 12 else 3600
            return (
                {
                    **info,
                    "retry_round": next_round,
                    "next_check_ts": int(time.time()) + delay_sec,
                },
                delay_sec,
                next_round,
            )

        try:
            end_ts = int(info.get("end_ts") or 0)
            next_check_ts = float(info.get("next_check_ts") or 0.0)
            target_ts = max(float(end_ts) + 20.0, next_check_ts)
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

            # 最多檢查 4 次（間隔 90 秒），區分 success / failed / unknown，避免 API 例外誤判為募資失敗
            company: dict | None = None
            still_in_foundation = False
            for attempt in range(4):
                company = None
                company_query_ok = False
                try:
                    company = await self.api.get_company_detail(fid, use_cache=False)
                    company_query_ok = True
                except Exception as exc:
                    log.debug("檢查新創 %s 上市狀態失敗 (第 %d 次): %s", fid, attempt + 1, exc)
                    company = None

                if company and str(company.get("_id") or "") == fid:
                    outcome = "success"
                    break

                # 尚未出現在 companies，確認是否仍滯留在 foundations 等待官方結算
                foundation_list_ok = False
                still_in_foundation = False
                try:
                    try:
                        active_foundations = await self.api.get_all_foundations(keyword="", use_cache=False)
                    except AttributeError:
                        active_foundations = await self.api.get_foundation_list(keyword="", offset=0, use_cache=False)
                    if isinstance(active_foundations, list):
                        foundation_list_ok = True
                        still_in_foundation = any(str(f.get("_id") or "") == fid for f in active_foundations)
                except Exception as exc:
                    log.debug("檢查新創 %s 是否仍在盤面失敗 (第 %d 次): %s", fid, attempt + 1, exc)
                    foundation_list_ok = False
                    still_in_foundation = False

                # 僅在兩次查詢皆成功且確認未上市、亦已自進行中清單下架時，才可判定為正式未成立
                if company_query_ok and foundation_list_ok and not still_in_foundation:
                    outcome = "failed"
                    break

                if attempt < 3:
                    await asyncio.sleep(90.0)

            succeeded = (outcome == "success") and bool(company and str(company.get("_id") or "") == fid)

            # 若新創成功上市：立即寫入新股並觸發一次完整公司選單快取補查
            if outcome == "success" and company:
                await self._run_db(self._upsert_company_in_catalog, company)
                try:
                    await self._refresh_company_catalog_once()
                except Exception as c_exc:
                    log.warning("新創成功後補查公司選單快取失敗: %s", c_exc)
                log.info("新創計畫 %s (%s) 已成功上市，完成公司選單快取補查。", cname, fid)
            elif outcome == "unknown":
                reschedule_info, delay_sec, next_round = _build_reschedule_info()
                if still_in_foundation:
                    log.info(
                        "新創計畫 %s (%s) 到期後仍在盤面等待官方結算，已排程 %d 秒後第 %d 輪覆查並保留追蹤訂閱。",
                        cname, fid, delay_sec, next_round,
                    )
                else:
                    log.warning(
                        "新創計畫 %s (%s) 結算查詢因 API 異常或資料不完整無法確認結果，已排程 %d 秒後第 %d 輪覆查並保留追蹤訂閱。",
                        cname, fid, delay_sec, next_round,
                    )
                return
            else:
                log.info("新創計畫 %s (%s) 未成立（募資不足或已撤回）。", cname, fid)

            # 處理特定新創投資追蹤的上市自動轉追蹤與結算清理
            await self._handle_foundation_invest_settlement(
                fid,
                cname=cname,
                outcome=outcome,
                company=company,
                picture=picture,
                end_ts=end_ts,
            )
            settlement_completed = True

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
                        allowed_mentions=build_allowed_mentions([s.user_id for s in ch_subs]),
                        recipient_user_ids=[s.user_id for s in ch_subs],
                    )
                    if send_status == "permanent":
                        log.warning("新創結果通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, fid)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("新創到期結果檢查任務異常 (%s): %s", fid, exc)
            if not settlement_completed and reschedule_info is None:
                reschedule_info, delay_sec, next_round = _build_reschedule_info()
                log.warning(
                    "新創計畫 %s (%s) 結算處理未完成，保留追蹤排程並於 %d 秒後進行第 %d 輪重試。",
                    cname, fid, delay_sec, next_round,
                )
        finally:
            cur_task = asyncio.current_task()
            if self._foundation_end_tasks.get(fid) is cur_task:
                self._foundation_end_tasks.pop(fid, None)
            if outcome in ("success", "failed") and settlement_completed:
                await self._run_db(self._remove_tracked_foundation, fid)
            elif reschedule_info is not None and not self.is_closed():
                self._reschedule_foundation_end_check(fid, reschedule_info)

    async def _on_realtime_foundation_added(self: _FoundationRuntimeHost, foundation: dict) -> None:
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
            _, investor_count, total_invest = summarize_foundation_investors(invest_list)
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
            embed.add_field(name="投資人數", value=f"`{investor_count}` 人（{_format_foundation_threshold_status(investor_count)}）", inline=True)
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
                        allowed_mentions=build_allowed_mentions([s.user_id for s in ch_subs]),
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

    async def _handle_foundation_invest_settlement(
        self: _FoundationRuntimeHost,
        fid: str,
        *,
        cname: str,
        outcome: str = "unknown",
        company: dict | None = None,
        picture: str = "",
        end_ts: int = 0,
    ) -> None:
        """新創結算時處理特定新創投資追蹤：以新創 ID 共用鎖防競態，僅於確認 success 或 failed 時轉換與清理。"""
        if outcome not in ("success", "failed"):
            return
        if outcome == "success" and not company:
            return

        converted_by_channel: dict[int, list[tuple[int, list[str]]]] = defaultdict(list)
        failed_by_channel: dict[int, list[int]] = defaultdict(list)
        need_watcher_sync = False
        cname_final = str((company or {}).get("companyName") or cname or fid)

        async with self._get_foundation_invest_lock(fid):
            invest_subs = await self._run_db(self.store.list_foundation_invest_alerts_by_foundation, fid)
            if not invest_subs:
                if not hasattr(self, "_settled_foundation_ids"):
                    self._settled_foundation_ids = set()
                self._settled_foundation_ids.add(fid)
                return

            if outcome == "success" and company:
                init_last = int(company.get("lastPrice") or company.get("listPrice") or 0)
                init_list = int(company.get("listPrice") or company.get("lastPrice") or 0)

                active_subs = [s for s in invest_subs if not self.is_blacklisted(s.user_id)]
                need_order_sub = any("order" in s.auto_follow_types for s in active_subs)
                need_trade_sub = any("trade" in s.auto_follow_types for s in active_subs)
                existing_order_map: dict[tuple[int, int], str] = {}
                if need_order_sub:
                    existing_order_map = {
                        (o.channel_id, o.user_id): str(o.watch_type or "both")
                        for o in await self._run_db(self.store.list_all_order_alerts)
                        if o.company_id == fid
                    }
                existing_trade_map: dict[tuple[int, int], int] = {}
                if need_trade_sub:
                    existing_trade_map = {
                        (t.channel_id, t.user_id): int(t.min_total or 0)
                        for t in await self._run_db(self.store.list_all_trade_alerts)
                        if t.company_id == fid
                    }

                # 在寫入新訂閱或擴大既有訂閱範圍之前先持久化個別起始水位，保護延遲抵達的即時事件與補發事件
                now_ms = int(time.time() * 1000)
                order_start_rules: dict[tuple[int, int], dict[str, int]] = {}
                trade_start_rules: dict[tuple[int, int], dict[str, Any]] = {}
                for sub in active_subs:
                    key = (sub.channel_id, sub.user_id)
                    if "order" in sub.auto_follow_types:
                        prev_wt = existing_order_map.get(key)
                        if prev_wt is None:
                            order_start_rules[key] = {"buy": now_ms, "sell": now_ms}
                        elif prev_wt == "buy":
                            order_start_rules[key] = {"sell": now_ms}
                        elif prev_wt == "sell":
                            order_start_rules[key] = {"buy": now_ms}
                    if "trade" in sub.auto_follow_types:
                        prev_min = existing_trade_map.get(key)
                        if prev_min is None:
                            trade_start_rules[key] = {"start_ms": now_ms, "prev_min_total": None}
                        elif prev_min > 0:
                            trade_start_rules[key] = {"start_ms": now_ms, "prev_min_total": prev_min}

                if order_start_rules:
                    await self._run_db(
                        self._record_subscriber_start_watermarks,
                        fid,
                        "order",
                        order_start_rules,
                        now_ms,
                        advance_company_if_empty=(not existing_order_map),
                    )
                if trade_start_rules:
                    await self._run_db(
                        self._record_subscriber_start_watermarks,
                        fid,
                        "trade",
                        trade_start_rules,
                        now_ms,
                        advance_company_if_empty=(not existing_trade_map),
                    )

                # 若有人勾選 order 自動轉追蹤，比照手動 /sub_orders 取得目前掛單作為基準快照
                seen_order_ids: list[str] = []
                if need_order_sub and getattr(self, "api", None) is not None and hasattr(self.api, "get_company_orders"):
                    try:
                        buy_orders, sell_orders = await asyncio.gather(
                            self.api.get_company_orders(fid, "buy", offset=0, use_cache=False),
                            self.api.get_company_orders(fid, "sell", offset=0, use_cache=False),
                        )
                        seen_order_ids = [
                            str(o["_id"])
                            for o in (list(buy_orders or []) + list(sell_orders or []))
                            if isinstance(o, dict) and o.get("_id")
                        ]
                    except Exception:
                        seen_order_ids = []

                for sub in active_subs:
                    eff_quota = await self.get_effective_sub_quota(sub.user_id)
                    applied: list[str] = []
                    skipped_quota: list[str] = []
                    for ft in sub.auto_follow_types:
                        try:
                            if ft == "price":
                                await self._run_db(
                                    self.store.upsert_price_alert,
                                    sub.channel_id,
                                    sub.user_id,
                                    fid,
                                    cname_final,
                                    init_last,
                                    init_list,
                                    quota_limit=eff_quota,
                                )
                                need_watcher_sync = True
                                applied.append(ft)
                            elif ft == "order":
                                await self._run_db(
                                    self.store.upsert_order_alert,
                                    sub.channel_id,
                                    sub.user_id,
                                    fid,
                                    cname_final,
                                    "both",
                                    seen_order_ids,
                                    quota_limit=eff_quota,
                                )
                                need_watcher_sync = True
                                applied.append(ft)
                            elif ft == "trade":
                                await self._run_db(
                                    self.store.upsert_trade_alert,
                                    sub.channel_id,
                                    sub.user_id,
                                    fid,
                                    cname_final,
                                    0,
                                    quota_limit=eff_quota,
                                )
                                need_watcher_sync = True
                                applied.append(ft)
                            elif ft == "vip":
                                await self._run_db(
                                    self.store.upsert_vip_alert,
                                    sub.channel_id,
                                    sub.user_id,
                                    "company",
                                    fid,
                                    cname_final,
                                    quota_limit=eff_quota,
                                )
                                applied.append(ft)
                        except SubQuotaExceededError as q_exc:
                            skipped_quota.append(ft)
                            log.warning(
                                "新創上市自動轉追蹤因訂閱配額已滿略過 (fid=%s, user=%s, type=%s, %d/%d)",
                                fid,
                                sub.user_id,
                                ft,
                                q_exc.current,
                                q_exc.limit,
                            )
                    converted_by_channel[sub.channel_id].append((sub.user_id, applied, skipped_quota))

                await self._run_db(self.store.remove_foundation_invest_alerts_by_foundation, fid)
                await self._run_db(self._remove_foundation_invest_snapshot, fid)
            else:
                await self._run_db(self.store.remove_foundation_invest_alerts_by_foundation, fid)
                await self._run_db(self._remove_foundation_invest_snapshot, fid)
                for sub in invest_subs:
                    if not self.is_blacklisted(sub.user_id):
                        failed_by_channel[sub.channel_id].append(sub.user_id)

            if not hasattr(self, "_settled_foundation_ids"):
                self._settled_foundation_ids = set()
            self._settled_foundation_ids.add(fid)

        if outcome == "success" and company:
            if need_watcher_sync:
                try:
                    await self.sync_realtime_watchers()
                except Exception as w_exc:
                    self._watchers_sync_dirty = True
                    log.warning("自動轉追蹤後同步即時監控失敗 (%s)，已標記背景重試: %s", fid, w_exc)

            thumb_url = company.get("pictureSmall") or company.get("pictureBig") or picture
            event_key = f"foundation_autofollow:{fid}:success"
            for ch_id, entries in converted_by_channel.items():
                uids = [uid for uid, _, _ in entries]
                lines: list[str] = []
                for uid, applied, skipped_quota in entries:
                    if applied:
                        base_txt = format_auto_follow_summary(applied, short=False)
                    elif skipped_quota:
                        base_txt = "未建立（所選類型皆達訂閱上限）"
                    else:
                        base_txt = format_auto_follow_summary(applied, short=False)
                    if skipped_quota:
                        skip_txt = format_auto_follow_summary(skipped_quota, short=True)
                        lines.append(f"• <@{uid}>：{base_txt}（⚠️ 因達配額上限略過：{skip_txt}）")
                    else:
                        lines.append(f"• <@{uid}>：{base_txt}")
                embed = discord.Embed(
                    title=f"🎉 [新創上市・自動轉追蹤] {cname_final}",
                    url=f"{BASE_URL}/company/detail/{fid}",
                    description="你追蹤的新創計畫已正式上市！已依個人設定完成自動轉追蹤，並自動清理原新創投資追蹤。",
                    color=discord.Color.green(),
                )
                if thumb_url:
                    embed.set_thumbnail(url=thumb_url)
                embed.add_field(
                    name="📋 自動轉追蹤結果",
                    value=_join_foundation_lines_within_limit(
                        lines,
                        total_count=len(lines),
                        overflow_fmt="…其餘尚有 `{rem}` 位訂閱者",
                        max_chars=1000,
                    ),
                    inline=False,
                )
                _set_timed_footer(embed, f"Company ID: {fid}｜可使用 /subscriptions 管理訂閱")
                mentions = format_mentions(uids)
                await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(embed, mentions),
                    embed=embed,
                    allowed_mentions=build_allowed_mentions(uids),
                    recipient_user_ids=uids,
                )
        else:
            event_key = f"foundation_autofollow:{fid}:failed"
            for ch_id, uids in failed_by_channel.items():
                embed = discord.Embed(
                    title=f"❌ [新創投資追蹤結束] {cname}",
                    description="你追蹤的新創計畫已達截止時間且未能成立，已自動清理本頻道的投資追蹤紀錄。",
                    color=discord.Color.red(),
                )
                if picture:
                    embed.set_thumbnail(url=picture)
                if end_ts:
                    embed.add_field(name="原定截止時間", value=f"<t:{end_ts}:d> <t:{end_ts}:T>", inline=True)
                _set_timed_footer(embed, f"Foundation ID: {fid}")
                mentions = format_mentions(uids)
                await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(embed, mentions),
                    embed=embed,
                    allowed_mentions=build_allowed_mentions(uids),
                    recipient_user_ids=uids,
                )

    def _get_foundation_invest_lock(self: _FoundationRuntimeHost, fid: str) -> asyncio.Lock:
        stripes = getattr(self, "_foundation_invest_lock_stripes", None)
        if not stripes:
            stripes = tuple(asyncio.Lock() for _ in range(64))
            self._foundation_invest_lock_stripes = stripes
        idx = hashlib.sha256(fid.encode("utf-8")).digest()[0] % len(stripes)
        return stripes[idx]

    async def remove_foundation_invest_alert_locked(
        self: _FoundationRuntimeHost,
        channel_id: int,
        user_id: int,
        foundation_id: str,
    ) -> tuple[bool, bool]:
        """以新創專屬鎖保護取消新創投資追蹤，回傳 (removed, already_settled) 避免與結算自動轉追蹤競態。"""
        async with self._get_foundation_invest_lock(foundation_id):
            removed = await self._run_db(
                self.store.remove_foundation_invest_alert,
                channel_id,
                user_id,
                foundation_id,
            )
            if removed:
                await self._run_db(
                    self._prune_foundation_invest_sub_baselines,
                    foundation_id,
                    [f"{int(channel_id)}:{int(user_id)}"],
                )
            already_settled = (not removed) and (
                foundation_id in getattr(self, "_settled_foundation_ids", set())
            )
            return bool(removed), bool(already_settled)

    @staticmethod
    def _clean_foundation_invest_list(invest_list: list[dict] | None) -> list[dict]:
        return [
            {"userId": str(i.get("userId") or ""), "amount": int(i.get("amount") or 0)}
            for i in (invest_list or [])
            if isinstance(i, dict) and str(i.get("userId") or "").strip()
        ]

    def _ensure_foundation_snapshot_state(self: _FoundationRuntimeHost) -> None:
        if not hasattr(self, "_foundation_snapshots_dirty"):
            self._foundation_snapshots_dirty = False
        if not hasattr(self, "_foundation_snapshots_restore_pending"):
            self._foundation_snapshots_restore_pending = False
        if not hasattr(self, "_foundation_snapshots_pending_upserts"):
            self._foundation_snapshots_pending_upserts = {}
        if not hasattr(self, "_foundation_snapshots_pending_removals"):
            self._foundation_snapshots_pending_removals = set()
        if not hasattr(self, "_foundation_sub_baselines"):
            self._foundation_sub_baselines = {}

    def _load_foundation_invest_snapshots(self: _FoundationRuntimeHost) -> dict[str, list[dict]]:
        raw = self.store.get_meta("foundation_invest_snapshots")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                return {}
            return {
                str(fid): [dict(i) for i in inv if isinstance(i, dict)]
                for fid, inv in data.items()
                if fid and isinstance(inv, list)
            }
        except Exception:
            return {}

    def _save_foundation_invest_snapshots(self: _FoundationRuntimeHost, snapshots: dict[str, list[dict]]) -> bool:
        self._ensure_foundation_snapshot_state()
        try:
            self.store.set_meta(
                "foundation_invest_snapshots",
                json.dumps(snapshots, ensure_ascii=False, separators=(",", ":")),
            )
            return True
        except Exception as exc:
            self._foundation_snapshots_dirty = True
            log.warning("儲存新創投資基準快照失敗，已標記背景重試: %s", exc)
            return False

    def _load_foundation_invest_sub_baselines_from_db(self: _FoundationRuntimeHost) -> dict[str, dict[str, list[dict]]]:
        raw = self.store.get_meta("foundation_invest_sub_baselines")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                return {}
            out: dict[str, dict[str, list[dict]]] = {}
            for fid, sub_map in data.items():
                if not fid or not isinstance(sub_map, dict):
                    continue
                cleaned_map: dict[str, list[dict]] = {}
                for sk, inv in sub_map.items():
                    if sk and isinstance(inv, list):
                        cleaned_map[str(sk)] = self._clean_foundation_invest_list(inv)
                if cleaned_map:
                    out[str(fid)] = cleaned_map
            return out
        except Exception:
            return {}

    def _save_foundation_invest_sub_baselines_to_db(self: _FoundationRuntimeHost, baselines: dict[str, dict[str, list[dict]]]) -> bool:
        self._ensure_foundation_snapshot_state()
        try:
            self.store.set_meta(
                "foundation_invest_sub_baselines",
                json.dumps(baselines, ensure_ascii=False, separators=(",", ":")),
            )
            return True
        except Exception as exc:
            self._foundation_snapshots_dirty = True
            log.warning("儲存個別訂閱新創投資基準失敗，已標記背景重試: %s", exc)
            return False

    def _upsert_foundation_invest_alert_with_baseline(
        self: _FoundationRuntimeHost,
        *,
        channel_id: int,
        user_id: int,
        foundation_id: str,
        company_name: str,
        auto_follow_types: tuple[str, ...] | list[str] | None = None,
        initial_sub_baseline: list[dict] | None = None,
        quota_limit: int = 0,
    ) -> bool:
        """在 _meta_json_lock 協調下，於單一 SQLite 交易原子檢查配額並寫入投資追蹤訂閱；僅新建訂閱時記錄起始基準，避免舊面板覆寫。"""
        fid_str = str(foundation_id or "").strip()
        if not fid_str:
            return False
        self._ensure_foundation_snapshot_state()
        clean_base = (
            self._clean_foundation_invest_list(initial_sub_baseline)
            if initial_sub_baseline is not None
            else None
        )
        with self._get_meta_json_lock():
            created = self.store.upsert_foundation_invest_alert(
                channel_id=channel_id,
                user_id=user_id,
                foundation_id=fid_str,
                company_name=company_name,
                auto_follow_types=auto_follow_types,
                initial_sub_baseline=clean_base,
                quota_limit=quota_limit,
            )
            if created and clean_base is not None:
                self._foundation_sub_baselines.setdefault(fid_str, {})[
                    f"{int(channel_id)}:{int(user_id)}"
                ] = clean_base
            return bool(created)

    def _record_foundation_invest_sub_baseline(
        self: _FoundationRuntimeHost,
        fid: str,
        channel_id: int,
        user_id: int,
        invest_list: list[dict] | None,
    ) -> bool:
        """為新加入的投資追蹤訂閱者記錄獨立起始快照，避免 DDP 重連同步期間收到訂閱前的異動。"""
        fid_str = str(fid or "").strip()
        if not fid_str:
            return False
        self._ensure_foundation_snapshot_state()
        clean = self._clean_foundation_invest_list(invest_list)
        sub_key = f"{int(channel_id)}:{int(user_id)}"
        with self._get_meta_json_lock():
            self._foundation_sub_baselines.setdefault(fid_str, {})[sub_key] = clean
            return self._save_foundation_invest_sub_baselines_to_db(self._foundation_sub_baselines)

    def _prune_foundation_invest_sub_baselines(self: _FoundationRuntimeHost, fid: str, sub_keys: list[str]) -> bool:
        fid_str = str(fid or "").strip()
        if not fid_str or not sub_keys:
            return True
        self._ensure_foundation_snapshot_state()
        with self._get_meta_json_lock():
            sub_map = self._foundation_sub_baselines.get(fid_str)
            if not sub_map:
                return True
            changed = False
            for sk in sub_keys:
                if sk in sub_map:
                    sub_map.pop(sk, None)
                    changed = True
            if not sub_map:
                self._foundation_sub_baselines.pop(fid_str, None)
            if not changed:
                return True
            return self._save_foundation_invest_sub_baselines_to_db(self._foundation_sub_baselines)

    def _get_foundation_invest_sub_baselines(self: _FoundationRuntimeHost, fid: str) -> dict[str, list[dict]]:
        self._ensure_foundation_snapshot_state()
        with self._get_meta_json_lock():
            sub_map = self._foundation_sub_baselines.get(str(fid or "").strip())
            if not sub_map:
                return {}
            return {k: [dict(i) for i in v] for k, v in sub_map.items()}

    def _update_foundation_invest_snapshot(
        self: _FoundationRuntimeHost,
        fid: str,
        invest_list: list[dict] | None,
        *,
        only_if_missing: bool = False,
    ) -> bool:
        fid_str = str(fid or "").strip()
        if not fid_str:
            return False
        self._ensure_foundation_snapshot_state()
        clean = self._clean_foundation_invest_list(invest_list)
        with self._get_meta_json_lock():
            if self._foundation_snapshots_restore_pending:
                # 啟動載入尚未成功前不覆寫磁碟舊快照，先暫存待還原完成後補寫
                if not (only_if_missing and fid_str in self._foundation_snapshots_pending_upserts):
                    self._foundation_snapshots_pending_removals.discard(fid_str)
                    self._foundation_snapshots_pending_upserts[fid_str] = clean
                self._foundation_snapshots_dirty = True
                return False
            try:
                snaps = self._load_foundation_invest_snapshots()
            except Exception as exc:
                self._foundation_snapshots_pending_removals.discard(fid_str)
                if not (only_if_missing and fid_str in self._foundation_snapshots_pending_upserts):
                    self._foundation_snapshots_pending_upserts[fid_str] = clean
                self._foundation_snapshots_dirty = True
                log.warning("讀取新創投資基準快照失敗，已排程背景重寫: %s", exc)
                return False
            if only_if_missing and fid_str in snaps:
                return True
            snaps[fid_str] = clean
            if not self._save_foundation_invest_snapshots(snaps):
                self._foundation_snapshots_pending_removals.discard(fid_str)
                self._foundation_snapshots_pending_upserts[fid_str] = clean
                return False
            self._foundation_snapshots_pending_upserts.pop(fid_str, None)
            self._foundation_snapshots_pending_removals.discard(fid_str)
            return True

    def _remove_foundation_invest_snapshot(self: _FoundationRuntimeHost, fid: str) -> bool:
        fid_str = str(fid or "").strip()
        if not fid_str:
            return True
        self._ensure_foundation_snapshot_state()
        with self._get_meta_json_lock():
            had_sub = fid_str in self._foundation_sub_baselines
            if had_sub:
                self._foundation_sub_baselines.pop(fid_str, None)
                self._save_foundation_invest_sub_baselines_to_db(self._foundation_sub_baselines)
            if self._foundation_snapshots_restore_pending:
                self._foundation_snapshots_pending_upserts.pop(fid_str, None)
                self._foundation_snapshots_pending_removals.add(fid_str)
                self._foundation_snapshots_dirty = True
                return False
            try:
                snaps = self._load_foundation_invest_snapshots()
            except Exception as exc:
                self._foundation_snapshots_pending_upserts.pop(fid_str, None)
                self._foundation_snapshots_pending_removals.add(fid_str)
                self._foundation_snapshots_dirty = True
                log.warning("讀取新創投資基準快照以移除失敗，已排程背景重試: %s", exc)
                return False
            if fid_str in snaps:
                snaps.pop(fid_str, None)
                if not self._save_foundation_invest_snapshots(snaps):
                    self._foundation_snapshots_pending_upserts.pop(fid_str, None)
                    self._foundation_snapshots_pending_removals.add(fid_str)
                    return False
            self._foundation_snapshots_pending_upserts.pop(fid_str, None)
            self._foundation_snapshots_pending_removals.discard(fid_str)
            return True

    def _flush_dirty_foundation_invest_snapshots(self: _FoundationRuntimeHost) -> bool:
        """將先前 SQLite 寫入失敗而暫存於記憶體的投資基準快照與個別訂閱基準補寫回磁碟。"""
        self._ensure_foundation_snapshot_state()
        if not self._foundation_snapshots_dirty:
            return True
        with self._get_meta_json_lock():
            try:
                snaps = self._load_foundation_invest_snapshots()
            except Exception as exc:
                log.warning("背景補寫前讀取新創投資基準快照仍失敗: %s", exc)
                return False
            for rem_fid in list(self._foundation_snapshots_pending_removals):
                snaps.pop(rem_fid, None)
            for up_fid, inv in list(self._foundation_snapshots_pending_upserts.items()):
                snaps[up_fid] = [dict(i) for i in inv]
            ok_snaps = self._save_foundation_invest_snapshots(snaps)
            ok_subs = self._save_foundation_invest_sub_baselines_to_db(self._foundation_sub_baselines)
            if ok_snaps and ok_subs:
                self._foundation_snapshots_pending_upserts.clear()
                self._foundation_snapshots_pending_removals.clear()
                self._foundation_snapshots_dirty = False
                return True
            self._foundation_snapshots_dirty = True
            return False

    def _restore_foundation_invest_snapshots_for_realtime(self: _FoundationRuntimeHost) -> dict[str, list[dict]]:
        """啟動時於 _meta_json_lock 協調下讀取有效投資追蹤訂閱、基準快照與個別訂閱基準，並清理過期項目。"""
        self._ensure_foundation_snapshot_state()
        with self._get_meta_json_lock():
            alerts = self.store.list_all_foundation_invest_alerts()
            active_fids = {
                str(s.foundation_id)
                for s in alerts
                if getattr(s, "foundation_id", None)
            }
            active_sub_keys_by_fid: dict[str, set[str]] = defaultdict(set)
            for s in alerts:
                if getattr(s, "foundation_id", None):
                    active_sub_keys_by_fid[str(s.foundation_id)].add(f"{s.channel_id}:{s.user_id}")
            snaps = self._load_foundation_invest_snapshots()
            pruned = {fid: inv for fid, inv in snaps.items() if fid in active_fids}
            if len(pruned) != len(snaps):
                self._save_foundation_invest_snapshots(pruned)
            db_baselines = self._load_foundation_invest_sub_baselines_from_db()
            merged_baselines: dict[str, dict[str, list[dict]]] = {}
            for fid, sub_map in db_baselines.items():
                valid_keys = active_sub_keys_by_fid.get(fid)
                if not valid_keys:
                    continue
                kept = {k: v for k, v in sub_map.items() if k in valid_keys}
                if kept:
                    merged_baselines[fid] = kept
            # 保留啟動後、還原前於記憶體新記錄的個別訂閱基準
            for fid, sub_map in self._foundation_sub_baselines.items():
                valid_keys = active_sub_keys_by_fid.get(fid)
                if not valid_keys:
                    continue
                for k, v in sub_map.items():
                    if k in valid_keys:
                        merged_baselines.setdefault(fid, {})[k] = v
            self._foundation_sub_baselines = merged_baselines
            if merged_baselines != db_baselines:
                self._save_foundation_invest_sub_baselines_to_db(merged_baselines)
            return pruned

    async def _retry_foundation_invest_snapshots_if_needed(self: _FoundationRuntimeHost) -> bool:
        """背景重試啟動載入失敗或寫入失敗的新創投資基準快照，確保完整重啟補發能力不遺失。"""
        self._ensure_foundation_snapshot_state()
        did_work = False
        if self._foundation_snapshots_restore_pending:
            try:
                persisted_snaps = await self._run_db(self._restore_foundation_invest_snapshots_for_realtime)
            except Exception as exc:
                log.warning("背景重試載入持久化新創投資快照仍失敗，將於下輪排程重試: %s", exc)
                return False
            has_rt = hasattr(self, "realtime") and self.realtime is not None
            ready_keys = getattr(self.realtime, "_ready_keys", set()) if has_rt else set()
            docs_map = (getattr(self.realtime, "docs", {}) or {}).get("foundations", {}) if has_rt else {}
            self._foundation_snapshots_restore_pending = False
            if persisted_snaps and has_rt:
                if "foundations" in ready_keys:
                    # DDP foundations 已在還原成功前完成 ready，逐一對照現有記憶體文件補發停機期間異動
                    for fid, old_invest in persisted_snaps.items():
                        cur_doc = docs_map.get(fid)
                        if isinstance(cur_doc, dict):
                            snap = dict(cur_doc)
                            snap["invest"] = [dict(i) for i in (cur_doc.get("invest") or []) if isinstance(i, dict)]
                            await self._on_realtime_foundation_changed(snap, old_invest)
                        elif hasattr(self.realtime, "seed_foundation_invest_snapshots"):
                            self.realtime.seed_foundation_invest_snapshots({fid: old_invest}, only_if_unready=True)
                elif hasattr(self.realtime, "seed_foundation_invest_snapshots"):
                    self.realtime.seed_foundation_invest_snapshots(persisted_snaps, only_if_unready=True)
            did_work = True
            log.info("背景補載持久化新創投資快照成功，已清除 restore-pending 旗標。")

        if self._foundation_snapshots_dirty:
            flushed = await self._run_db(self._flush_dirty_foundation_invest_snapshots)
            if flushed:
                did_work = True
                log.info("背景補寫新創投資基準快照成功，已清除 dirty 旗標。")
        return did_work

    async def _on_realtime_foundation_changed(
        self: _FoundationRuntimeHost,
        foundation: dict,
        old_invest: list[dict],
    ) -> None:
        """即時監聽新創計畫 invest 陣列變動，依新創 ID 串行化發送新投資／加碼異動通知。"""
        fid = str(foundation.get("_id") or "").strip()
        if not fid:
            return
        new_invest = [i for i in (foundation.get("invest") or []) if isinstance(i, dict)]
        global_changes = diff_foundation_investments(old_invest, new_invest)
        if not global_changes:
            return

        # 必須於任何 await 之前取得此新創 ID 對應的鎖，確保多 worker 消費時仍按 DDP 接收順序處理
        async with self._get_foundation_invest_lock(fid):
            try:
                subs = await self._run_db(self.store.list_foundation_invest_alerts_by_foundation, fid)
                if not subs:
                    return

                sub_baselines = self._get_foundation_invest_sub_baselines(fid)
                new_investors_list, _, _ = summarize_foundation_investors(new_invest)
                new_totals = dict(new_investors_list)
                caught_up_keys: list[str] = []
                # 依 changes 簽章與頻道分群，讓重連同步期間新加入的訂閱者只收到自己訂閱後的異動
                by_sig: dict[str, tuple[list[dict], dict[int, list]]] = {}
                for s in subs:
                    sub_key = f"{s.channel_id}:{s.user_id}"
                    base_invest = sub_baselines.get(sub_key)
                    if base_invest is not None:
                        sub_changes = diff_foundation_investments(base_invest, new_invest)
                        base_investors_list, _, _ = summarize_foundation_investors(base_invest)
                        if all(new_totals.get(u, 0) >= amt for u, amt in base_investors_list):
                            caught_up_keys.append(sub_key)
                    else:
                        sub_changes = global_changes
                    if not sub_changes:
                        continue
                    sig = json.dumps(
                        [(c["userId"], c["delta"], c["new_amount"]) for c in sub_changes],
                        separators=(",", ":"),
                    )
                    if sig not in by_sig:
                        by_sig[sig] = (sub_changes, defaultdict(list))
                    by_sig[sig][1][s.channel_id].append(s)

                if by_sig:
                    end_ts = await self.schedule_foundation_end_check_async(foundation)
                    display_uids: set[str] = set()
                    for sub_changes, _ in by_sig.values():
                        for ch in sub_changes[:10]:
                            if ch.get("userId"):
                                display_uids.add(str(ch["userId"]))
                    name_map = await _resolve_foundation_user_names(display_uids)
                    _, investor_count, total_invest = summarize_foundation_investors(new_invest)

                    for sub_changes, by_channel in by_sig.values():
                        embed = build_foundation_invest_alert_embed(
                            foundation,
                            sub_changes,
                            name_map,
                            end_ts=end_ts,
                        )
                        payload_str = json.dumps(
                            {
                                "fid": fid,
                                "total": total_invest,
                                "cnt": investor_count,
                                "changes": [(c["userId"], c["delta"], c["new_amount"]) for c in sub_changes],
                            },
                            sort_keys=True,
                            separators=(",", ":"),
                        )
                        digest = hashlib.sha256(payload_str.encode("utf-8")).hexdigest()[:16]
                        event_key = f"foundation_invest:{fid}:{digest}"
                        if event_key in self._in_flight_events:
                            continue
                        self._in_flight_events.add(event_key)
                        try:
                            already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, event_key)
                            for ch_id, ch_subs in by_channel.items():
                                if ch_id in already_done_chs:
                                    continue
                                mentions = format_mentions([s.user_id for s in ch_subs])
                                _, send_status = await self._deliver_to_channel(
                                    event_key,
                                    ch_id,
                                    content=_build_push_content(embed, mentions),
                                    embed=embed,
                                    allowed_mentions=build_allowed_mentions([s.user_id for s in ch_subs]),
                                    recipient_user_ids=[s.user_id for s in ch_subs],
                                )
                                if send_status == "permanent":
                                    log.warning("新創投資異動通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, fid)
                        finally:
                            self._in_flight_events.discard(event_key)

                if caught_up_keys:
                    await self._run_db(self._prune_foundation_invest_sub_baselines, fid, caught_up_keys)
                await self._run_db(self._update_foundation_invest_snapshot, fid, new_invest)
            except Exception as exc:
                log.warning("處理即時新創投資異動事件失敗 (%s): %s", fid, exc)


__all__ = [
    "FoundationRuntimeMixin",
    "install",
]
