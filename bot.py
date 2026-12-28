"""
ACGN Stock Discord Bot 主程式。

提供 ACGN 股票交易市場（acgn-stock.com）與歷史博物館（museum.acgn-stock.com）的即時查詢、
VIP 加權分紅試算、VIP 產品消費規劃與本季購買明細（含超額／缺額與 10% 額度追蹤）、商業季度排行、連結即時預覽（免特權意圖）、系統／金管會帳號徽章標示、
單一 Meteor DDP WebSocket 長連線即時推播，以及依據官方賽季起訖時間與新創 12 小時規則運作的
零輪詢自動排程（支援公會安裝＋使用者安裝分流，所有時間戳皆精確至秒）。

支援指令：
[市場、帳號與持股查詢（支援公會／使用者安裝，皆支援直接貼網址查詢）]
- /stock <company> [vip_level]        : 五頁互動儀表板（總覽與本益比／即時買賣單／股東持股排行分頁／Markdown 角色簡介＋百科搜尋／經理人競選）
- /bind <user> / /unbind              : 透過個人簡介驗證碼先驗證後綁定（1 對 1 唯一），或解除自己的 ACGN 帳號
- /me                                 : 快速查看自己已綁定帳號的財富、餘額、消費券與持股
- /dividends [user]                   : 一次統計所有持股公司的本季預估總分紅（含個人 VIP 加權）
- /vip_plan [user] [company] [mode]   : 四頁互動規劃（保級／升下一級／逐階升級試算 Lv.0→Lv.5／本季購買明細），合併 VIP 與 Lv.0 持股並支援指定單一公司試算
- /player [user]                      : 查詢指定玩家（或自己）的財富、稅務、餘額、消費券與持股（含董事長／經理標註）
- /foundations [foundation]           : 查看進行中新創清單，或點選／指定查詢單一新創詳情（簡介、大圖、前 10 大投資人）
- /market_events                      : 查看股價更新／高價釋股／低量釋股區間倒數與高低價門檻
- 右鍵「解析 ACGN 連結」 / @Bot + 網址  : 免 Message Content Intent 解析主站與博物館連結並即時回覆預覽卡片（@Bot 未附連結時回覆使用說明）

[商業季報與歷史博物館（支援公會／使用者安裝）]
- /season_report                      : 最新商業季度五大排行榜（營利／熱門／市值／資本額／大富翁）與分頁瀏覽
- /museum_top3 [round]                : 歷史博物館各賽季五榜前三名多卡片（公司四榜＋最終季報玩家財富前 3）
- /museum_stock <company> [round]     : 歷史博物館公司跨賽季模糊查詢（留空自動跨全賽季搜尋；名稱／別名標籤／跳字／錯字容錯、總覽＋Markdown 角色簡介雙頁、跨賽季多筆切換與貼網址）
- /museum_player [player] [round]     : 歷史博物館玩家跨賽季模糊查詢（留空自動跨全賽季搜尋；總覽職位＋歷史持股明細雙頁分頁瀏覽，支援跨賽季切換與貼網址）
- /museum_history <company>           : 歷史博物館角色「歷屆身價編年史」跨賽季股價／市值走勢圖與名次里程碑
- /museum_career [player]             : 歷史博物館玩家「歷屆生涯戰績牆」（跨賽季財富／大富翁排名走勢、董監創辦履歷與常駐愛股）
- /museum_gacha [mode]                : 歷史博物館「傳奇角色盲盒」隨機抽卡（支援全角色池／歷屆三強切換、稀有度評級與一鍵看歷屆走勢）

[即時推播與訂閱管理（僅限公會安裝，皆自動 @訂閱者）]
- /sub_schedule / /unsub_schedule     : 公司定時推播通知（1～1440 分鐘，於 /subscriptions 顯示下次推播時間）
- /sub_price / /unsub_price           : 公司股價更新精簡即時通知
- /sub_target / /unsub_target         : 指定價位達標通知（支援高於／低於、單次／重複）
- /sub_orders / /unsub_orders         : 新掛出買單／賣單雙軌即時追蹤（companyOrders＋companyLog 去重互補）
- /sub_trades / /unsub_trades         : 實際成交紀錄即時追蹤（支援最低成交額門檻）
- /sub_foundation / /unsub_foundation : 新創發起與 12 小時到期結算結果通知（成功上市自動補查新股快取）
- /sub_foundation_invest / /unsub_foundation_invest : 追蹤特定新創即時投資異動，並可設定上市後自動轉追蹤（股價／買賣單／成交／VIP）
- /sub_market_events / /unsub_market_events : 股價更新／高價釋股／低量釋股通知（支援剛觸發＋提早 0～60 分鐘進區間預警）
- /sub_vip / /unsub_vip               : VIP 升級／Lv.5 降級、公司 Lv.5 名單異動與第 7 名專屬全數 Lv.4 威脅提醒（支援全部 VIP／全部持股／單一公司）
- /subscriptions / /unsubscribe       : 查看本頻道所有訂閱並透過互動多選選單一鍵取消

[玩家名冊與系統維運]
- /user_add / /user_remove            : 每位 Discord 使用者獨立管理個人玩家釘選置頂與自訂別稱（跨伺服器與私訊共用、互不影響）
- /sync_rank_users                    : 批次匯入最新大富翁排行至選單（全域 10 分鐘冷卻，Bot 擁有者豁免）
- /set_intervals / /status / /db_optimize / /blacklist / 右鍵「管理 Bot 黑名單」 / /force_bind / /force_unbind / 右鍵「強制解除 ACGN 綁定」 : 排程週期、運行狀態與賽季實時倒數（含博物館快取統計與一鍵清除）、資料庫壓縮優化、全域黑名單管理與強制綁定／解綁帳號（限團隊 Owner／Admin）
"""

from __future__ import annotations

import asyncio
import contextlib
import gc
import hashlib
import io
import json
import logging  # noqa: F401  # 保留供 tests 透過 bot_mod.logging 存取
import math
import os
import signal
import re
import secrets
import sys
import threading
import time
from collections import defaultdict

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

from ddp_client import (
    ACGNStockClient,
    BASE_URL,
    DDPRealtimeWatcher,
    extract_acgn_company_id,
    extract_acgn_links,
    extract_museum_company_link,
    normalize_museum_round_title,
)
from storage import SavedUser, SubQuotaExceededError, SubscriptionStore

load_dotenv()

from acgnbot.logsetup import (  # noqa: E402
    MEMORY_LOG_HANDLER,
    _LOG_TZ_UTC8,
    _MemoryLogHandler,
    _UTC8LogFormatter,
    log,
)
from acgnbot.config import (  # noqa: E402
    CATALOG_REFRESH_MINUTES,
    CATCHUP_MAX_AGE_SEC,
    CATCHUP_MAX_ITEMS_PER_COMPANY,
    DIRECTION_LABEL,
    FOUNDATION_AUTO_FOLLOW_LABEL,
    FOUNDATION_AUTO_FOLLOW_ORDER,
    FOUNDATION_AUTO_FOLLOW_SHORT,
    FOUNDATION_EXPIRE_SECONDS,
    FOUNDATION_NEED_USERS,
    MARKET_BEGIN_KEY_TO_EVENT,
    MARKET_EVENT_META,
    MARKET_EVENT_ORDER,
    MARKET_NOTIFY_MODE_LABEL,
    MUSEUM_PREFETCH_DELAY_SEC,
    MUSEUM_PREFETCH_ENABLED,
    MUSEUM_SITES_CHECK_HOURS,
    ORDER_WATCH_LABEL,
    PRICE_FIELD_LABEL,
    RANK_SYNC_HOURS,
    SCHEDULE_CHECK_SECONDS,
    SPECIAL_ACCOUNT_LABELS,
    SUB_QUOTA_TYPE_LABELS,
    TZ_HKT,
    USER_ROLE_BADGES,
    USER_SUB_QUOTA_PER_TYPE,
    VIP_ALERT_SCOPES,
    VIP_ALERT_SCOPE_LABEL,
    VIP_LV5_MAX_SLOTS,
    VIP_PAGINATION_MAX_PAGES,
    VIP_POLL_CONCURRENCY,
    DB_AUTO_RESTORE_ON_STARTUP,
    DB_REQUIRE_EXISTING_ON_STARTUP,
    DB_BACKUP_DIR,
    DB_BACKUP_INTERVAL_HOURS,
    DB_BACKUP_RETENTION_DAYS,
    DDP_DISCONNECT_GRACE_SEC,
    AI_STORY_OWNER_ONLY,
    GCS_BACKUP_BUCKET,
    GCS_BACKUP_PRUNE_ENABLED,
    VIP_WATCH_MINUTES,
)
from acgnbot.help_view import (  # noqa: E402
    HELP_CATEGORY_META,
    HELP_CATEGORY_ORDER,
    HelpCategoryView,
    build_help_embed,
)
from acgnbot.formatting import (  # noqa: E402
    _build_push_content,
    _ejson_unix_ms,
    _ejson_unix_sec,
    _extract_links_from_message,
    _fmt_interval_label,
    _fmt_uptime,
    _format_discord_markdown,
    _format_safe_error,
    _format_utc8_ts,
    _get_memory_mb,
    _moegirl_search_link,
    _normalize_user_id_input,
    _now_sec_str,
    _parse_discord_user_id,
    _parse_yes_no_flag,
    _set_timed_footer,
    _var_unix_sec,
    build_bot_help_embed,
    escape_markdown_link_label,
    fmt_num,
    chunk_mention_user_ids,
    format_mentions,
    format_user_display,
    is_special_account_id,
    truncate_label,
)
from acgnbot.fuzzy import (  # noqa: E402
    _is_subsequence,
    _score_museum_company_match,
    _score_museum_player_match,
    _score_saved_user_match,
    search_museum_companies_fuzzy,
    search_museum_players_fuzzy,
    search_saved_users_fuzzy,
)
from acgnbot.vip import (  # noqa: E402
    VipPlanView,
    _fmt_cost_range,
    build_single_company_vip_embed,
    build_vip_ladder_embed,
    build_vip_plan_embed,
    build_vip_purchases_embed,
    compute_vip_ladder_rows,
    compute_vip_plan_rows,
    fetch_vip_plan_context,
    resolve_lv5_competition,
)
import acgnbot.museum as _museum_mod  # noqa: E402
from acgnbot.museum import (  # noqa: E402
    MUSEUM_TOP3_TABS,
    MuseumPlayerView,
    MuseumStockView,
    MuseumTop3View,
    _extract_museum_picture_url,
    _format_museum_user,
    _resolve_museum_round,
    build_museum_company_directors_embed,
    build_museum_company_embed,
    build_museum_company_profile_embed,
    build_museum_player_embed,
    build_museum_top3_embeds,
    museum_company_autocomplete,
    museum_player_autocomplete,
    museum_round_autocomplete,
    search_museum_companies_across_rounds,
    fetch_museum_player_detail_checked,
    fetch_museum_wealth_rank_checked,
    search_museum_players_across_rounds,
    search_museum_players_across_rounds_with_status,
)
import acgnbot.museum_fun as _museum_fun_mod  # noqa: E402
import acgnbot.operational_lifecycle as _operational_lifecycle_mod  # noqa: E402
from acgnbot.operational_lifecycle import OperationalLifecycleMixin  # noqa: E402
import acgnbot.foundation_runtime as _foundation_runtime_mod  # noqa: E402
from acgnbot.foundation_runtime import FoundationRuntimeMixin  # noqa: E402
import acgnbot.museum_sync as _museum_sync_mod  # noqa: E402
from acgnbot.museum_sync import MuseumSyncMixin  # noqa: E402
import acgnbot.museum_commands as _museum_commands_mod  # noqa: E402
from acgnbot.ddp_health import DDPHealthMixin  # noqa: E402
import acgnbot.round_scheduler as _round_scheduler_mod  # noqa: E402
from acgnbot.round_scheduler import RoundSchedulerMixin  # noqa: E402
from acgnbot.realtime_dispatcher import RealtimeDispatcherMixin  # noqa: E402
import acgnbot.user_commands as _user_commands_mod  # noqa: E402
from acgnbot.user_commands import (  # noqa: E402
    QuickSubscribeCompanyView,
    _extract_message_acgn_target,
)
import acgnbot.admin_commands as _admin_commands_mod  # noqa: E402
from acgnbot.admin_commands import (  # noqa: E402
    BlacklistManageView,
    BlacklistReasonModal,
    ForceUnbindConfirmView,
    _read_file_bytes,
    blacklist_user_autocomplete,
    bound_account_autocomplete,
)
from acgnbot.ai_storyteller import (  # noqa: E402
    MuseumAIStoryteller,
    build_career_story_payload,
    build_history_story_payload,
)
from acgnbot.museum_fun import (  # noqa: E402
    GACHA_MODE_ALL,
    GACHA_MODE_TOP3,
    MuseumCareerSelectView,
    MuseumGachaView,
    MuseumStoryView,
    build_museum_career_message,
    build_museum_career_with_data,
    build_museum_history_message,
    build_museum_history_with_data,
    draw_museum_gacha,
    resolve_museum_career_candidates,
)
import acgnbot.foundations as _foundations_mod  # noqa: E402
from acgnbot.foundations import (  # noqa: E402
    FoundationBrowserView,
    FoundationInvestSetupView,
    FoundationPreviewActionView,
    _build_foundations_list_embed,
    _format_foundation_threshold_status,
    _format_foundation_user_link,
    _join_foundation_lines_within_limit,
    _resolve_foundation_user_names,
    build_foundation_detail_embed,
    build_foundation_invest_alert_embed,
    build_foundation_preview_embed,
    channel_foundation_invest_autocomplete,
    diff_foundation_investments,
    format_auto_follow_summary,
    foundation_autocomplete,
    open_foundation_invest_setup,
    summarize_foundation_investors,
)
import acgnbot.season_report as _season_mod  # noqa: E402
from acgnbot.season_report import (  # noqa: E402
    SEASON_REPORT_TABS,
    SeasonReportView,
    build_season_report_embed,
)
import acgnbot.status_panel as _status_mod  # noqa: E402
from acgnbot.status_panel import (  # noqa: E402
    StatusLogView,
    _build_round_countdown_text,
    build_status_embed,
    build_status_log_embed,
)
import acgnbot.company_views as _company_views_mod  # noqa: E402
from acgnbot.charts import CHART_TIMEFRAME_PRESETS, build_company_chart_message  # noqa: E402
from acgnbot.company_views import (  # noqa: E402
    CompanyChartView,
    CompanyDashboardView,
    DividendsChartView,
    HoldingsActionView,
    _resolve_company_thumbnail,
    build_company_election_embed,
    build_company_embed,
    build_company_personal_holding_embed,
    build_company_profile_embed,
    build_directors_embed_and_options,
    build_holdings_embed,
    build_orders_embed,
    build_portfolio_dividends_embed,
    format_tax_summary,
    resolve_company_officers,
)
import acgnbot.subscriptions_view as _subscriptions_view_mod  # noqa: E402
from acgnbot.subscriptions_view import (  # noqa: E402
    CrossChannelUnsubscribeView,
    UnsubscribeView,
    _resolve_channel_label,
    build_cross_channel_unsubscribe_options,
    build_user_cross_channel_embed,
    _fetch_guild_member_checked,
    _is_discord_moderator,
    _list_channel_subscriber_ids,
    build_mod_non_admin_member_options,
    build_subscriptions_embed,
    build_unsubscribe_options,
    channel_order_alert_autocomplete,
    channel_price_alert_autocomplete,
    channel_schedule_autocomplete,
    channel_target_alert_autocomplete,
    channel_trade_alert_autocomplete,
    channel_vip_alert_autocomplete,
)
import acgnbot.vip_alerts as _vip_alerts_mod  # noqa: E402
from acgnbot.vip_alerts import (  # noqa: E402
    build_lv5_roster_change_embed,
    build_personal_vip_change_embed,
    build_rank7_lv4_threat_embed,
    compute_lv5_roster_diff,
    compute_personal_vip_changes,
    compute_rank7_lv4_threats,
    run_vip_watch_cycle,
)
import acgnbot.link_preview as _link_preview_mod  # noqa: E402
from acgnbot.link_preview import (  # noqa: E402
    build_acgn_link_previews,
)
import acgnbot.bind_view as _bind_view_mod  # noqa: E402
from acgnbot.bind_view import (  # noqa: E402
    BIND_VERIFY_COOLDOWN_SEC,
    BIND_VERIFY_TTL_SEC,
    BindVerifyView,
    _BIND_CODE_ALPHABET,
    _generate_bind_verify_code,
    _resolve_acgn_account_name,
)


BLACKLIST_DENY_MESSAGE = "⛔ 你已被列入 Bot 黑名單，無法使用此機器人的任何功能。"


class ACGNCommandTree(app_commands.CommandTree):
    """全域指令樹：在所有斜線指令與右鍵選單執行前進行跨伺服器黑名單檢查。"""

    async def interaction_check(self, interaction: discord.Interaction, /) -> bool:
        client = self.client
        if isinstance(client, ACGNStockBot) and interaction.user is not None:
            if client.is_blacklisted(interaction.user.id) and not await client.is_bot_owner(interaction.user.id):
                if not interaction.response.is_done():
                    try:
                        await interaction.response.send_message(
                            BLACKLIST_DENY_MESSAGE,
                            ephemeral=True,
                        )
                    except discord.HTTPException:
                        pass
                return False
        return True


class _ManagedBindUserLock:
    """具顯式持有者／等待者引用計數的綁定鎖，避免依賴 asyncio.Lock 私有 _waiters。"""

    def __init__(self, uid: int, refs: dict[int, int]) -> None:
        self._uid = int(uid)
        self._refs = refs
        self._lock = asyncio.Lock()

    def locked(self) -> bool:
        return self._lock.locked()

    async def acquire(self) -> bool:
        self._refs[self._uid] = self._refs.get(self._uid, 0) + 1
        try:
            return await self._lock.acquire()
        except BaseException:
            self._dec_ref()
            raise

    def release(self) -> None:
        self._lock.release()
        self._dec_ref()

    def _dec_ref(self) -> None:
        rem = self._refs.get(self._uid, 0) - 1
        if rem > 0:
            self._refs[self._uid] = rem
        else:
            self._refs.pop(self._uid, None)

    async def __aenter__(self) -> bool:
        await self.acquire()
        return True

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


class ACGNStockBot(
    discord.Client,
    OperationalLifecycleMixin,
    FoundationRuntimeMixin,
    MuseumSyncMixin,
    DDPHealthMixin,
    RoundSchedulerMixin,
    RealtimeDispatcherMixin,
):
    storyteller: Optional[MuseumAIStoryteller] = None
    _ddp_disconnect_grace_task: asyncio.Task | None = None
    _close_task: asyncio.Task[None] | None = None
    _close_completed: bool = False
    _ddp_disconnect_grace_gen: int | None = None
    _ddp_disconnect_started_mono: float = 0.0
    _ddp_disconnect_latest_reason: str = ""
    _ddp_disconnect_latest_retry_sec: float = 0.0
    _ddp_disconnect_in_flight_future: asyncio.Future[bool] | None = None
    _ddp_recovery_tasks: set[asyncio.Task] | None = None
    _ddp_disconnect_grace_config_version: int = 0
    _ddp_disconnect_grace_latest_sec: int | None = None

    def __init__(
        self,
        *,
        db_path: str | None = None,
        store: SubscriptionStore | None = None,
    ) -> None:
        super().__init__(intents=discord.Intents.default())
        self.tree = ACGNCommandTree(self)
        if store is not None:
            self.store = store
            try:
                store_db_path = str(store.db_path) if store.db_path else ""
            except AttributeError:
                store_db_path = ""
            resolved_db_path = db_path or store_db_path or os.getenv("DB_PATH", "acgn_bot.db")
        else:
            resolved_db_path = db_path or os.getenv("DB_PATH", "acgn_bot.db")
            self.store = SubscriptionStore(
                resolved_db_path,
                backup_dir=DB_BACKUP_DIR or None,
                auto_restore_on_startup=DB_AUTO_RESTORE_ON_STARTUP,
                require_existing_db=DB_REQUIRE_EXISTING_ON_STARTUP,
            )
        museum_cache_dir = os.getenv(
            "MUSEUM_CACHE_DIR",
            os.path.join(os.path.dirname(os.path.abspath(resolved_db_path)), "museum_cache"),
        )
        self.api = ACGNStockClient(
            cache_ttl=45.0,
            timeout=12.0,
            museum_cache_dir=museum_cache_dir,
            on_rate_limited=self._on_rate_limited,
        )
        self.storyteller = MuseumAIStoryteller(
            store=self.store,
            owner_only=AI_STORY_OWNER_ONLY,
            allowed_user_ids=self._get_env_owner_ids(),
        )
        self.blacklisted_user_ids: set[int] = self.store.list_blacklisted_user_ids()
        self._channel_guild_cache: dict[int, int] = {}
        self.company_catalog: list[dict] = self._load_json_meta("cache_company_catalog")
        self._persisted_company_catalog: list[dict] | None = [dict(c) for c in self.company_catalog]
        self.api.register_company_thumbnails(self.company_catalog)
        self.museum_rounds: list[dict] = self._load_json_meta("cache_museum_rounds")
        self._museum_rounds_from_preload: bool = False
        self._museum_migration_lock: asyncio.Lock | None = None
        self._museum_cache_lock: asyncio.Lock | None = None
        for _r in self.museum_rounds:
            if isinstance(_r, dict) and _r.get("title"):
                _r["title"] = normalize_museum_round_title(str(_r["title"]), _r.get("num"))
        self.fsc_member_ids: set[str] = set()
        self.user_roles_map: dict[str, list[str]] = self.store.get_all_user_roles()
        self.bound_display_names: dict[str, str] = self.store.get_all_bound_display_names()
        self.started_at: float = time.time()
        self._owner_ids: set[int] | None = None
        self._owner_ids_fetched_at: float = 0.0
        self._owner_ids_next_retry_at: float = 0.0
        self._owner_refresh_lock: asyncio.Lock | None = None
        self._last_manual_rank_sync_ts: float = 0.0
        self._rank_sync_lock: asyncio.Lock = asyncio.Lock()
        self._round_scheduler_task: asyncio.Task | None = None
        self._round_next_wake_ts: float | None = None
        self._round_next_event_label: str = "啟動同步中"
        self._new_round_unsub_flush_lock: asyncio.Lock | None = None
        self._museum_prefetch_task: asyncio.Task | None = None
        self._museum_prefetch_state: str = "排程待啟動" if MUSEUM_PREFETCH_ENABLED else "已停用"
        self._foundation_end_tasks: dict[str, asyncio.Task] = {}
        # 跨來源新單指紋配對去重（容許下單瞬間部分成交導致 orders 剩餘股數小於 companyLog 原始股數）
        self._recent_order_fingerprints: list[dict[str, Any]] = []
        self._in_flight_events: set[str] = set()
        # 依公司 ID 串行化股價／指定價位回呼，防止多 worker 並行覆寫舊價格快照
        self._company_price_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        # 統一即時推播與背景補發的 (event_key, channel_id) 鎖定，避免兩邊同時發送同一通知
        self._delivery_lock_stripes: tuple[asyncio.Lock, ...] = tuple(asyncio.Lock() for _ in range(256))
        self._user_delivery_lock_stripes: tuple[asyncio.Lock, ...] = tuple(asyncio.Lock() for _ in range(64))
        # 依新創 ID 串行化投資異動回呼，確保同一新創的通知按 DDP 接收順序送出
        self._foundation_invest_lock_stripes: tuple[asyncio.Lock, ...] = tuple(asyncio.Lock() for _ in range(64))
        self._settled_foundation_ids: set[str] = set()
        self._watchers_sync_dirty: bool = False
        self._foundation_snapshots_dirty: bool = False
        self._foundation_snapshots_restore_pending: bool = False
        self._foundation_snapshots_pending_upserts: dict[str, list[dict]] = {}
        self._foundation_snapshots_pending_removals: set[str] = set()
        self._foundation_sub_baselines: dict[str, dict[str, list[dict]]] = {}
        self._health_file: str = os.getenv("HEALTH_FILE", "bot_health.json")
        self._discord_ready: bool = False
        self._market_window_tasks: dict[tuple[str, int], asyncio.Task] = {}
        self._last_notified_market_begin: dict[str, int] = {}
        self._mention_link_cooldowns: dict[int, float] = {}
        self._pending_binds: dict[int, dict[str, object]] = {}
        self._bind_user_locks: dict[int, _ManagedBindUserLock] = {}
        self._bind_user_lock_refs: dict[int, int] = {}
        self._bind_state_generations: dict[int, int] = {}
        self._acgn_bind_state_generations: dict[str, int] = {}
        self._bind_state_gen_ts: dict[int, float] = {}
        self._acgn_bind_state_gen_ts: dict[str, float] = {}
        self._active_bind_discord_refs: dict[int, int] = {}
        self._active_bind_acgn_refs: dict[str, int] = {}
        self._last_ddp_disconnect_notice_ts: float = 0.0
        self._last_ddp_disconnect_retry_ts: float = 0.0
        self._ddp_disconnect_generation: int = 0
        self._ddp_disconnect_in_flight_gen: int | None = None
        self._ddp_disconnect_grace_task: asyncio.Task | None = None
        self._ddp_disconnect_grace_gen: int | None = None
        self._ddp_disconnect_started_mono: float = 0.0
        self._ddp_disconnect_latest_reason: str = ""
        self._ddp_disconnect_latest_retry_sec: float = 0.0
        self._ddp_disconnect_in_flight_future: asyncio.Future[bool] | None = None
        self._ddp_recovery_tasks: set[asyncio.Task] = set()
        self._ddp_disconnect_grace_config_version: int = 0
        self._ddp_disconnect_grace_latest_sec: int | None = None
        self._last_ddp_partial_failure_notice_ts: float = 0.0
        self._ddp_partial_failure_generation: int = 0
        self._ddp_sync_pending_since_mono: float = 0.0
        self._ddp_sync_stalled_alerted: bool = False
        self._last_ddp_sync_stalled_notice_ts: float = 0.0
        self._last_ddp_sync_stalled_log_ts: float = 0.0
        self._meta_json_lock = threading.Lock()
        self._last_delivery_prune_ts: float = 0.0
        self._last_rate_limit_notice_ts: dict[str, float] = {}
        self._shutdown_notified: bool = False
        self._sigterm_triggered: bool = False
        self._shutdown_signal_name: str = ""
        self._close_task: asyncio.Task[None] | None = None
        self._close_completed: bool = False
        self._prev_alive_ts_raw: str | None = None
        self._prev_boot_id: str | None = None
        self._prev_git_sha: str | None = None
        self._prev_shutdown_clean: str | None = None
        self._prev_shutdown_reason: str | None = None
        self._restart_marker_path: str = ".restart_reason.json"
        self._db_backup_lock: asyncio.Lock | None = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self.realtime = DDPRealtimeWatcher(
            on_company_changed=self._on_realtime_company_changed,
            on_order_added=self._on_realtime_order_added,
            on_order_cancelled=self._on_realtime_order_cancelled,
            on_foundation_added=self._on_realtime_foundation_added,
            on_foundation_changed=self._on_realtime_foundation_changed,
            on_trade_added=self._on_realtime_trade_added,
            on_variable_changed=self._on_realtime_variable_changed,
            on_log_ready=self._on_realtime_log_ready,
            on_connection_state=self._on_realtime_connection_state,
            on_rate_limited=self._on_rate_limited,
        )

    OWNER_CACHE_TTL_SEC: float = 600.0
    OWNER_CACHE_MAX_STALE_SEC: float = 1800.0
    OWNER_CACHE_RETRY_BACKOFF_SEC: float = 60.0

    @staticmethod
    def _get_env_owner_ids() -> set[int]:
        """讀取環境變數 BOT_OWNER_ID／BOT_OWNER_IDS 指定的獨立可信任擁有者 ID（不受 Discord API 故障影響）。"""
        owners: set[int] = set()
        raw_env = os.getenv("BOT_OWNER_ID", "") or os.getenv("BOT_OWNER_IDS", "")
        for part in raw_env.split(","):
            part = part.strip()
            if part.isdigit():
                owners.add(int(part))
        return owners

    def _get_owner_refresh_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_owner_refresh_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._owner_refresh_lock = lock
        return lock

    USER_INSTALL_COUNT_CACHE_TTL_SEC: float = 300.0
    USER_INSTALL_COUNT_RETRY_BACKOFF_SEC: float = 60.0

    def _get_user_install_refresh_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_user_install_refresh_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._user_install_refresh_lock = lock
        return lock

    def _cache_user_install_count_from_app_info(self, app_info: object, now_mono: float | None = None) -> int | None:
        """從 Discord AppInfo 萃取並快取 approximate_user_install_count（欄位缺漏時亦快取 None 並套用 TTL）。"""
        raw_cnt = getattr(app_info, "approximate_user_install_count", None)
        ts = time.monotonic() if now_mono is None else now_mono
        self._user_install_count_has_cache = True
        self._user_install_count_fetched_at = ts
        self._user_install_count_next_retry_at = 0.0
        if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and raw_cnt >= 0:
            self._user_install_count_cache = raw_cnt
            return raw_cnt
        self._user_install_count_cache = None
        return None

    async def get_approximate_user_install_count(self, *, force_refresh: bool = False) -> int | None:
        """取得 Discord Bot 個人應用程式安裝（User Install）估計人數，含短期快取、空值快取、並行合併、失敗退避與逾時降級。"""
        ttl = float(getattr(self, "USER_INSTALL_COUNT_CACHE_TTL_SEC", 300.0))
        retry_backoff = max(0.0, float(getattr(self, "USER_INSTALL_COUNT_RETRY_BACKOFF_SEC", 60.0)))
        now_mono = time.monotonic()
        has_cache = bool(getattr(self, "_user_install_count_has_cache", False))
        cached = getattr(self, "_user_install_count_cache", None)
        fetched_at = float(getattr(self, "_user_install_count_fetched_at", 0.0))
        next_retry_at = float(getattr(self, "_user_install_count_next_retry_at", 0.0))
        cache_fresh = has_cache and not force_refresh and (now_mono - fetched_at) < ttl
        if cache_fresh or (not force_refresh and now_mono < next_retry_at):
            return cached

        async with self._get_user_install_refresh_lock():
            now_mono = time.monotonic()
            has_cache = bool(getattr(self, "_user_install_count_has_cache", False))
            cached = getattr(self, "_user_install_count_cache", None)
            fetched_at = float(getattr(self, "_user_install_count_fetched_at", 0.0))
            next_retry_at = float(getattr(self, "_user_install_count_next_retry_at", 0.0))
            cache_fresh = has_cache and not force_refresh and (now_mono - fetched_at) < ttl
            if cache_fresh or (not force_refresh and now_mono < next_retry_at):
                return cached
            try:
                app_info = await asyncio.wait_for(self.application_info(), timeout=2.0)
                return self._cache_user_install_count_from_app_info(app_info, time.monotonic())
            except Exception as exc:
                self._user_install_count_next_retry_at = time.monotonic() + min(retry_backoff, ttl)
                log.debug("取得 Discord 使用者安裝估計人數失敗，沿用快取或顯示未知: %s", exc)
                return cached

    def _sync_storyteller_owner_ids(self) -> None:
        """將環境變數擁有者與已驗證的 Discord App Owner／Team 管理員同步至 AI 說書人白名單。"""
        if self.storyteller is None:
            return
        merged = self._get_env_owner_ids()
        if self._owner_ids:
            merged |= set(self._owner_ids)
        self.storyteller.set_allowed_user_ids(merged)

    async def _refresh_discord_owner_ids(self, *, force_refresh: bool = False) -> float:
        """依 TTL、退避與最長寬限期刷新 Discord App Owner／Team 管理員快取，並同步至 AI 說書人白名單。"""
        ttl = float(getattr(self, "OWNER_CACHE_TTL_SEC", 600.0))
        max_stale = max(ttl, float(getattr(self, "OWNER_CACHE_MAX_STALE_SEC", 1800.0)))
        retry_backoff = max(0.0, float(getattr(self, "OWNER_CACHE_RETRY_BACKOFF_SEC", 60.0)))
        now_mono = time.monotonic()
        fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
        next_retry_at = float(getattr(self, "_owner_ids_next_retry_at", 0.0))
        cache_fresh = self._owner_ids is not None and not force_refresh and (now_mono - fetched_at) < ttl

        if force_refresh or (not cache_fresh and now_mono >= next_retry_at):
            async with self._get_owner_refresh_lock():
                now_mono = time.monotonic()
                fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
                next_retry_at = float(getattr(self, "_owner_ids_next_retry_at", 0.0))
                cache_fresh = self._owner_ids is not None and not force_refresh and (now_mono - fetched_at) < ttl
                need_fetch = force_refresh or (not cache_fresh and now_mono >= next_retry_at)
                if need_fetch:
                    team_owners: set[int] = set()
                    app_info_ok = False
                    try:
                        refresh_timeout = max(0.1, float(getattr(self, "OWNER_REFRESH_TIMEOUT_SEC", 1.5)))
                        app_info = await asyncio.wait_for(self.application_info(), timeout=refresh_timeout)
                        self._cache_user_install_count_from_app_info(app_info, now_mono)
                        team = getattr(app_info, "team", None)
                        if team:
                            team_owner_id = getattr(team, "owner_id", None)
                            if team_owner_id:
                                team_owners.add(int(team_owner_id))
                            for member in getattr(team, "members", None) or []:
                                state = getattr(member, "membership_state", None)
                                state_name = getattr(state, "name", str(state or "")).lower()
                                if state is not None and state_name not in ("accepted", "2"):
                                    continue
                                role = getattr(member, "role", None)
                                role_val = str(
                                    getattr(role, "value", getattr(role, "name", role or ""))
                                ).lower()
                                if role_val in ("owner", "admin") or (
                                    team_owner_id and int(member.id) == int(team_owner_id)
                                ):
                                    team_owners.add(int(member.id))
                        elif getattr(app_info, "owner", None):
                            team_owners.add(int(app_info.owner.id))
                        app_info_ok = True
                    except Exception as exc:
                        log.warning("取得 Bot 擁有者資訊失敗（稍後呼叫將自動重試）: %s", exc)

                    if app_info_ok:
                        self._owner_ids = team_owners
                        self._owner_ids_fetched_at = now_mono
                        self._owner_ids_next_retry_at = 0.0
                        self._sync_storyteller_owner_ids()
                    else:
                        # 無論首次失敗或過期刷新失敗一律設定退避時間，防止 Discord API 故障時反覆呼叫
                        self._owner_ids_next_retry_at = now_mono + min(retry_backoff, ttl)
                        if self._owner_ids is not None and (now_mono - fetched_at) >= max_stale:
                            # 超過最長寬限期仍無法向 Discord 驗證：fail-closed 失效過期 Team 管理員快取並保留退避
                            self._owner_ids = None
                            self._sync_storyteller_owner_ids()

        # 若因退避尚未重試但已超過 max_stale，亦主動 fail-closed 收窄白名單
        fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
        if self._owner_ids is not None and fetched_at > 0.0 and (time.monotonic() - fetched_at) >= max_stale:
            self._owner_ids = None
            self._sync_storyteller_owner_ids()
        return max_stale

    async def _ensure_storyteller_owners_synced(self, user_id: int) -> None:
        """於 owner_only 模式每次操作皆執行受 TTL 與 fail-closed 保護的 Team 名單同步（即使觸發者為環境變數擁有者亦然）。"""
        _ = user_id
        if (
            self.storyteller is not None
            and self.storyteller.is_enabled
            and self.storyteller.owner_only
        ):
            await self._refresh_discord_owner_ids()

    async def is_bot_owner(self, user_id: int, *, force_refresh: bool = False) -> bool:
        """檢查使用者是否為 Bot 擁有者／Developer Team 管理員。
        環境變數指定的擁有者與 Discord Team 名單採合併模式：環境變數常駐有效，Discord Team 名單依 TTL 刷新並設最長寬限期（超時未刷新則 fail-closed）。
        """
        uid = int(user_id)
        if uid in self._get_env_owner_ids():
            return True

        max_stale = await self._refresh_discord_owner_ids(force_refresh=force_refresh)
        if self._owner_ids is None:
            return False
        fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
        if fetched_at > 0.0 and (time.monotonic() - fetched_at) >= max_stale:
            return False
        return uid in self._owner_ids

    def refresh_bound_display_names_sync(self) -> dict[str, str]:
        """從 SQLite 重載所有已綁定玩家的公開自訂顯示名稱至記憶體快取。"""
        mapping = self.store.get_all_bound_display_names()
        self.bound_display_names = mapping
        return mapping

    async def get_effective_sub_quota(
        self,
        user_id: int,
        *,
        quota_override: int | None = None,
    ) -> int:
        """回傳使用者適用的單類跨頻道訂閱上限；設為 0 或 Bot 擁有者自動豁免回傳 0。"""
        limit = USER_SUB_QUOTA_PER_TYPE if quota_override is None else int(quota_override)
        if limit <= 0:
            return 0
        try:
            if await self.is_bot_owner(user_id):
                return 0
        except AttributeError:
            pass
        return limit

    @staticmethod
    def format_sub_quota_error(sub_type: str, current: int, limit: int) -> str:
        label = SUB_QUOTA_TYPE_LABELS.get(sub_type, sub_type)
        return (
            f"⛔ 您的「**{label}**」跨頻道訂閱已達上限（目前 `{current}/{limit}` 筆）。\n"
            "請先使用 `/subscriptions`（選擇「我的全部跨頻道訂閱」）清理不需要的舊訂閱後再新增。"
        )

    async def check_sub_quota_or_error(
        self,
        user_id: int,
        sub_type: str,
        *,
        channel_id: int = 0,
        existing_key: str = "",
        existing_extra_key: str = "",
        new_count: int = 1,
        quota_override: int | None = None,
    ) -> str | None:
        """檢查使用者單類訂閱跨頻道配額；Bot 擁有者與更新既存訂閱自動豁免。超限時回傳提示訊息，否則回傳 None。"""
        limit = await self.get_effective_sub_quota(user_id, quota_override=quota_override)
        if limit <= 0:
            return None
        allowed, current, eff_limit = await self._run_db(
            self.store.check_user_sub_quota,
            user_id,
            sub_type,
            limit,
            channel_id=channel_id,
            existing_key=existing_key,
            existing_extra_key=existing_extra_key,
            new_count=new_count,
        )
        if allowed:
            return None
        return self.format_sub_quota_error(sub_type, current, eff_limit)

    def is_blacklisted(self, user_id: int) -> bool:
        """O(1) 檢查使用者是否在全域黑名單內（環境變數擁有者與有效期限內之 Team 管理員豁免）。"""
        uid = int(user_id)
        if uid in self._get_env_owner_ids():
            return False
        if self._owner_ids is not None:
            ttl = float(getattr(self, "OWNER_CACHE_TTL_SEC", 600.0))
            max_stale = max(ttl, float(getattr(self, "OWNER_CACHE_MAX_STALE_SEC", 1800.0)))
            fetched_at = float(getattr(self, "_owner_ids_fetched_at", 0.0))
            if (fetched_at <= 0.0 or (time.monotonic() - fetched_at) < max_stale) and uid in self._owner_ids:
                return False
        return uid in self.blacklisted_user_ids

    def _load_json_meta(self, key: str) -> list[dict]:
        raw = self.store.get_meta(key)
        if not raw:
            return []
        try:
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_json_meta(self, key: str, items: list[dict]) -> bool:
        try:
            self.store.set_meta(key, json.dumps(items, ensure_ascii=False))
            return True
        except Exception as exc:
            log.warning("寫入快取 %s 失敗: %s", key, exc)
            return False

    def is_round_scheduler_running(self) -> bool:
        return bool(self._round_scheduler_task and not self._round_scheduler_task.done())

    def get_current_intervals(self) -> dict[str, int]:
        def _read_int(key: str, default: int, lo: int, hi: int) -> int:
            clamped_default = max(lo, min(hi, int(default)))
            raw = self.store.get_meta(key)
            if raw is None:
                return clamped_default
            try:
                return max(lo, min(hi, int(raw)))
            except ValueError:
                return clamped_default

        return {
            "schedule_check_sec": _read_int("interval_schedule_check_sec", SCHEDULE_CHECK_SECONDS, 15, 300),
            "catalog_refresh_min": _read_int("interval_catalog_refresh_min", CATALOG_REFRESH_MINUTES, 5, 120),
            "rank_sync_hours": _read_int("interval_rank_sync_hours", RANK_SYNC_HOURS, 1, 48),
            "vip_watch_min": _read_int("interval_vip_watch_min", VIP_WATCH_MINUTES, 3, 180),
            "ddp_disconnect_grace_sec": _read_int(
                "interval_ddp_disconnect_grace_sec", DDP_DISCONNECT_GRACE_SEC, 0, 300
            ),
        }

    def _get_ddp_disconnect_grace_sec(self) -> int:
        return int(self.get_current_intervals()["ddp_disconnect_grace_sec"])

    def _save_intervals_to_db(
        self,
        schedule_check_sec: int | None = None,
        catalog_refresh_min: int | None = None,
        rank_sync_hours: int | None = None,
        vip_watch_min: int | None = None,
        ddp_disconnect_grace_sec: int | None = None,
    ) -> dict[str, int]:
        """將非 None 的排程週期設定寫入 SQLite 並回傳最新設定字典（純 DB 操作，可安全於執行緒池執行）。"""
        if schedule_check_sec is not None:
            self.store.set_meta(
                "interval_schedule_check_sec", str(max(15, min(300, int(schedule_check_sec))))
            )
        if catalog_refresh_min is not None:
            self.store.set_meta(
                "interval_catalog_refresh_min", str(max(5, min(120, int(catalog_refresh_min))))
            )
        if rank_sync_hours is not None:
            self.store.set_meta(
                "interval_rank_sync_hours", str(max(1, min(48, int(rank_sync_hours))))
            )
        if vip_watch_min is not None:
            self.store.set_meta(
                "interval_vip_watch_min", str(max(3, min(180, int(vip_watch_min))))
            )
        if ddp_disconnect_grace_sec is not None:
            self.store.set_meta(
                "interval_ddp_disconnect_grace_sec",
                str(max(0, min(300, int(ddp_disconnect_grace_sec)))),
            )
        return self.get_current_intervals()

    def apply_loop_intervals(self, cfg: dict[str, int]) -> dict[str, int]:
        """唯一執行所有可變背景 Loop `.change_interval()` 的純事件迴圈入口（零 SQLite I/O；ddp_sync_watchdog_loop 固定 30 秒）。"""
        self.scheduled_push_loop.change_interval(seconds=cfg["schedule_check_sec"])
        self.refresh_company_catalog_loop.change_interval(minutes=cfg["catalog_refresh_min"])
        self.refresh_rank_users_loop.change_interval(hours=cfg["rank_sync_hours"])
        self.vip_watch_loop.change_interval(minutes=max(3, cfg["vip_watch_min"]))
        backup_hours = max(1, min(24, int(DB_BACKUP_INTERVAL_HOURS)))
        self.daily_db_backup_loop.change_interval(hours=backup_hours)
        return cfg

    def apply_intervals(
        self,
        schedule_check_sec: int | None = None,
        catalog_refresh_min: int | None = None,
        rank_sync_hours: int | None = None,
        vip_watch_min: int | None = None,
        ddp_disconnect_grace_sec: int | None = None,
    ) -> dict[str, int]:
        cfg = self._save_intervals_to_db(
            schedule_check_sec=schedule_check_sec,
            catalog_refresh_min=catalog_refresh_min,
            rank_sync_hours=rank_sync_hours,
            vip_watch_min=vip_watch_min,
            ddp_disconnect_grace_sec=ddp_disconnect_grace_sec,
        )
        return self.apply_loop_intervals(cfg)

    async def sync_realtime_watchers(self) -> None:
        """從 SQLite 彙整所有訂閱項目並同步到單一常駐 DDP 長連線。"""
        try:
            company_ids: set[str] = set()
            for a in await self._run_db(self.store.list_all_price_alerts):
                company_ids.add(a.company_id)
            for t in await self._run_db(self.store.list_all_target_price_alerts):
                company_ids.add(t.company_id)
            for s in await self._run_db(self.store.list_due_scheduled_subs, now_ts=time.time() + 86400 * 365):
                company_ids.add(s.company_id)

            order_watches: dict[str, set[str]] = defaultdict(set)
            for o in await self._run_db(self.store.list_all_order_alerts):
                if o.watch_type in ("both", "buy"):
                    order_watches[o.company_id].add("buy")
                if o.watch_type in ("both", "sell"):
                    order_watches[o.company_id].add("sell")

            watch_foundations = True  # 常駐監聽新創計畫以自動排定 12 小時結算與新股快取補查（單一長連線，0 次/分）
            trade_company_ids = {t.company_id for t in await self._run_db(self.store.list_all_trade_alerts)}
            await self.realtime.sync_subscriptions(
                company_ids=company_ids,
                order_watches=order_watches,
                watch_foundations=watch_foundations,
                trade_company_ids=trade_company_ids,
            )
            self._watchers_sync_dirty = False
        except Exception:
            self._watchers_sync_dirty = True
            raise

    async def _retry_dirty_realtime_watchers_if_needed(self) -> bool:
        """若先前 sync_realtime_watchers 失敗（_watchers_sync_dirty=True），由背景排程補跑直到同步成功。"""
        if not getattr(self, "_watchers_sync_dirty", False):
            return False
        try:
            await self.sync_realtime_watchers()
            log.info("背景補同步 DDP 即時訂閱成功，已清除 _watchers_sync_dirty 旗標。")
            return True
        except Exception as exc:
            log.warning("背景補同步 DDP 即時訂閱仍失敗，將於下輪排程重試: %s", exc)
            return False

    async def setup_hook(self) -> None:
        # 先快照上一個進程留下的存活時間與重啟追蹤中繼資料，避免排程搶先覆寫
        self._prev_alive_ts_raw = await self._run_db(self.store.get_meta, "last_alive_ts")
        self._prev_boot_id = await self._run_db(self.store.get_meta, "last_boot_id")
        self._prev_git_sha = await self._run_db(self.store.get_meta, "last_git_sha")
        self._prev_shutdown_clean = await self._run_db(self.store.get_meta, "last_shutdown_clean")
        self._prev_shutdown_reason = await self._run_db(self.store.get_meta, "last_shutdown_reason")
        await self.tree.sync()
        cfg = await self._run_db(self.get_current_intervals)
        self.apply_loop_intervals(cfg)
        await self.sync_realtime_watchers()
        try:
            persisted_snaps = await self._run_db(self._restore_foundation_invest_snapshots_for_realtime)
            if persisted_snaps and hasattr(self.realtime, "seed_foundation_invest_snapshots"):
                self.realtime.seed_foundation_invest_snapshots(persisted_snaps)
            self._foundation_snapshots_restore_pending = False
        except Exception as snap_exc:
            self._foundation_snapshots_restore_pending = True
            log.warning("啟動載入持久化新創投資快照失敗，已標記背景重試: %s", snap_exc)
        self.realtime.start()
        self.refresh_company_catalog_loop.start()
        self.refresh_rank_users_loop.start()
        self._round_scheduler_task = asyncio.create_task(self._run_round_scheduler())
        self.scheduled_push_loop.start()
        self.ddp_sync_watchdog_loop.start()
        self.vip_watch_loop.start()
        self.daily_db_backup_loop.start()
        asyncio.create_task(self._preload_museum_rounds())
        asyncio.create_task(self._preload_fsc_members())
        asyncio.create_task(self._bootstrap_foundation_schedules())
        if MUSEUM_PREFETCH_ENABLED:
            self.start_museum_prefetch(initial_delay=20.0)
        try:
            loop = asyncio.get_running_loop()
            def _on_sigterm() -> None:
                if self._sigterm_triggered:
                    return
                self._sigterm_triggered = True
                self._shutdown_signal_name = "SIGTERM"
                log.info("收到 SIGTERM 訊號，開始執行優雅關機並發送系統關閉通知...")
                self._ensure_close_task()
            loop.add_signal_handler(signal.SIGTERM, _on_sigterm)
        except (NotImplementedError, RuntimeError):
            pass
        asyncio.create_task(self._notify_startup_ready())
        log.info("Slash commands synced, realtime DDP watcher & background tasks started. intervals=%s", cfg)

    async def _preload_fsc_members(self, force: bool = False) -> set[str]:
        try:
            ids = await self.api.get_fsc_member_ids(use_cache=not force)
            self.fsc_member_ids = ids
            log.info("已載入金管會成員標示名單，共 %d 位。", len(self.fsc_member_ids))
        except Exception as exc:
            log.warning("預載金管會成員名單失敗: %s", exc)
        return self.fsc_member_ids

    async def on_message(self, message: discord.Message) -> None:
        """收到 @Bot 提及或私訊時，內含 ACGN／博物館連結則回覆預覽卡片，否則回覆 Bot 使用說明（免 Message Content Intent）。"""
        if message.author.bot or self.user is None or message.author.id == self.user.id:
            return
        is_dm = isinstance(message.channel, discord.DMChannel)
        is_mentioned = self.user in message.mentions
        if is_mentioned and getattr(message, "reference", None) is not None:
            raw_content = message.content or ""
            if f"<@{self.user.id}>" not in raw_content and f"<@!{self.user.id}>" not in raw_content:
                is_mentioned = False
        if not (is_mentioned or is_dm):
            return
        if self.is_blacklisted(message.author.id) and not await self.is_bot_owner(message.author.id):
            return

        now = time.time()
        last_ts = self._mention_link_cooldowns.get(message.author.id, 0.0)
        if now - last_ts < 5.0:
            return
        self._mention_link_cooldowns[message.author.id] = now
        if len(self._mention_link_cooldowns) > 500:
            cutoff = now - 30.0
            self._mention_link_cooldowns = {
                uid: ts for uid, ts in self._mention_link_cooldowns.items() if ts >= cutoff
            }

        links = extract_acgn_links(message.content or "")
        if not links:
            try:
                await message.reply(embed=build_bot_help_embed(self.user), mention_author=False)
            except (discord.Forbidden, discord.HTTPException) as exc:
                log.debug("回覆 @Bot 使用說明失敗: %s", exc)
            return

        try:
            async with message.channel.typing():
                embeds, view, notes = await build_acgn_link_previews(
                    links,
                    requester_id=message.author.id,
                    max_items=3,
                )
        except discord.Forbidden:
            embeds, view, notes = await build_acgn_link_previews(
                links,
                requester_id=message.author.id,
                max_items=3,
            )
        except Exception as exc:
            log.warning("處理 @Bot 連結預覽失敗: %s", exc)
            return

        note_text = "\n".join(f"ℹ️ {n}" for n in notes) if notes else None
        try:
            if embeds:
                kwargs: dict = {"embeds": embeds, "mention_author": False}
                if note_text:
                    kwargs["content"] = note_text
                if view is not None:
                    kwargs["view"] = view
                await message.reply(**kwargs)
            elif note_text:
                await message.reply(content=note_text, mention_author=False)
        except (discord.Forbidden, discord.HTTPException) as exc:
            log.debug("回覆 @Bot 連結預覽失敗: %s", exc)

    async def _record_channel_guild(self, channel_id: int | None, guild_id: int | None) -> None:
        """持久化頻道／討論串所屬伺服器 ID（記憶體快取去重，避免重複寫入 SQLite）。"""
        cid = int(channel_id or 0)
        gid = int(guild_id or 0)
        if cid <= 0 or gid <= 0:
            return
        if not hasattr(self, "_channel_guild_cache"):
            self._channel_guild_cache = {}
        if self._channel_guild_cache.get(cid) == gid:
            return
        try:
            await self._run_db(self.store.upsert_channel_guild, cid, gid)
            self._channel_guild_cache[cid] = gid
        except Exception as exc:
            log.debug("記錄頻道與伺服器對應失敗 (ch=%s, guild=%s): %s", cid, gid, exc)

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        await self._record_channel_guild(
            getattr(interaction, "channel_id", None),
            getattr(interaction, "guild_id", None),
        )

    async def on_ready(self) -> None:
        self._write_health_status(discord_ready=True)
        log.info("Discord Gateway 已就緒：%s (PID=%d)", self.user, os.getpid())
        if not hasattr(self, "_channel_guild_cache"):
            self._channel_guild_cache = {}
        pairs: list[tuple[int, int]] = []
        for g in (getattr(self, "guilds", None) or ()):
            gid = int(getattr(g, "id", 0) or 0)
            if gid <= 0:
                continue
            for obj in tuple(getattr(g, "channels", None) or ()) + tuple(getattr(g, "threads", None) or ()):
                cid = int(getattr(obj, "id", 0) or 0)
                if cid > 0 and self._channel_guild_cache.get(cid) != gid:
                    pairs.append((cid, gid))
        if pairs:
            try:
                await self._run_db(self.store.upsert_channel_guilds_batch, pairs)
                for cid, gid in pairs:
                    self._channel_guild_cache[cid] = gid
            except Exception as exc:
                log.warning("啟動時回填頻道與伺服器對應表失敗: %s", exc)
        # 補查既有訂閱中尚未建立 guild_id 映射的歷史頻道／已封存討論串（例如升級前已封存而不在快取者）
        try:
            subscribed_cids = await self._run_db(self.store.list_all_subscribed_channel_ids)
            mapped_cids = await self._run_db(self.store.list_mapped_channel_ids)
            unmapped_cids = sorted(
                cid for cid in subscribed_cids
                if cid > 0 and cid not in mapped_cids and cid not in self._channel_guild_cache
            )
            fetched_pairs: list[tuple[int, int]] = []
            dead_cids: list[int] = []
            for cid in unmapped_cids:
                ch = self.get_channel(cid)
                if ch is None:
                    try:
                        ch = await self.fetch_channel(cid)
                    except discord.NotFound as exc:
                        err_code = getattr(exc, "code", None)
                        if err_code in (None, 10003, 10004):
                            dead_cids.append(cid)
                        else:
                            log.warning(
                                "啟動時補查頻道 %s 遇到 404 (code=%s)，暫保留訂閱: %s",
                                cid,
                                err_code,
                                exc,
                            )
                        ch = None
                    except discord.Forbidden as exc:
                        log.info("啟動時補查頻道 %s 無存取權限 (403)，保留訂閱: %s", cid, exc)
                        ch = None
                    except Exception as exc:
                        log.warning("啟動時補查頻道 %s 遇到暫時性錯誤，保留訂閱待下次重試: %s", cid, exc)
                        ch = None
                if ch is None:
                    continue
                g_obj = getattr(ch, "guild", None)
                gid = int(getattr(g_obj, "id", 0) or getattr(ch, "guild_id", 0) or 0)
                if gid > 0:
                    fetched_pairs.append((cid, gid))
            if fetched_pairs:
                await self._run_db(self.store.upsert_channel_guilds_batch, fetched_pairs)
                for cid, gid in fetched_pairs:
                    self._channel_guild_cache[cid] = gid
            if dead_cids:
                await self._cleanup_dead_channels(dead_cids, reason="on_ready_backfill_404")
        except Exception as exc:
            log.warning("啟動時補查歷史封存討論串對應失敗: %s", exc)

    async def on_disconnect(self) -> None:
        self._write_health_status(discord_ready=False)

    async def on_resumed(self) -> None:
        self._write_health_status(discord_ready=True)

    async def _cleanup_dead_channels(self, channel_ids: list[int] | set[int] | tuple[int, ...], *, reason: str) -> int:
        """自動清理已刪除頻道／討論串或退群伺服器的殭屍訂閱並同步 DDP 監控。"""
        cids = sorted({int(c) for c in channel_ids if int(c) > 0})
        if not cids:
            return 0
        try:
            res = await self._run_db(self.store.remove_channels_subscriptions, cids)
        except Exception as exc:
            log.warning("自動清理失效頻道訂閱失敗 (%s, 頻道數=%d): %s", reason, len(cids), exc)
            return 0
        if hasattr(self, "_channel_guild_cache") and isinstance(self._channel_guild_cache, dict):
            for cid in cids:
                self._channel_guild_cache.pop(cid, None)
        total_subs = int(res.get("total_subs", 0) or 0)
        pruned_pending = int(res.get("pruned_pending", 0) or 0)
        if total_subs > 0 or pruned_pending > 0:
            log.info(
                "已自動清理失效頻道訂閱 (%s)：頻道=%d、移除訂閱=%d、清除待補發=%d",
                reason,
                len(cids),
                total_subs,
                pruned_pending,
            )
        if total_subs > 0:
            try:
                await self.sync_realtime_watchers()
            except Exception as exc:
                self._watchers_sync_dirty = True
                log.warning("清理失效頻道訂閱後同步即時監控失敗 (%s)，已標記背景重試: %s", reason, exc)
        return total_subs

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        gid = int(getattr(guild, "id", 0) or 0)
        cids = [
            int(ch.id)
            for ch in (getattr(guild, "channels", None) or ())
            if getattr(ch, "id", None)
        ]
        cids.extend(
            int(th.id)
            for th in (getattr(guild, "threads", None) or ())
            if getattr(th, "id", None)
        )
        if gid > 0:
            try:
                persisted = await self._run_db(self.store.get_channel_ids_by_guild, gid)
                cids.extend(persisted)
            except Exception as exc:
                log.warning("退群清理查詢持久化頻道對應失敗 (guild=%s): %s", gid, exc)
        await self._cleanup_dead_channels(cids, reason=f"guild_remove:{gid}")

    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        cids: list[int] = []
        if getattr(channel, "id", None):
            cids.append(int(channel.id))
        cids.extend(
            int(th.id)
            for th in (getattr(channel, "threads", None) or ())
            if getattr(th, "id", None)
        )
        await self._cleanup_dead_channels(cids, reason=f"channel_delete:{getattr(channel, 'id', 0)}")

    async def on_thread_delete(self, thread: discord.Thread) -> None:
        if getattr(thread, "id", None):
            await self._cleanup_dead_channels([int(thread.id)], reason=f"thread_delete:{int(thread.id)}")

    async def on_raw_thread_delete(self, payload: discord.RawThreadDeleteEvent) -> None:
        tid = getattr(payload, "thread_id", None)
        if tid:
            await self._cleanup_dead_channels([int(tid)], reason=f"raw_thread_delete:{int(tid)}")

    def _ensure_close_task(self) -> asyncio.Task[None]:
        """建立或重用單一共用的優雅關機任務，避免 SIGTERM 與 __aexit__ 競態重複執行 close()。"""
        existing = self._close_task
        if existing is not None and not existing.done():
            return existing
        task: asyncio.Task[None] = asyncio.create_task(self._close_impl())
        self._close_task = task
        return task

    async def _await_close_task_uninterruptibly(self, close_task: asyncio.Task[None]) -> None:
        """等候共用關機任務完成；若等候期間遭外部取消，仍待清理完成後再重拋 CancelledError。"""
        cancelled_exc: asyncio.CancelledError | None = None
        while not close_task.done():
            try:
                await asyncio.shield(close_task)
            except asyncio.CancelledError as exc:
                cancelled_exc = exc
            except Exception as exc:
                log.warning("等待優雅關機任務完成時發生錯誤: %s", exc)
                break
        if cancelled_exc is not None:
            raise cancelled_exc

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        close_task = self._close_task
        if close_task is None or close_task.done():
            if self.is_closed() or self._close_completed:
                return
            close_task = self._ensure_close_task()
        try:
            await self._await_close_task_uninterruptibly(close_task)
        finally:
            if not self.is_closed():
                try:
                    await super().close()
                except Exception as exc:
                    log.warning("優雅關機後備關閉 Discord Client 失敗: %s", exc)

    async def close(self) -> None:
        if self._close_completed:
            return
        await self._await_close_task_uninterruptibly(self._ensure_close_task())

    async def _close_impl(self) -> None:
        if self._close_completed:
            return
        shutdown_reason = "未知原因"
        cleanup_ok = True
        try:
            try:
                shutdown_reason = await self._detect_shutdown_reason()
                await self._run_db(
                    self.store.set_meta_many,
                    {
                        "last_alive_ts": str(int(time.time())),
                        "last_shutdown_clean": "0",
                        "last_shutdown_reason": shutdown_reason,
                    },
                )
                if not self._shutdown_notified and not self.is_closed() and (await self._run_db(self.get_system_notify_config)):
                    self._shutdown_notified = True
                    embed = discord.Embed(
                        title="🛑 [系統通知] Bot 正在關閉／重啟",
                        color=discord.Color.red(),
                        description="服務收到停止或重啟訊號，恢復上線後將自動通知並補回期間遺漏訊息。",
                    )
                    embed.add_field(name="觸發原因", value=shutdown_reason, inline=False)
                    _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
                    await self._send_system_status_notice(embed, timeout=3.0)
            except Exception as exc:
                log.warning("優雅關機前置通知或狀態記錄失敗: %s", exc)
            try:
                await self.realtime.stop()
            except Exception as exc:
                cleanup_ok = False
                log.warning("優雅關機停止即時監聽失敗: %s", exc)
            for loop_name, loop_obj in (
                ("refresh_company_catalog_loop", self.refresh_company_catalog_loop),
                ("refresh_rank_users_loop", self.refresh_rank_users_loop),
                ("scheduled_push_loop", self.scheduled_push_loop),
                ("ddp_sync_watchdog_loop", self.ddp_sync_watchdog_loop),
                ("vip_watch_loop", self.vip_watch_loop),
                ("daily_db_backup_loop", self.daily_db_backup_loop),
            ):
                try:
                    loop_obj.cancel()
                except Exception as exc:
                    cleanup_ok = False
                    log.warning("優雅關機停止排程迴圈失敗 (%s): %s", loop_name, exc)
            for task_name, task_obj in (
                ("round_scheduler_task", self._round_scheduler_task),
                ("museum_prefetch_task", self._museum_prefetch_task),
            ):
                try:
                    if task_obj and not task_obj.done():
                        task_obj.cancel()
                except Exception as exc:
                    cleanup_ok = False
                    log.warning("優雅關機取消背景任務失敗 (%s): %s", task_name, exc)
            try:
                self._cancel_ddp_disconnect_grace_task()
            except Exception as exc:
                cleanup_ok = False
                log.warning("優雅關機取消斷線寬限計時器失敗: %s", exc)
            for col_name, col_obj in (
                ("ddp_recovery_tasks", self._ddp_recovery_tasks),
                ("foundation_end_tasks", self._foundation_end_tasks),
                ("market_window_tasks", self._market_window_tasks),
            ):
                try:
                    col_items = list(col_obj.values()) if isinstance(col_obj, dict) else list(col_obj)
                except Exception as exc:
                    cleanup_ok = False
                    log.warning("優雅關機列舉任務集合失敗 (%s): %s", col_name, exc)
                    col_items = []
                for task_item in col_items:
                    try:
                        if task_item and not task_item.done():
                            task_item.cancel()
                    except Exception as exc:
                        cleanup_ok = False
                        log.warning("優雅關機取消任務項目失敗 (%s): %s", col_name, exc)
                try:
                    col_obj.clear()
                except Exception as exc:
                    cleanup_ok = False
                    log.warning("優雅關機清空任務集合失敗 (%s): %s", col_name, exc)
            try:
                pending_bg = [t for t in list(getattr(self, "_bg_tasks", set())) if not t.done()]
                if pending_bg:
                    try:
                        await asyncio.wait_for(
                            asyncio.gather(*pending_bg, return_exceptions=True),
                            timeout=5.0,
                        )
                    except asyncio.TimeoutError:
                        log.warning("等待 %d 個背景任務完成超時 (5s)，將取消剩餘任務", len(pending_bg))
                        for t in pending_bg:
                            try:
                                if not t.done():
                                    t.cancel()
                            except Exception as exc:
                                cleanup_ok = False
                                log.warning("優雅關機取消逾時背景任務失敗: %s", exc)
            except Exception as exc:
                cleanup_ok = False
                log.warning("優雅關機等待或清理背景任務失敗: %s", exc)
            try:
                await self.storyteller.close()
            except Exception as exc:
                cleanup_ok = False
                log.warning("優雅關機關閉 AI 說書人連線失敗: %s", exc)
            try:
                await self.api.close()
            except Exception as exc:
                cleanup_ok = False
                log.warning("優雅關機關閉 API 連線失敗: %s", exc)
        finally:
            try:
                await super().close()
            except Exception as exc:
                cleanup_ok = False
                log.warning("優雅關機關閉 Discord Client 失敗: %s", exc)
        if cleanup_ok:
            try:
                await self._run_db(
                    self.store.set_meta_many,
                    {
                        "last_alive_ts": str(int(time.time())),
                        "last_shutdown_clean": "1",
                        "last_shutdown_reason": shutdown_reason,
                    },
                )
                self._close_completed = True
            except Exception as exc:
                log.warning("寫入優雅關機完成標記失敗: %s", exc)

    # ---------- 背景任務 0A：定期更新公司選單快取（提前結束分頁＋寫入 SQLite 秒開） ----------
    async def _refresh_company_catalog_once(self) -> int:
        """重新抓取上市公司清單並更新記憶體與 SQLite 選單快取。"""
        merged: dict[str, dict] = {}
        raw_by_cid: dict[str, dict] = {}
        offset = 0
        while True:
            batch = await self.api.search_companies(
                keyword="",
                match_type="fuzzy",
                sort_by="totalValue",
                offset=offset,
                use_cache=False,
            )
            added_in_page = 0
            for c in batch:
                cid = c.get("_id")
                if cid:
                    if cid not in merged:
                        added_in_page += 1
                    raw_by_cid[cid] = c
                    merged[cid] = {
                        "_id": cid,
                        "companyName": c.get("companyName") or cid,
                        "lastPrice": c.get("lastPrice"),
                        "listPrice": c.get("listPrice"),
                        "totalValue": c.get("totalValue") or 0,
                        "tags": (c.get("tags") or [])[:10],
                        "pictureSmall": c.get("pictureSmall") or "",
                    }
            # 不足一頁（12 家）或本頁無新增公司表示已抓完所有上市公司，直接結束省去多餘 DDP 呼叫
            if len(batch) < 12 or added_in_page == 0:
                break
            offset += 12
            await asyncio.sleep(1.5)

        if merged:
            from acgnbot.charts import should_record_company_price_snapshot

            now_ms = int(time.time() * 1000)
            prev_price_by_cid: dict[str, float] = {}
            for prev in self.company_catalog or []:
                prev_cid = str(prev.get("_id") or "").strip()
                prev_raw = prev.get("lastPrice")
                if prev_cid and prev_raw is not None:
                    try:
                        prev_val = float(prev_raw)
                        if prev_val > 0:
                            prev_price_by_cid[prev_cid] = prev_val
                    except (TypeError, ValueError):
                        pass

            price_batch: list[tuple[str, float]] = []
            for cid, item in merged.items():
                raw_comp = raw_by_cid.get(cid, item)
                if not should_record_company_price_snapshot(
                    raw_comp,
                    prev_last_price=prev_price_by_cid.get(cid),
                    now_ms=now_ms,
                ):
                    continue
                p_raw = item.get("lastPrice")
                if p_raw is not None:
                    try:
                        p_val = float(p_raw)
                        if p_val > 0:
                            price_batch.append((cid, p_val))
                    except (TypeError, ValueError):
                        pass
            if price_batch:
                try:
                    await self._run_db(self.store.record_company_prices_batch, price_batch)
                except Exception as exc:
                    log.debug("寫入本機每日股價快照失敗: %s", exc)

            new_catalog = sorted(
                merged.values(),
                key=lambda c: c.get("totalValue") or 0,
                reverse=True,
            )
            persisted = getattr(self, "_persisted_company_catalog", None)
            if new_catalog != self.company_catalog or new_catalog != persisted:
                self.company_catalog = new_catalog
                saved_ok = await self._run_db(self._save_json_meta, "cache_company_catalog", self.company_catalog)
                if saved_ok:
                    self._persisted_company_catalog = [dict(c) for c in new_catalog]
                    log.info("公司選單快取已更新並持久化，共 %d 家公司。", len(self.company_catalog))
                else:
                    log.warning("公司選單快取已更新記憶體（共 %d 家），但持久化寫入失敗，將於下輪重試。", len(self.company_catalog))
            else:
                log.debug("公司選單快取無變動（維持 %d 家公司），略過重複寫入。", len(self.company_catalog))
        return len(self.company_catalog)

    def _upsert_company_in_catalog(self, company: dict) -> None:
        """同步方法（須經 ``await self._run_db(...)`` 執行）：將單一新上市公司寫入記憶體與 SQLite 選單快取，讓 /stock 下拉選單秒現。"""
        cid = str(company.get("_id") or "").strip()
        if not cid:
            return
        entry = {
            "_id": cid,
            "companyName": company.get("companyName") or cid,
            "lastPrice": company.get("lastPrice"),
            "listPrice": company.get("listPrice"),
            "totalValue": company.get("totalValue") or 0,
            "tags": (company.get("tags") or [])[:10],
            "pictureSmall": company.get("pictureSmall"),
        }
        updated = [c for c in self.company_catalog if str(c.get("_id") or "") != cid]
        updated.append(entry)
        self.company_catalog = sorted(
            updated,
            key=lambda c: c.get("totalValue") or 0,
            reverse=True,
        )
        if self._save_json_meta("cache_company_catalog", self.company_catalog):
            self._persisted_company_catalog = [dict(c) for c in self.company_catalog]

    @tasks.loop(minutes=15)
    async def refresh_company_catalog_loop(self) -> None:
        self.prune_bind_state_generations()
        try:
            await self._refresh_company_catalog_once()
        except Exception as exc:
            log.warning("更新公司選單快取失敗: %s", exc)

    @refresh_company_catalog_loop.before_loop
    async def before_refresh_catalog(self) -> None:
        await self.wait_until_ready()

    async def _sync_roles_for_users(self, users: list[dict], max_count: int = 30) -> None:
        """背景限速同步排行榜前段玩家的 profile.roles（企劃部、工程部、管理員、金管會等徽章）。"""
        updated = 0
        for u in users[:max_count]:
            uid = str(u.get("userId") or "").strip()
            name = str(u.get("name") or "").strip()
            if not uid or is_special_account_id(uid):
                continue
            try:
                acc = await self.api.get_account_info(uid, use_cache=True)
                profile = (acc or {}).get("profile") or {}
                roles = [str(r) for r in (profile.get("roles") or []) if r]
                real_name = profile.get("name") or name or uid[:8]
                await self._run_db(self.store.upsert_user, user_id=uid, name=real_name, roles=roles)
                if roles:
                    self.user_roles_map[uid] = roles
                    updated += 1
                else:
                    self.user_roles_map.pop(uid, None)
            except Exception as exc:
                log.debug("背景同步玩家職位失敗 (%s): %s", uid, exc)
            # 嚴格控管在每分鐘 <= 18 次，避免觸發 accountInfo 每分鐘 20 次上限
            await asyncio.sleep(3.3)
        log.info("背景職位徽章同步完成：共掃描 %d 位，發現 %d 位具特殊職位。", min(len(users), max_count), updated)

    # ---------- 背景任務 0B：啟動與定期從財富排行榜匯入玩家至選單並自動載入職位徽章 ----------
    @tasks.loop(hours=6)
    async def refresh_rank_users_loop(self) -> None:
        try:
            season_id, rank_users = await self.api.get_latest_wealth_rank_users(
                limit=100,
                use_cache=False,
            )
            if rank_users:
                count = await self._run_db(self.store.bulk_upsert_rank_users, rank_users)
                log.info("已從財富排行榜（季度 %s）匯入 %d 位玩家至選單名冊。", season_id, count)
                synced_users = rank_users
            else:
                fallback_users = await self.api.get_early_season_fallback_users(
                    limit=100,
                    use_cache=False,
                )
                count = await self._run_db(self.store.bulk_upsert_discovered_users, fallback_users)
                log.info(
                    "本輪尚無財富排行榜，已自動改從新創／公司／金管會匯入 %d 位活躍玩家至選單名冊。",
                    count,
                )
                synced_users = fallback_users
            await self._preload_fsc_members(force=True)
            if synced_users:
                await self._sync_roles_for_users(synced_users, max_count=30)
        except Exception as exc:
            log.warning("從排行榜匯入玩家失敗: %s", exc)

    @refresh_rank_users_loop.before_loop
    async def before_refresh_rank_users(self) -> None:
        await self.wait_until_ready()
        # 啟動後稍候 20 秒再開始排行榜與職位徽章批次掃描，優先讓常駐 DDP 訂閱完成就緒
        await asyncio.sleep(20.0)

    # ---------- 背景任務 1：定時推播（同頻道合併卡片並 @所有到期訂閱者） ----------
    def _get_meta_json_lock(self) -> threading.Lock:
        lock = getattr(self, "_meta_json_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._meta_json_lock = lock
        return lock

    BIND_GENERATION_MAX_ENTRIES: int = 1000
    BIND_GENERATION_TTL_SEC: float = 900.0  # 高於 BIND_VERIFY_TTL_SEC (600s) + 300s 安全緩衝

    def acquire_bind_inflight_ref(
        self,
        *,
        discord_user_id: int | None = None,
        acgn_user_id: str | None = None,
    ) -> None:
        """登記進行中的綁定／驗證請求引用計數，防止跨外部 API 等待期間代次鍵被提前回收。"""
        if discord_user_id is not None:
            uid = int(discord_user_id)
            self._active_bind_discord_refs[uid] = self._active_bind_discord_refs.get(uid, 0) + 1
        if acgn_user_id is not None:
            aid = acgn_user_id.strip()
            if aid:
                self._active_bind_acgn_refs[aid] = self._active_bind_acgn_refs.get(aid, 0) + 1

    def release_bind_inflight_ref(
        self,
        *,
        discord_user_id: int | None = None,
        acgn_user_ids: tuple[str, ...] | list[str] = (),
    ) -> None:
        """釋放已結束的綁定／驗證請求引用計數（歸零即刪除計數鍵），並回收閒置過期代次。"""
        if discord_user_id is not None:
            uid = int(discord_user_id)
            rem = self._active_bind_discord_refs.get(uid, 0) - 1
            if rem > 0:
                self._active_bind_discord_refs[uid] = rem
            else:
                self._active_bind_discord_refs.pop(uid, None)
        for raw_aid in acgn_user_ids:
            aid = (raw_aid or "").strip()
            if not aid:
                continue
            rem_a = self._active_bind_acgn_refs.get(aid, 0) - 1
            if rem_a > 0:
                self._active_bind_acgn_refs[aid] = rem_a
            else:
                self._active_bind_acgn_refs.pop(aid, None)
        self.prune_bind_state_generations()

    def prune_bind_state_generations(
        self,
        *,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> tuple[int, int]:
        """安全回收已無在途請求、無待驗證碼且超過保留期的綁定世代紀錄（防 ABA 代次碰撞）。"""
        mono = time.monotonic() if now_mono is None else float(now_mono)
        wall = time.time() if now_wall is None else float(now_wall)
        ttl = max(60.0, float(self.BIND_GENERATION_TTL_SEC))
        max_entries = max(16, int(self.BIND_GENERATION_MAX_ENTRIES))

        # 順帶清理已過期超過保留期且無持有者／等待者的 _pending_binds，避免陳舊項目長期阻礙世代與鎖回收
        for p_uid, p_info in list(self._pending_binds.items()):
            if isinstance(p_info, dict) and "expires_at" in p_info:
                exp_ts = float(p_info.get("expires_at") or 0.0)
                lk = self._bind_user_locks.get(p_uid)
                if (wall - exp_ts) >= ttl and (lk is None or not self._bind_lock_in_use(p_uid, lk)):
                    self._pending_binds.pop(p_uid, None)

        protected_discord: set[int] = {
            uid for uid, cnt in self._active_bind_discord_refs.items() if cnt > 0
        }
        protected_acgn: set[str] = {
            aid for aid, cnt in self._active_bind_acgn_refs.items() if cnt > 0
        }
        for p_uid, p_info in self._pending_binds.items():
            protected_discord.add(int(p_uid))
            if isinstance(p_info, dict):
                p_aid = str(p_info.get("acgn_user_id") or "").strip()
                if p_aid:
                    protected_acgn.add(p_aid)
        for l_uid, lk in self._bind_user_locks.items():
            if self._bind_lock_in_use(l_uid, lk):
                protected_discord.add(int(l_uid))

        pruned_discord = 0
        unprotected_discord: list[tuple[float, int]] = []
        for uid in list(self._bind_state_generations.keys()):
            ts = self._bind_state_gen_ts.setdefault(uid, mono)
            if uid in protected_discord:
                continue
            if (mono - ts) >= ttl:
                self._bind_state_generations.pop(uid, None)
                self._bind_state_gen_ts.pop(uid, None)
                pruned_discord += 1
            else:
                unprotected_discord.append((ts, uid))
        if len(self._bind_state_generations) > max_entries and unprotected_discord:
            unprotected_discord.sort(key=lambda item: item[0])
            excess = len(self._bind_state_generations) - max_entries
            for _, uid in unprotected_discord[:excess]:
                self._bind_state_generations.pop(uid, None)
                self._bind_state_gen_ts.pop(uid, None)
                pruned_discord += 1
        for orphan_uid in list(self._bind_state_gen_ts.keys()):
            if orphan_uid not in self._bind_state_generations:
                self._bind_state_gen_ts.pop(orphan_uid, None)

        pruned_acgn = 0
        unprotected_acgn: list[tuple[float, str]] = []
        for aid in list(self._acgn_bind_state_generations.keys()):
            ts = self._acgn_bind_state_gen_ts.setdefault(aid, mono)
            if aid in protected_acgn:
                continue
            if (mono - ts) >= ttl:
                self._acgn_bind_state_generations.pop(aid, None)
                self._acgn_bind_state_gen_ts.pop(aid, None)
                pruned_acgn += 1
            else:
                unprotected_acgn.append((ts, aid))
        if len(self._acgn_bind_state_generations) > max_entries and unprotected_acgn:
            unprotected_acgn.sort(key=lambda item: item[0])
            excess_a = len(self._acgn_bind_state_generations) - max_entries
            for _, aid in unprotected_acgn[:excess_a]:
                self._acgn_bind_state_generations.pop(aid, None)
                self._acgn_bind_state_gen_ts.pop(aid, None)
                pruned_acgn += 1
        for orphan_aid in list(self._acgn_bind_state_gen_ts.keys()):
            if orphan_aid not in self._acgn_bind_state_generations:
                self._acgn_bind_state_gen_ts.pop(orphan_aid, None)

        return (pruned_discord, pruned_acgn)

    def _bind_lock_in_use(self, discord_user_id: int, lock: _ManagedBindUserLock | asyncio.Lock) -> bool:
        """以顯式引用計數判斷綁定鎖是否仍被持有或仍有協程在佇列中等待。"""
        uid = int(discord_user_id)
        return bool(lock.locked() or self._bind_user_lock_refs.get(uid, 0) > 0)

    def get_bind_user_lock(self, discord_user_id: int) -> _ManagedBindUserLock:
        """取得指定 Discord 使用者專屬的綁定流程鎖，協調新 /bind 建立與舊驗證提交。"""
        uid = int(discord_user_id)
        lock = self._bind_user_locks.get(uid)
        if lock is None:
            if len(self._bind_user_locks) > 1000:
                self.prune_bind_state_generations()
                for k, lk in list(self._bind_user_locks.items()):
                    if (
                        not self._bind_lock_in_use(k, lk)
                        and k not in self._pending_binds
                        and self._active_bind_discord_refs.get(k, 0) <= 0
                    ):
                        self._bind_user_locks.pop(k, None)
            lock = _ManagedBindUserLock(uid, self._bind_user_lock_refs)
            self._bind_user_locks[uid] = lock
        return lock

    def get_bind_state_generation(self, discord_user_id: int) -> int:
        """取得指定 Discord 使用者目前的綁定狀態代次（供 /bind 跨 API 等待後偵測並行變更）。"""
        uid = int(discord_user_id)
        if uid in self._bind_state_generations:
            self._bind_state_gen_ts[uid] = time.monotonic()
            return int(self._bind_state_generations[uid])
        return 0

    def invalidate_pending_bind(self, discord_user_id: int) -> int:
        """清除指定使用者的待驗證綁定並推進狀態代次（須於 get_bind_user_lock 內呼叫）。"""
        uid = int(discord_user_id)
        self._pending_binds.pop(uid, None)
        new_gen = int(self._bind_state_generations.get(uid, 0)) + 1
        self._bind_state_generations[uid] = new_gen
        self._bind_state_gen_ts[uid] = time.monotonic()
        if len(self._bind_state_generations) > self.BIND_GENERATION_MAX_ENTRIES:
            self.prune_bind_state_generations()
        return new_gen

    def get_acgn_bind_state_generation(self, acgn_user_id: str) -> int:
        """取得指定 ACGN 帳號目前的綁定狀態代次（供 /bind 跨 API 等待後偵測目標帳號並行變更）。"""
        aid = (acgn_user_id or "").strip()
        if not aid:
            return 0
        if aid in self._acgn_bind_state_generations:
            self._acgn_bind_state_gen_ts[aid] = time.monotonic()
            return int(self._acgn_bind_state_generations[aid])
        return 0

    def bump_acgn_bind_state_generation(self, acgn_user_id: str) -> int:
        """推進指定 ACGN 帳號的綁定狀態代次，使查詢等待中的舊 /bind 請求失效。"""
        aid = (acgn_user_id or "").strip()
        if not aid:
            return 0
        new_gen = int(self._acgn_bind_state_generations.get(aid, 0)) + 1
        self._acgn_bind_state_generations[aid] = new_gen
        self._acgn_bind_state_gen_ts[aid] = time.monotonic()
        if len(self._acgn_bind_state_generations) > self.BIND_GENERATION_MAX_ENTRIES:
            self.prune_bind_state_generations()
        return new_gen

    async def _run_db(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """將同步 SQLite 操作移至背景執行緒執行，避免資料庫鎖等待阻塞 asyncio 事件迴圈。"""
        return await asyncio.to_thread(fn, *args, **kwargs)


bot = ACGNStockBot()

# ── 子模組執行期相依注入（必須在任何互動發生前完成；子模組禁止 import bot）──
_museum_mod.install(
    bot=bot,
    HoldingsActionView=HoldingsActionView,
    build_holdings_embed=build_holdings_embed,
)
_foundations_mod.install(bot=bot)
_season_mod.install(bot=bot)
_status_mod.install(bot=bot)
_company_views_mod.install(bot=bot)
_subscriptions_view_mod.install(bot=bot)
_link_preview_mod.install(bot=bot)
_bind_view_mod.install(bot=bot)
_vip_alerts_mod.install(bot=bot)
_museum_fun_mod.install(bot=bot)
_operational_lifecycle_mod.install(
    get_gcs_backup_bucket=lambda: GCS_BACKUP_BUCKET,
    get_gcs_backup_prune_enabled=lambda: GCS_BACKUP_PRUNE_ENABLED,
    get_db_backup_retention_days=lambda: DB_BACKUP_RETENTION_DAYS,
    get_db_backup_interval_hours=lambda: DB_BACKUP_INTERVAL_HOURS,
)
_admin_commands_mod.install(
    get_bot=lambda: bot,
    get_sync_rank_global_cooldown_sec=lambda: SYNC_RANK_GLOBAL_COOLDOWN_SEC,
)
async def _dispatch_resolve_foundation_user_names(uids: set[str]) -> dict[str, str]:
    return await _resolve_foundation_user_names(uids)


_foundation_runtime_mod.install(
    resolve_foundation_user_names=_dispatch_resolve_foundation_user_names,
)


def _dispatch_build_museum_top3_embeds(*args: Any, **kwargs: Any) -> Any:
    return build_museum_top3_embeds(*args, **kwargs)


def _dispatch_museum_top3_view(*args: Any, **kwargs: Any) -> Any:
    return MuseumTop3View(*args, **kwargs)


_museum_sync_mod.install(
    build_museum_top3_embeds=_dispatch_build_museum_top3_embeds,
    museum_top3_view_cls=_dispatch_museum_top3_view,
    get_museum_prefetch_enabled=lambda: MUSEUM_PREFETCH_ENABLED,
    get_museum_prefetch_delay_sec=lambda: MUSEUM_PREFETCH_DELAY_SEC,
    get_museum_sites_check_hours=lambda: MUSEUM_SITES_CHECK_HOURS,
)
_museum_commands_mod.install(
    get_bot=lambda: bot,
    build_museum_top3_embeds=_dispatch_build_museum_top3_embeds,
    museum_top3_view_cls=_dispatch_museum_top3_view,
)
_round_scheduler_mod.install(
    get_museum_sites_check_hours=lambda: MUSEUM_SITES_CHECK_HOURS,
)
_user_commands_mod.install(
    get_bot=lambda: bot,
    resolve_foundation_user_names=_dispatch_resolve_foundation_user_names,
)

# 全域攔截所有互動元件（按鈕、下拉選單）：黑名單成員即使點擊他人觸發的訊息亦完全無法互動
_ORIG_VIEW_INTERACTION_CHECK = discord.ui.View.interaction_check


async def _global_view_interaction_check(
    self: discord.ui.View,
    interaction: discord.Interaction,
) -> bool:
    if interaction.user is not None and bot.is_blacklisted(interaction.user.id):
        if not await bot.is_bot_owner(interaction.user.id):
            if not interaction.response.is_done():
                try:
                    await interaction.response.send_message(
                        BLACKLIST_DENY_MESSAGE,
                        ephemeral=True,
                    )
                except discord.HTTPException:
                    pass
            return False
    return await _ORIG_VIEW_INTERACTION_CHECK(self, interaction)


discord.ui.View.interaction_check = _global_view_interaction_check  # type: ignore[method-assign]


# ==================== Autocomplete 下拉選單 ====================

async def company_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """
    公司下拉選單（零等待記憶體模糊搜尋版）：
    - 直接從已持久化載入的記憶體快取即時模糊比對（支援公司名稱、標籤 Tags、多詞、跳字與錯字容錯），回應時間 < 5ms
    - 僅當快取已滿 60 家且本地完全無符合結果時，才以 1.2 秒超時向遠端補查，徹底消除手機端轉圈與載入失敗
    """
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        q = current.strip()
        catalog = bot.company_catalog
        candidates: list[dict] = []

        if q:
            candidates = search_museum_companies_fuzzy(catalog, q, limit=25)
            # 只有當市場公司數 >= 60（快取未涵蓋全市場）且本地查無結果時才發遠端搜尋
            if not candidates and len(catalog) >= 60:
                try:
                    candidates = await asyncio.wait_for(
                        bot.api.search_companies(q, match_type="fuzzy", use_cache=True),
                        timeout=1.2,
                    )
                except Exception as exc:
                    log.debug("company_autocomplete 遠端補查略過 (%s): %s", q, exc)
        else:
            candidates = catalog[:25]

        choices: list[app_commands.Choice[str]] = []
        for c in candidates[:25]:
            cid = str(c.get("_id") or "").strip()
            if not cid:
                continue
            name = str(c.get("companyName") or cid).strip() or cid
            price = c.get("lastPrice")
            label = truncate_label(f"{name}（最後價 ${fmt_num(price)}）")
            choices.append(app_commands.Choice(name=label, value=cid[:100]))
        return choices
    except Exception as exc:
        log.warning("company_autocomplete 發生例外: %s", exc)
        return []


async def user_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    if bot.is_blacklisted(interaction.user.id):
        return []
    try:
        q = current.strip()
        if not q:
            users = await bot._run_db(bot.store.search_users, "", limit=25, discord_user_id=interaction.user.id)
        else:
            all_users = await bot._run_db(bot.store.search_users, "", limit=5000, discord_user_id=interaction.user.id)
            users = search_saved_users_fuzzy(
                all_users, q, limit=25, allow_fuzzy=(len(all_users) <= 3000)
            )
        choices: list[app_commands.Choice[str]] = []
        for u in users:
            uid = (u.user_id or "").strip()
            if not uid:
                continue
            pin = "★ " if u.pinned else ""
            rank_part = f"#{u.rank_pos} " if u.rank_pos is not None else ""
            alias_part = f" [{u.alias}]" if u.alias else ""
            disp_name = format_user_display(
                uid,
                u.name,
                roles=u.roles,
                fsc_member_ids=bot.fsc_member_ids,
                user_roles_map=bot.user_roles_map,
                custom_display_names=getattr(bot, "bound_display_names", None),
            )
            label = truncate_label(f"{pin}{rank_part}{disp_name}{alias_part} ({uid[:6]})")
            choices.append(app_commands.Choice(name=label, value=uid[:100]))

        # 若使用者輸入原始 ACGN User ID 或個人頁網址且尚未出現在選單中，補上「直接使用 ID」選項（避免手機端顯示無選項）
        if q:
            norm_uid = _normalize_user_id_input(q)
            existing_vals = {c.value for c in choices}
            is_from_url = norm_uid != q
            looks_like_id = bool(re.fullmatch(r"[A-Za-z0-9_-]{8,32}", norm_uid))
            if norm_uid and norm_uid not in existing_vals and (is_from_url or looks_like_id):
                direct_choice = app_commands.Choice(
                    name=truncate_label(f"🆔 直接使用 ID：{norm_uid}"),
                    value=norm_uid[:100],
                )
                if not choices:
                    choices.append(direct_choice)
                elif len(choices) < 25:
                    choices.append(direct_choice)
                else:
                    choices[-1] = direct_choice
        return choices
    except Exception as exc:
        log.warning("user_autocomplete 發生例外: %s", exc)
        return []


# ==================== Slash Commands ====================

@bot.tree.command(
    name="chart",
    description="繪製公司股價走勢圖或 K 線圖（支援互動切換時間區間）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    company="從下拉選單選取公司（支援模糊搜尋、ID 或貼上網址）",
    chart_type="圖表類型（預設：股價走勢圖）",
    timeframe="時間區間（預設：24 小時）",
)
@app_commands.choices(
    chart_type=[
        app_commands.Choice(name="股價走勢圖 (Line)", value="line"),
        app_commands.Choice(name="K 線圖 (Candlestick)", value="candlestick"),
    ],
    timeframe=[
        app_commands.Choice(name="1 小時 (1分K)", value="1h"),
        app_commands.Choice(name="6 小時 (5分K)", value="6h"),
        app_commands.Choice(name="24 小時 (1小時K)", value="24h"),
        app_commands.Choice(name="7 天 (4小時K)", value="7d"),
        app_commands.Choice(name="30 天 (日K)", value="30d"),
        app_commands.Choice(name="全賽季 (日K)", value="season"),
    ],
)
@app_commands.autocomplete(company=company_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_chart(
    interaction: discord.Interaction,
    company: str,
    chart_type: app_commands.Choice[str] | None = None,
    timeframe: app_commands.Choice[str] | None = None,
) -> None:
    await _user_commands_mod.cmd_chart(interaction, company=company, chart_type=chart_type, timeframe=timeframe)


@bot.tree.command(
    name="stock",
    description="整合查詢公司股價、本益比、即時買賣單、股東排行、角色簡介與經理人競選",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    company="從下拉選單選取公司（支援模糊搜尋名稱／標籤／跳字／錯字容錯、ID 或貼上網址）",
    vip_level="選填：手動指定模擬 VIP 等級（0~5，預設 0）；個人持股請點卡片下方「🔒 我的持股」私密查看",
)
@app_commands.autocomplete(company=company_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_stock(
    interaction: discord.Interaction,
    company: str,
    vip_level: app_commands.Range[int, 0, 5] | None = None,
) -> None:
    await _user_commands_mod.cmd_stock(interaction, company=company, vip_level=vip_level)


@bot.tree.command(name="bind", description="透過個人簡介驗證碼綁定你的 ACGN 帳號（1 對 1 唯一綁定）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(user="輸入 ACGN User ID、貼上個人頁網址，或從下拉選單選取你的帳號")
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_bind(interaction: discord.Interaction, user: str) -> None:
    await _user_commands_mod.cmd_bind(interaction, user=user)


@bot.tree.command(name="unbind", description="解除目前 Discord 帳號與 ACGN 帳號的綁定")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_unbind(interaction: discord.Interaction) -> None:
    await _user_commands_mod.cmd_unbind(interaction)


@bot.tree.command(
    name="set_display_name",
    description="為已綁定的 ACGN 帳號設定公開顯示名稱（可一鍵套用 Discord 暱稱，取代雜湊信箱）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    name="選填：自訂公開顯示名稱（最多 40 字、不可含網址；留空且不勾選套用 Discord 暱稱則清除並恢復官方名稱）",
    use_discord_name="選填：若為 True 且未填 name，直接套用你目前的 Discord 顯示名稱",
)
async def cmd_set_display_name(
    interaction: discord.Interaction,
    name: str = "",
    use_discord_name: bool = False,
) -> None:
    await _user_commands_mod.cmd_set_display_name(interaction, name=name, use_discord_name=use_discord_name)


@bot.tree.command(name="me", description="快速查看自己已綁定 ACGN 帳號的財富、餘額、消費券與持股（預設僅自己可見）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    limit="持股顯示筆數（1~20，預設 10）",
    public="是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_me(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 1, 20] = 10,
    public: bool = False,
) -> None:
    await _user_commands_mod.cmd_me(interaction, limit=limit, public=public)


@bot.tree.command(
    name="dividends",
    description="一次統計所有持股公司的本季預估總分紅（含各公司個人 VIP 加權）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="選填：從下拉選單選取玩家、貼上玩家網址／User ID（留空則統計已綁定帳號，預設僅自己可見）",
    max_companies="最多統計前幾大持股公司（1~30，預設 15，避免觸發限速）",
    include_vip_dilution="是否一併估算各公司全體 VIP 稀釋股數（預設為是；關閉可加快速度）",
    public="查詢自己已綁定帳號時是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.autocomplete(user=user_autocomplete)
@app_commands.checks.cooldown(1, 15.0)
async def cmd_dividends(
    interaction: discord.Interaction,
    user: str | None = None,
    max_companies: app_commands.Range[int, 1, 30] = 15,
    include_vip_dilution: bool = True,
    public: bool = False,
) -> None:
    await _user_commands_mod.cmd_dividends(interaction, user=user, max_companies=max_companies, include_vip_dilution=include_vip_dilution, public=public)

@bot.tree.command(
    name="vip_plan",
    description="查看本季產品已購狀態、10% 剩餘額度、VIP 超額／缺額與下季消費預估",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="選填：選取玩家、貼上玩家網址／User ID（留空則試算已綁定帳號，預設僅自己可見）",
    company="選填：指定單一公司（關鍵字／ID／網址），直接試算該公司 Lv.1～5 完整門檻與超額／缺額",
    mode="試算目標模式：保級（預設）、升下一級或本季購買明細（未指定 company 時適用）",
    max_companies="最多統計前幾家 VIP／持股公司（1~30，預設 15，避免觸發限速）",
    public="查詢自己已綁定帳號時是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.choices(
    mode=[
        app_commands.Choice(name="🛡️ 保級模式（維持目前 VIP 等級）", value="maintain"),
        app_commands.Choice(name="⬆️ 升下一級模式（挑戰下一階 VIP）", value="upgrade"),
        app_commands.Choice(name="📈 逐階升級試算（Lv.1～Lv.5 每階需購額）", value="ladder"),
        app_commands.Choice(name="🧾 本季購買明細（已購清單＋券／現金分拆）", value="purchases"),
    ]
)
@app_commands.autocomplete(user=user_autocomplete, company=company_autocomplete)
@app_commands.checks.cooldown(1, 10.0)
async def cmd_vip_plan(
    interaction: discord.Interaction,
    user: str | None = None,
    company: str | None = None,
    mode: app_commands.Choice[str] | None = None,
    max_companies: app_commands.Range[int, 1, 30] = 15,
    public: bool = False,
) -> None:
    await _user_commands_mod.cmd_vip_plan(interaction, user=user, company=company, mode=mode, max_companies=max_companies, public=public)


@bot.tree.command(
    name="player",
    description="查詢玩家上季度財富、帳號餘額、剩餘消費券與持股清單（支援模糊搜尋）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="選填：從下拉選單選取玩家，或模糊搜尋名稱／別稱、貼上網址／User ID（留空查已綁定帳號，預設僅自己可見）",
    limit="持股顯示筆數（1~20，預設 10）",
    public="留空查詢自己已綁定帳號時是否公開顯示於頻道（預設為否，僅自己可見）",
)
@app_commands.autocomplete(user=user_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_player(
    interaction: discord.Interaction,
    user: str | None = None,
    limit: app_commands.Range[int, 1, 20] = 10,
    public: bool = False,
) -> None:
    await _user_commands_mod.cmd_player(interaction, user=user, limit=limit, public=public)


@bot.tree.command(name="user_add", description="為個人名冊獨立釘選玩家置頂並設定別稱（亦支援直接貼上 User ID）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    user="從排行榜／名冊下拉選單選取玩家（或直接貼上玩家網址／User ID）",
    alias="選填：僅對你本人可見的自訂備註或別稱（跨伺服器與私訊同步）",
)
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_user_add(
    interaction: discord.Interaction,
    user: str,
    alias: str = "",
) -> None:
    await _user_commands_mod.cmd_user_add(interaction, user=user, alias=alias)


@bot.tree.command(name="user_remove", description="取消個人名冊中的玩家釘選與自訂別稱（不影響其他使用者）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(user="從下拉選單選取要取消釘選／移除別稱的玩家")
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_user_remove(interaction: discord.Interaction, user: str) -> None:
    await _user_commands_mod.cmd_user_remove(interaction, user=user)


SYNC_RANK_GLOBAL_COOLDOWN_SEC = 600.0  # 全域 10 分鐘冷卻（防止多人連按觸發官方限流）


@bot.tree.command(name="sync_rank_users", description="從最新一季財富排行榜批次匯入玩家至下拉選單（全域 10 分鐘冷卻）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(limit="匯入前幾名玩家（10~100，預設 100）")
async def cmd_sync_rank_users(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 10, 100] = 100,
) -> None:
    await _admin_commands_mod.cmd_sync_rank_users(interaction, limit=limit)


@bot.tree.command(name="sub_schedule", description="從選單選取公司，訂閱此頻道的定時推播通知（會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    interval_minutes="推播間隔分鐘數（1~1440，預設 60 分鐘）",
)
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_schedule(
    interaction: discord.Interaction,
    company: str,
    interval_minutes: app_commands.Range[int, 1, 1440] = 60,
) -> None:
    await _user_commands_mod.cmd_sub_schedule(interaction, company=company, interval_minutes=interval_minutes)


@bot.tree.command(name="unsub_schedule", description="取消你的定時推播通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_schedule_autocomplete)
async def cmd_unsub_schedule(interaction: discord.Interaction, company: str | None = None) -> None:
    await _user_commands_mod.cmd_unsub_schedule(interaction, company=company)


@bot.tree.command(name="sub_price", description="從選單選取公司，訂閱股價更新通知（變動時會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="從下拉選單選取公司（可輸入關鍵字篩選）")
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_price(interaction: discord.Interaction, company: str) -> None:
    await _user_commands_mod.cmd_sub_price(interaction, company=company)


@bot.tree.command(name="unsub_price", description="取消你的股價更新通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_price_alert_autocomplete)
async def cmd_unsub_price(interaction: discord.Interaction, company: str | None = None) -> None:
    await _user_commands_mod.cmd_unsub_price(interaction, company=company)


@bot.tree.command(name="sub_target", description="從選單選取公司，訂閱指定價位通知（達標時會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    direction="觸發方向（高於等於 / 低於等於）",
    target_price="目標價格（正整數）",
    price_type="監控價格欄位（預設為最後價格）",
    one_shot="觸發一次後是否自動取消（預設為是）",
)
@app_commands.autocomplete(company=company_autocomplete)
@app_commands.choices(
    direction=[
        app_commands.Choice(name="高於等於 (≥)", value="above"),
        app_commands.Choice(name="低於等於 (≤)", value="below"),
    ],
    price_type=[
        app_commands.Choice(name="最後價格 (lastPrice)", value="lastPrice"),
        app_commands.Choice(name="參考價格 (listPrice)", value="listPrice"),
    ],
)
async def cmd_sub_target(
    interaction: discord.Interaction,
    company: str,
    direction: app_commands.Choice[str],
    target_price: app_commands.Range[int, 1, 100000000],
    price_type: app_commands.Choice[str] | None = None,
    one_shot: bool = True,
) -> None:
    await _user_commands_mod.cmd_sub_target(interaction, company=company, direction=direction, target_price=target_price, price_type=price_type, one_shot=one_shot)


@bot.tree.command(name="unsub_target", description="取消你的指定價位通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(alert_id="選填：從下拉選單選取通知；留空則彈出互動多選選單")
@app_commands.autocomplete(alert_id=channel_target_alert_autocomplete)
async def cmd_unsub_target(interaction: discord.Interaction, alert_id: int | None = None) -> None:
    await _user_commands_mod.cmd_unsub_target(interaction, alert_id=alert_id)


@bot.tree.command(name="sub_orders", description="從選單選取公司，追蹤新掛出的買單／賣單通知（會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    order_type="要追蹤的掛單類型（預設同時追蹤買單與賣單）",
    include_cancel="是否同時追蹤玩家主動撤單通知（預設為否）",
)
@app_commands.autocomplete(company=company_autocomplete)
@app_commands.choices(
    order_type=[
        app_commands.Choice(name="買單與賣單", value="both"),
        app_commands.Choice(name="僅買單", value="buy"),
        app_commands.Choice(name="僅賣單", value="sell"),
    ]
)
async def cmd_sub_orders(
    interaction: discord.Interaction,
    company: str,
    order_type: app_commands.Choice[str] | None = None,
    include_cancel: bool = False,
) -> None:
    await _user_commands_mod.cmd_sub_orders(
        interaction,
        company=company,
        order_type=order_type,
        include_cancel=include_cancel,
    )


@bot.tree.command(name="unsub_orders", description="取消你的新買賣單追蹤通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_order_alert_autocomplete)
async def cmd_unsub_orders(interaction: discord.Interaction, company: str | None = None) -> None:
    await _user_commands_mod.cmd_unsub_orders(interaction, company=company)


@bot.tree.command(
    name="foundations",
    description="查看進行中的新創計畫清單，或模糊搜尋特定新創查看完整簡介與投資人明細",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    foundation="選填：從下拉選單選取特定新創（支援模糊搜尋名稱／標籤／跳字／錯字容錯、ID 或網址）；留空顯示清單",
)
@app_commands.autocomplete(foundation=foundation_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_foundations(
    interaction: discord.Interaction,
    foundation: str | None = None,
) -> None:
    await _user_commands_mod.cmd_foundations(interaction, foundation=foundation)


@bot.tree.command(name="sub_foundation", description="訂閱本頻道的新創計畫通知（有新公司發起新創時自動 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def cmd_sub_foundation(interaction: discord.Interaction) -> None:
    await _user_commands_mod.cmd_sub_foundation(interaction)


@bot.tree.command(name="unsub_foundation", description="取消本頻道的新創計畫通知")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def cmd_unsub_foundation(interaction: discord.Interaction) -> None:
    await _user_commands_mod.cmd_unsub_foundation(interaction)


@bot.tree.command(
    name="sub_foundation_invest",
    description="追蹤特定新創計畫的即時投資異動，並可設定上市後自動轉追蹤（股價／買賣單／成交／VIP）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    foundation="從下拉選單選取進行中的新創計畫（支援模糊搜尋名稱／標籤、ID 或網址）",
)
@app_commands.autocomplete(foundation=foundation_autocomplete)
async def cmd_sub_foundation_invest(
    interaction: discord.Interaction,
    foundation: str,
) -> None:
    await _user_commands_mod.cmd_sub_foundation_invest(interaction, foundation=foundation)


@bot.tree.command(
    name="unsub_foundation_invest",
    description="取消本頻道的新創投資即時追蹤（可指定特定新創，或留空開啟多選取消選單）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    foundation="選填：指定要取消追蹤的新創；留空則開啟本頻道的多選取消選單",
)
@app_commands.autocomplete(foundation=channel_foundation_invest_autocomplete)
async def cmd_unsub_foundation_invest(
    interaction: discord.Interaction,
    foundation: str | None = None,
) -> None:
    await _user_commands_mod.cmd_unsub_foundation_invest(interaction, foundation=foundation)


@bot.tree.command(name="sub_trades", description="從選單選取公司，即時追蹤每一筆實際成交紀錄（會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    min_total="選填：最低成交總金額門檻（預設 0＝全部成交皆通知；可設例如 100000 只追大單）",
)
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_trades(
    interaction: discord.Interaction,
    company: str,
    min_total: app_commands.Range[int, 0, 1000000000] = 0,
) -> None:
    await _user_commands_mod.cmd_sub_trades(interaction, company=company, min_total=min_total)


@bot.tree.command(name="unsub_trades", description="取消你的即時成交追蹤通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_trade_alert_autocomplete)
async def cmd_unsub_trades(interaction: discord.Interaction, company: str | None = None) -> None:
    await _user_commands_mod.cmd_unsub_trades(interaction, company=company)


@bot.tree.command(
    name="market_events",
    description="查看目前股價更新、高價釋股與低量釋股區間倒數及高低價門檻",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_market_events(interaction: discord.Interaction) -> None:
    await _user_commands_mod.cmd_market_events(interaction)


@bot.tree.command(
    name="sub_market_events",
    description="訂閱股價更新、高價釋股或低量釋股通知（支援剛觸發通知與進入區間提醒）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    event="選擇要訂閱的系統市場事件",
    notify_mode="選擇通知時機（預設：剛觸發＋進入區間皆通知）",
    lead_minutes="選填：進入區間前提前幾分鐘預警（0～60，預設 0＝準時進入區間時提醒）",
)
@app_commands.choices(
    event=[
        app_commands.Choice(name="全部（股價更新＋高價釋股＋低量釋股）", value="all"),
        app_commands.Choice(name="📈 股價更新（參考價結算）", value="price_update"),
        app_commands.Choice(name="⬆️ 高價釋股", value="high_release"),
        app_commands.Choice(name="⬇️ 低量釋股", value="low_release"),
    ],
    notify_mode=[
        app_commands.Choice(name="觸發＋進區間（兩者皆通知）", value="both"),
        app_commands.Choice(name="僅剛觸發（完成結算／釋股並回報下次區間）", value="triggered"),
        app_commands.Choice(name="僅進區間提醒（進入區間前／開始時提醒）", value="window_start"),
    ],
)
async def cmd_sub_market_events(
    interaction: discord.Interaction,
    event: app_commands.Choice[str],
    notify_mode: app_commands.Choice[str] | None = None,
    lead_minutes: app_commands.Range[int, 0, 60] = 0,
) -> None:
    await _user_commands_mod.cmd_sub_market_events(interaction, event=event, notify_mode=notify_mode, lead_minutes=lead_minutes)


@bot.tree.command(
    name="unsub_market_events",
    description="取消你的系統市場事件通知（留空將彈出互動多選選單）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(event="選填：指定要取消的事件（留空開啟互動選單）")
@app_commands.choices(
    event=[
        app_commands.Choice(name="全部系統市場事件", value="all"),
        app_commands.Choice(name="📈 股價更新", value="price_update"),
        app_commands.Choice(name="⬆️ 高價釋股", value="high_release"),
        app_commands.Choice(name="⬇️ 低量釋股", value="low_release"),
    ],
)
async def cmd_unsub_market_events(
    interaction: discord.Interaction,
    event: app_commands.Choice[str] | None = None,
) -> None:
    await _user_commands_mod.cmd_unsub_market_events(interaction, event=event)


@bot.tree.command(
    name="sub_vip",
    description="訂閱 VIP 升級／Lv.5 降級通知、公司 Lv.5 名單異動與第 7 名專屬全數 Lv.4 威脅提醒",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    scope="選擇監察範圍：全部 VIP 公司（需先 /bind）、全部持股公司（需先 /bind）或指定單一公司",
    company="當 scope 為「指定單一公司」時必填：從下拉選單選取公司（支援關鍵字模糊搜尋）",
)
@app_commands.choices(
    scope=[
        app_commands.Choice(name="全部 VIP 公司（需先 /bind，動態追蹤）", value="all_vip"),
        app_commands.Choice(name="全部持股公司（需先 /bind，動態追蹤）", value="all_holdings"),
        app_commands.Choice(name="指定單一公司（未 /bind 僅監察 Lv.5 名單）", value="company"),
    ]
)
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_vip(
    interaction: discord.Interaction,
    scope: app_commands.Choice[str],
    company: str | None = None,
) -> None:
    await _user_commands_mod.cmd_sub_vip(interaction, scope=scope, company=company)


@bot.tree.command(
    name="unsub_vip",
    description="取消你的 VIP 監察通知（留空將彈出互動多選選單）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(target="選填：從下拉選單選取要取消的 VIP 訂閱；留空則彈出互動多選選單")
@app_commands.autocomplete(target=channel_vip_alert_autocomplete)
async def cmd_unsub_vip(interaction: discord.Interaction, target: str | None = None) -> None:
    await _user_commands_mod.cmd_unsub_vip(interaction, target=target)


@bot.tree.command(name="unsubscribe", description="開啟私密多選選單取消本頻道訂閱（管理人員可管理非管理成員的訂閱）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    member="選填（限管理人員）：指定要取消訂閱的非管理成員，留空則開啟個人（及管理人員私密）選單",
)
async def cmd_unsubscribe(
    interaction: discord.Interaction,
    member: discord.Member | None = None,
) -> None:
    await _user_commands_mod.cmd_unsubscribe(interaction, member=member)


@bot.tree.command(
    name="help",
    description="開啟互動式指令指南與功能分類導覽（私密顯示）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    topic="直接跳至指定功能分類（預設顯示總覽與快速上手）",
)
@app_commands.choices(
    topic=[
        app_commands.Choice(name="🧭 總覽與快速上手", value="overview"),
        app_commands.Choice(name="📈 行情查詢與圖表", value="market"),
        app_commands.Choice(name="👤 帳號綁定、持股與 VIP", value="account"),
        app_commands.Choice(name="🔔 即時警報與訂閱管理", value="alerts"),
        app_commands.Choice(name="🏛️ 賽季報表與歷史博物館", value="museum"),
        app_commands.Choice(name="🖱️ 右鍵選單與進階技巧", value="menus"),
    ]
)
async def cmd_help(
    interaction: discord.Interaction,
    topic: app_commands.Choice[str] | None = None,
) -> None:
    await _user_commands_mod.cmd_help(interaction, topic=topic)


@bot.tree.command(
    name="subscriptions",
    description="列出本頻道訂閱，或以私密面板查看並管理自己的跨頻道全部訂閱",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    scope="查看範圍：channel=本頻道所有訂閱（預設）；mine=我的全部跨頻道訂閱（僅自己可見）",
)
@app_commands.choices(
    scope=[
        app_commands.Choice(name="本頻道所有訂閱（公開）", value="channel"),
        app_commands.Choice(name="我的全部跨頻道訂閱（私密）", value="mine"),
    ]
)
async def cmd_subscriptions(
    interaction: discord.Interaction,
    scope: app_commands.Choice[str] | None = None,
) -> None:
    await _user_commands_mod.cmd_subscriptions(interaction, scope=scope)


@bot.tree.command(
    name="set_intervals",
    description="查看或即時調整定時背景排程週期（限 Bot 擁有者）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    schedule_check_sec="定時推播檢查間隔（秒，15~300，預設 30）",
    catalog_refresh_min="公司下拉選單快取更新間隔（分鐘，5~120，預設 15）",
    rank_sync_hours="財富排行榜玩家名冊同步間隔（小時，1~48，預設 6）",
    vip_watch_min="VIP 升級與 Lv.5／第 7 名威脅輪詢間隔（分鐘，3~180，預設 15）",
    ddp_disconnect_grace_sec="DDP 斷線通知寬限期（秒，0~300，預設 30；0 為立即通知）",
)
async def cmd_set_intervals(
    interaction: discord.Interaction,
    schedule_check_sec: app_commands.Range[int, 15, 300] | None = None,
    catalog_refresh_min: app_commands.Range[int, 5, 120] | None = None,
    rank_sync_hours: app_commands.Range[int, 1, 48] | None = None,
    vip_watch_min: app_commands.Range[int, 3, 180] | None = None,
    ddp_disconnect_grace_sec: app_commands.Range[int, 0, 300] | None = None,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return
    if schedule_check_sec is not None and not (15 <= schedule_check_sec <= 300):
        await interaction.response.send_message(
            "❌ `schedule_check_sec` 必須介於 **15～300** 秒之間。", ephemeral=True
        )
        return
    if catalog_refresh_min is not None and not (5 <= catalog_refresh_min <= 120):
        await interaction.response.send_message(
            "❌ `catalog_refresh_min` 必須介於 **5～120** 分鐘之間。", ephemeral=True
        )
        return
    if rank_sync_hours is not None and not (1 <= rank_sync_hours <= 48):
        await interaction.response.send_message(
            "❌ `rank_sync_hours` 必須介於 **1～48** 小時之間。", ephemeral=True
        )
        return
    if vip_watch_min is not None and not (3 <= vip_watch_min <= 180):
        await interaction.response.send_message(
            "❌ `vip_watch_min` 必須介於 **3～180** 分鐘之間。",
            ephemeral=True,
        )
        return
    if ddp_disconnect_grace_sec is not None and not (0 <= ddp_disconnect_grace_sec <= 300):
        await interaction.response.send_message(
            "❌ `ddp_disconnect_grace_sec` 必須介於 **0～300** 秒之間。",
            ephemeral=True,
        )
        return
    changed = any(
        v is not None
        for v in (
            schedule_check_sec,
            catalog_refresh_min,
            rank_sync_hours,
            vip_watch_min,
            ddp_disconnect_grace_sec,
        )
    )
    if changed:
        cfg = await bot._run_db(
            bot._save_intervals_to_db,
            schedule_check_sec=schedule_check_sec,
            catalog_refresh_min=catalog_refresh_min,
            rank_sync_hours=rank_sync_hours,
            vip_watch_min=vip_watch_min,
            ddp_disconnect_grace_sec=ddp_disconnect_grace_sec,
        )
        bot.apply_loop_intervals(cfg)
        if ddp_disconnect_grace_sec is not None:
            bot.reschedule_ddp_disconnect_grace_timer(cfg["ddp_disconnect_grace_sec"])
        title = "✅ 已即時更新背景排程週期"
        color = discord.Color.green()
    else:
        cfg = await bot._run_db(bot.get_current_intervals)
        title = "⏱️ 目前排程與串流設定"
        color = discord.Color.blurple()

    next_wake_txt = (
        f"📅 依官方賽季自動排程（下次：<t:{int(bot._round_next_wake_ts)}:R>）"
        if bot._round_next_wake_ts
        else "📅 依官方賽季時間自動排程"
    )
    embed = discord.Embed(title=title, color=color)
    embed.add_field(name="股價／指定價／買賣單／成交／新創", value="⚡ **DDP 長連線即時推播（0 次/分）**", inline=False)
    embed.add_field(name="新賽季與博物館偵測", value=next_wake_txt, inline=False)
    embed.add_field(name="定時推播檢查", value=f"每 `{cfg['schedule_check_sec']}` 秒", inline=True)
    embed.add_field(name="公司選單快取更新", value=f"每 `{cfg['catalog_refresh_min']}` 分鐘", inline=True)
    embed.add_field(name="排行榜玩家同步", value=f"每 `{cfg['rank_sync_hours']}` 小時", inline=True)
    embed.add_field(name="VIP 監察輪詢", value=f"每 `{cfg['vip_watch_min']}` 分鐘", inline=True)
    grace_val = (
        f"`{cfg['ddp_disconnect_grace_sec']}` 秒"
        if cfg["ddp_disconnect_grace_sec"] > 0
        else "`0` 秒（立即通知）"
    )
    embed.add_field(name="DDP 斷線通知寬限期", value=grace_val, inline=True)
    _set_timed_footer(embed, "設定已保存至資料庫，重啟 Bot 仍會自動套用。")
    await interaction.response.send_message(embed=embed, ephemeral=True)


class StatusRefreshView(discord.ui.View):
    def __init__(self, *, sys_notify_enabled: bool = False) -> None:
        super().__init__(timeout=600)
        self._sync_sys_notify_btn(sys_notify_enabled)

    def _sync_sys_notify_btn(self, enabled: bool) -> None:
        if enabled:
            self.toggle_sys_notify_btn.label = "🔕 關閉系統監控通知"
            self.toggle_sys_notify_btn.style = discord.ButtonStyle.secondary
        else:
            self.toggle_sys_notify_btn.label = "🔔 開啟此頻道系統監控通知"
            self.toggle_sys_notify_btn.style = discord.ButtonStyle.success

    @discord.ui.button(label="🔄 重新整理倒數與狀態", style=discord.ButtonStyle.secondary, row=0)
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可重新整理狀態。", ephemeral=True
            )
            return
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)

    @discord.ui.button(label="📜 查看最近日誌", style=discord.ButtonStyle.secondary, row=0)
    async def view_logs_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 僅限 Bot 擁有者可查看系統日誌。", ephemeral=True
            )
            return
        view = StatusLogView(warnings_only=False)
        await interaction.response.send_message(
            embed=build_status_log_embed(warnings_only=False),
            view=view,
            ephemeral=True,
        )

    @discord.ui.button(label="🔔 開啟此頻道系統監控通知", style=discord.ButtonStyle.success, row=1)
    async def toggle_sys_notify_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可設定系統監控通知。", ephemeral=True
            )
            return
        cur = await bot._run_db(bot.get_system_notify_config)
        if cur:
            await bot._run_db(bot.set_system_notify_config, None)
            msg = "已關閉系統監控通知。"
        else:
            if not interaction.channel_id:
                await interaction.followup.send("無法取得目前頻道 ID。", ephemeral=True)
                return
            await bot._run_db(bot.set_system_notify_config, interaction.channel_id, interaction.user.id)
            msg = (
                f"已開啟系統監控通知，後續 Bot 啟動／重啟／關閉、DDP 斷線／恢復、伺服器限流、"
                f"換賽季清理公告與歷史博物館更新將通知於 <#{interaction.channel_id}>。"
            )
        new_cfg = await bot._run_db(bot.get_system_notify_config)
        self._sync_sys_notify_btn(bool(new_cfg))
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        await interaction.followup.send(msg, ephemeral=True)

    @discord.ui.button(label="📥 立即背景預熱", style=discord.ButtonStyle.primary, row=1)
    async def start_museum_prefetch_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可啟動背景預熱。", ephemeral=True
            )
            return
        started = bot.start_museum_prefetch(initial_delay=1.0)
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        if started:
            await interaction.followup.send(
                "已啟動博物館本地快取背景預熱（自動跳過已存在的賽季檔案，低速限流不影響正常指令）。",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                f"博物館本地快取背景預熱目前已在執行中：{bot._museum_prefetch_state}",
                ephemeral=True,
            )

    @discord.ui.button(label="🧹 清除記憶體快取", style=discord.ButtonStyle.secondary, row=2)
    async def clear_museum_cache_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可清除快取。", ephemeral=True
            )
            return
        removed = bot.api.clear_museum_cache(include_disk=False)
        gc.collect()
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        await interaction.followup.send(
            f"已清除 `{removed}` 筆博物館記憶體快取並執行記憶體回收（本地磁碟快取保留）。",
            ephemeral=True,
        )

    @discord.ui.button(label="🗑️ 清空本地博物館快取", style=discord.ButtonStyle.danger, row=2)
    async def clear_museum_disk_cache_btn(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        await interaction.response.defer()
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.followup.send(
                "⛔ 僅限 Bot 擁有者可清除快取。", ephemeral=True
            )
            return
        if bot._museum_prefetch_task and not bot._museum_prefetch_task.done():
            bot._museum_prefetch_task.cancel()
        mem_removed = bot.api.clear_museum_cache(include_disk=False)
        disk_removed = await asyncio.to_thread(bot.api.clear_museum_disk_cache)
        bot._museum_prefetch_state = "已清空（可點「立即背景預熱」重建）"
        gc.collect()
        await interaction.edit_original_response(embed=await build_status_embed(), view=self)
        await interaction.followup.send(
            f"已清除 `{mem_removed}` 筆記憶體快取與 `{disk_removed}` 個本地博物館快取檔案，並執行記憶體回收。",
            ephemeral=True,
        )

@bot.tree.command(name="status", description="查看 Bot 連線狀態、記憶體、背景排程健康度與資料庫統計（限 Bot 擁有者）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_status(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.followup.send(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return
    sys_cfg = await bot._run_db(bot.get_system_notify_config)
    embed = await build_status_embed()
    await interaction.followup.send(
        embed=embed,
        view=StatusRefreshView(sys_notify_enabled=bool(sys_cfg)),
        ephemeral=True,
    )


@bot.tree.command(
    name="db_optimize",
    description="清理過期資料、補齊索引並執行 SQLite VACUUM 壓縮優化（限 Bot 擁有者）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    dry_run="設為 True 僅預覽可清理筆數，不實際修改資料庫（預設 False）",
    prune_dead_channels="是否順便掃描並移除已無法存取（404/403）頻道的幽靈訂閱（預設 False）",
)
async def cmd_db_optimize(
    interaction: discord.Interaction,
    dry_run: bool = False,
    prune_dead_channels: bool = False,
) -> None:
    await _admin_commands_mod.cmd_db_optimize(
        interaction,
        dry_run=dry_run,
        prune_dead_channels=prune_dead_channels,
    )


@bot.tree.command(
    name="db_backup",
    description="立即建立 SQLite 線上熱備份（.db.gz + SHA-256）並可下載副本（限 Bot 擁有者）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    attach_file="是否將備份壓縮檔（.db.gz）作為私密附件回傳供下載（預設 False；超過 8 MB 時略過附件）",
)
async def cmd_db_backup(
    interaction: discord.Interaction,
    attach_file: bool = False,
) -> None:
    await _admin_commands_mod.cmd_db_backup(interaction, attach_file=attach_file)


@bot.tree.command(
    name="blacklist",
    description="管理 Bot 全域黑名單（限 Bot 擁有者／管理員，被封鎖者跨伺服器無法使用任何功能）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.choices(
    action=[
        app_commands.Choice(name="加入黑名單（跨伺服器封鎖）", value="add"),
        app_commands.Choice(name="移出黑名單（解除封鎖）", value="remove"),
        app_commands.Choice(name="查看目前黑名單", value="list"),
    ]
)
@app_commands.describe(
    action="要執行的操作：加入、移出或查看黑名單",
    user_id="目標 Discord User ID（可直接貼上數字 ID 或 @提及；移出時可由選單挑選）",
    reason="封鎖原因備註（選填，最多 200 字，僅加入時使用）",
    clear_subs="加入黑名單時是否順便清除該使用者跨所有伺服器的既有訂閱（預設 True）",
)
@app_commands.autocomplete(user_id=blacklist_user_autocomplete)
async def cmd_blacklist(
    interaction: discord.Interaction,
    action: app_commands.Choice[str],
    user_id: str | None = None,
    reason: str | None = None,
    clear_subs: bool = True,
) -> None:
    await _admin_commands_mod.cmd_blacklist(
        interaction,
        action,
        user_id=user_id,
        reason=reason,
        clear_subs=clear_subs,
    )


@bot.tree.command(
    name="force_bind",
    description="強制綁定指定 Discord 帳號與 ACGN 帳號，略過簡介驗證（限 Bot 擁有者／管理員）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    discord_user_id="目標 Discord User ID 或 @提及",
    acgn_user="目標 ACGN User ID、個人頁網址或從選單選取",
    overwrite="若雙方已有衝突綁定，是否強制覆蓋舊紀錄（預設 False）",
)
@app_commands.autocomplete(acgn_user=user_autocomplete)
async def cmd_force_bind(
    interaction: discord.Interaction,
    discord_user_id: str,
    acgn_user: str,
    overwrite: bool = False,
) -> None:
    await _admin_commands_mod.cmd_force_bind(
        interaction,
        discord_user_id,
        acgn_user,
        overwrite=overwrite,
    )


@bot.tree.command(
    name="force_unbind",
    description="強制解除指定 Discord 或 ACGN 帳號的綁定紀錄（限 Bot 擁有者／管理員）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    target="從選單挑選，或直接輸入 Discord User ID／@提及、ACGN User ID 或個人頁網址",
)
@app_commands.autocomplete(target=bound_account_autocomplete)
async def cmd_force_unbind(
    interaction: discord.Interaction,
    target: str,
) -> None:
    await _admin_commands_mod.cmd_force_unbind(interaction, target)


@bot.tree.command(
    name="season_report",
    description="查看最新一期商業季度報告（營利、股價、市值、資本額與大富翁五榜切換）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(board="選填：預設開啟哪一張排行榜（預設為營利排行）")
@app_commands.choices(
    board=[
        app_commands.Choice(name="公司營利排行", value="profit"),
        app_commands.Choice(name="熱門交易排行", value="price"),
        app_commands.Choice(name="公司市值排行", value="value"),
        app_commands.Choice(name="公司資本額排行", value="capital"),
        app_commands.Choice(name="玩家財富排行（大富翁）", value="wealth"),
    ]
)
@app_commands.checks.cooldown(1, 10.0)
async def cmd_season_report(
    interaction: discord.Interaction,
    board: app_commands.Choice[str] | None = None,
) -> None:
    await _user_commands_mod.cmd_season_report(interaction, board=board)


@bot.tree.command(
    name="museum_top3",
    description="查看 ACGN 股市歷史博物館各賽季歷史前 3 名（總市值／股價／營利／資本額／玩家財富）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    round="選填：從下拉選單選取歷史賽季（留空預設顯示最新一期歷史賽季）",
)
@app_commands.autocomplete(round=museum_round_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_top3(
    interaction: discord.Interaction,
    round: str | None = None,
) -> None:
    await _museum_commands_mod.cmd_museum_top3(interaction, round=round)


@bot.tree.command(
    name="museum_stock",
    description="跨賽季模糊查詢 ACGN 股市歷史博物館公司資料（支援名稱／別名／標籤／錯字或貼網址）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    company="輸入公司名稱、別名／作品標籤、ID（支援跨賽季模糊搜尋），或直接貼上博物館公司網址",
    round="選填：指定歷史賽季（留空或選 all 會自動跨全部歷史賽季搜尋；貼網址會自動辨識賽季）",
)
@app_commands.autocomplete(round=museum_round_autocomplete, company=museum_company_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_stock(
    interaction: discord.Interaction,
    company: str,
    round: str | None = None,
) -> None:
    await _museum_commands_mod.cmd_museum_stock(interaction, company=company, round=round)


@bot.tree.command(
    name="museum_player",
    description="跨賽季模糊查詢 ACGN 股市歷史博物館玩家資料（財富排行、董事長／經理紀錄）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    player="選填：輸入玩家名稱、User ID 或貼上玩家網址（留空則查詢已綁定帳號）",
    round="選填：指定歷史賽季（留空或選 all 會自動跨全部歷史賽季搜尋；貼博物館網址會自動辨識賽季）",
)
@app_commands.autocomplete(round=museum_round_autocomplete, player=museum_player_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_player(
    interaction: discord.Interaction,
    player: str | None = None,
    round: str | None = None,
) -> None:
    await _museum_commands_mod.cmd_museum_player(interaction, player=player, round=round)


@bot.tree.command(
    name="museum_history",
    description="查看歷史博物館角色的「歷屆身價編年史」跨賽季股價／市值走勢圖與戰績里程碑",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    company="輸入角色／公司名稱、別名標籤、錯字或直接貼上博物館公司網址",
)
@app_commands.autocomplete(company=museum_company_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_history(
    interaction: discord.Interaction,
    company: str,
) -> None:
    await _museum_commands_mod.cmd_museum_history(interaction, company=company)


@bot.tree.command(
    name="museum_career",
    description="查看玩家在歷史博物館的「歷屆生涯戰績牆」（財富排名走勢、董監履歷與常駐愛股）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    player="選填：輸入玩家名稱、User ID 或貼上玩家網址（留空則查詢已綁定帳號）",
)
@app_commands.autocomplete(player=museum_player_autocomplete)
@app_commands.checks.cooldown(1, 5.0)
async def cmd_museum_career(
    interaction: discord.Interaction,
    player: str | None = None,
) -> None:
    await _museum_commands_mod.cmd_museum_career(interaction, player=player)


@bot.tree.command(
    name="museum_gacha",
    description="開啟歷史博物館「傳奇角色盲盒」隨機抽卡（全角色池／歷屆三強傳奇）",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(
    mode="選填：抽卡池模式（預設全歷史角色隨機抽，或切換為僅抽歷屆三強傳奇）",
)
@app_commands.choices(
    mode=[
        app_commands.Choice(name="🎲 全歷史角色池（隨機探索各屆角色）", value=GACHA_MODE_ALL),
        app_commands.Choice(name="🏆 僅抽歷屆三強傳奇（市值／股價／營利 Top 3）", value=GACHA_MODE_TOP3),
    ]
)
@app_commands.checks.cooldown(1, 3.0)
async def cmd_museum_gacha(
    interaction: discord.Interaction,
    mode: app_commands.Choice[str] | None = None,
) -> None:
    await _museum_commands_mod.cmd_museum_gacha(interaction, mode=mode)


@bot.tree.context_menu(name="解析 ACGN 連結")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_parse_acgn_links(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    await _user_commands_mod.ctx_parse_acgn_links(interaction, message=message)


@bot.tree.context_menu(name="管理 Bot 黑名單")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_manage_blacklist(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    await _admin_commands_mod.ctx_manage_blacklist(interaction, member)


@bot.tree.context_menu(name="強制解除 ACGN 綁定")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_force_unbind(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    await _admin_commands_mod.ctx_force_unbind(interaction, member)


@bot.tree.error
async def on_app_command_error(
    interaction: discord.Interaction,
    error: app_commands.AppCommandError,
) -> None:
    if isinstance(error, app_commands.CheckFailure) and interaction.response.is_done():
        return
    if isinstance(error, app_commands.CommandOnCooldown):
        msg = f"指令冷卻中，請在 `{error.retry_after:.1f}` 秒後再試。"
    else:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] Slash command error: %s", err_id, error)
        msg = f"執行指令時發生未預期錯誤，請稍後再試（錯誤代碼：`{err_id}`）。"

    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)



@bot.tree.context_menu(name="查詢 ACGN 玩家檔案")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_lookup_player_profile(
    interaction: discord.Interaction,
    user: discord.User,
) -> None:
    await _user_commands_mod.ctx_lookup_player_profile(interaction, user=user)


@bot.tree.context_menu(name="管理此成員本頻道訂閱")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def ctx_manage_member_channel_subs(
    interaction: discord.Interaction,
    member: discord.Member,
) -> None:
    await _user_commands_mod.ctx_manage_member_channel_subs(interaction, member=member)


@bot.tree.context_menu(name="查看此訊息股價圖表")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_view_message_chart(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    await _user_commands_mod.ctx_view_message_chart(interaction, message=message)


@bot.tree.context_menu(name="快速訂閱此訊息標的")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_quick_subscribe_message_target(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    await _user_commands_mod.ctx_quick_subscribe_message_target(interaction, message=message)


if __name__ == "__main__":
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        raise SystemExit("請先設定環境變數 DISCORD_BOT_TOKEN（或在 .env 中填入）。")
    bot.run(token)
