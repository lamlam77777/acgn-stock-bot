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


class ACGNStockBot(discord.Client):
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

    def __init__(self) -> None:
        super().__init__(intents=discord.Intents.default())
        self.tree = ACGNCommandTree(self)
        db_path = os.getenv("DB_PATH", "acgn_bot.db")
        museum_cache_dir = os.getenv(
            "MUSEUM_CACHE_DIR",
            os.path.join(os.path.dirname(os.path.abspath(db_path)), "museum_cache"),
        )
        self.api = ACGNStockClient(
            cache_ttl=45.0,
            timeout=12.0,
            museum_cache_dir=museum_cache_dir,
            on_rate_limited=self._on_rate_limited,
        )
        self.store = SubscriptionStore(
            db_path,
            backup_dir=DB_BACKUP_DIR or None,
            auto_restore_on_startup=DB_AUTO_RESTORE_ON_STARTUP,
            require_existing_db=DB_REQUIRE_EXISTING_ON_STARTUP,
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
        self._bind_user_locks: dict[int, asyncio.Lock] = {}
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

    async def _migrate_legacy_museum_baseline(self, *, legacy_overdue: bool = False) -> None:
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

    def _get_museum_cache_lock(self) -> asyncio.Lock:
        if self._museum_cache_lock is None:
            self._museum_cache_lock = asyncio.Lock()
        return self._museum_cache_lock

    async def _preload_museum_rounds(self) -> None:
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

    async def get_verified_museum_rounds(self, *, timeout: float | None = None) -> list[dict]:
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

    def is_museum_prefetch_running(self) -> bool:
        return bool(self._museum_prefetch_task and not self._museum_prefetch_task.done())

    def start_museum_prefetch(self, initial_delay: float = 20.0) -> bool:
        """啟動博物館本地磁碟快取背景預熱任務（若已在執行中則回傳 False）。"""
        if self.is_museum_prefetch_running():
            return False
        self._museum_prefetch_state = f"準備中（{int(initial_delay)} 秒後開始）"
        self._museum_prefetch_task = asyncio.create_task(
            self._run_museum_disk_prefetch(initial_delay=initial_delay)
        )
        return True

    async def _run_museum_disk_prefetch(self, initial_delay: float = 20.0) -> None:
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
                    rkey, delay_sec=MUSEUM_PREFETCH_DELAY_SEC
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

    async def on_message(self, message: discord.Message) -> None:
        """收到 @Bot 提及或私訊時，內含 ACGN／博物館連結則回覆預覽卡片，否則回覆 Bot 使用說明（免 Message Content Intent）。"""
        if message.author.bot or self.user is None or message.author.id == self.user.id:
            return
        is_dm = isinstance(message.channel, discord.DMChannel)
        is_mentioned = self.user in message.mentions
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

    # ---------- 系統斷線／重啟通知（可於 /status 一鍵開關） ----------
    def get_system_notify_config(self) -> dict | None:
        raw = self.store.get_meta("system_status_notify")
        if raw:
            try:
                cfg = json.loads(raw)
                if isinstance(cfg, dict):
                    if cfg.get("disabled"):
                        return None
                    if int(cfg.get("channel_id") or 0) > 0:
                        return {
                            "channel_id": int(cfg["channel_id"]),
                            "user_id": int(cfg.get("user_id") or 0),
                        }
            except Exception:
                pass
        env_ch = (os.getenv("SYSTEM_NOTIFY_CHANNEL_ID") or "").strip()
        if env_ch.isdigit():
            return {"channel_id": int(env_ch), "user_id": 0}
        return None

    def set_system_notify_config(self, channel_id: int | None, user_id: int | None = None) -> None:
        if not channel_id:
            # 明確寫入 disabled 標記，避免關閉後又退回 .env 的 SYSTEM_NOTIFY_CHANNEL_ID
            self.store.set_meta(
                "system_status_notify",
                json.dumps({"disabled": True}, separators=(",", ":")),
            )
        else:
            self.store.set_meta(
                "system_status_notify",
                json.dumps(
                    {"channel_id": int(channel_id), "user_id": int(user_id or 0)},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            )

    async def _send_system_status_notice(
        self,
        embed: discord.Embed,
        timeout: float = 8.0,
        *,
        ddp_recovery_expected_gen: int | None = None,
    ) -> bool:
        """發送系統監控狀態通知，成功送出時回傳 True，未設定、頻道無效或發送失敗時回傳 False。"""
        cfg = await self._run_db(self.get_system_notify_config)
        if not cfg:
            return False
        if ddp_recovery_expected_gen is not None and not self._is_ddp_recovery_valid(
            ddp_recovery_expected_gen
        ):
            return False
        ch_id = cfg["channel_id"]
        uid = cfg.get("user_id") or 0
        mentions = format_mentions([uid]) if uid else None
        try:
            channel = self.get_channel(ch_id) or await asyncio.wait_for(
                self.fetch_channel(ch_id), timeout=timeout
            )
            if ddp_recovery_expected_gen is not None and not self._is_ddp_recovery_valid(
                ddp_recovery_expected_gen
            ):
                return False
            if not isinstance(channel, discord.abc.Messageable):
                log.warning("發送系統狀態通知至頻道 %s 失敗: 頻道不可發送訊息", ch_id)
                return False
            await asyncio.wait_for(
                channel.send(
                    content=_build_push_content(embed, mentions),
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(users=True),
                ),
                timeout=timeout,
            )
            return True
        except Exception as exc:
            log.warning("發送系統狀態通知至頻道 %s 失敗: %s", ch_id, exc)
            return False

    @staticmethod
    def _read_linux_boot_id() -> str:
        """讀取 Linux 核心 boot_id（非 Linux 環境安全回傳空字串）。"""
        boot_path = "/proc/sys/kernel/random/boot_id"
        try:
            if os.path.isfile(boot_path):
                with open(boot_path, encoding="utf-8", errors="replace") as fh:
                    return fh.read().strip()
        except OSError:
            pass
        return ""

    @staticmethod
    def _read_git_short_sha() -> str:
        """以純檔案讀取取得目前儲存庫 HEAD 短 SHA（免啟動子行程）。"""
        try:
            head_file = os.path.join(".git", "HEAD")
            if not os.path.isfile(head_file):
                return ""
            with open(head_file, encoding="utf-8", errors="replace") as fh:
                head_txt = fh.read().strip()
            if head_txt.startswith("ref:"):
                ref_rel = head_txt.split(":", 1)[1].strip()
                ref_file = os.path.join(".git", ref_rel)
                if os.path.isfile(ref_file):
                    with open(ref_file, encoding="utf-8", errors="replace") as rfh:
                        return rfh.read().strip()[:7]
                packed = os.path.join(".git", "packed-refs")
                if os.path.isfile(packed):
                    with open(packed, encoding="utf-8", errors="replace") as pfh:
                        for line in pfh:
                            line = line.strip()
                            if line.startswith("#") or " " not in line:
                                continue
                            sha, rname = line.split(" ", 1)
                            if rname.strip() == ref_rel:
                                return sha.strip()[:7]
                return ""
            if len(head_txt) >= 7:
                return head_txt[:7]
        except OSError:
            pass
        return ""

    @staticmethod
    def _format_restart_marker(marker: dict[str, Any]) -> str:
        reason = str(marker.get("reason") or "").strip().lower()
        sha = str(marker.get("sha") or "").strip()[:7]
        bfile = str(marker.get("backup_file") or "").strip()
        detail = str(marker.get("detail") or "").strip()[:120]
        if reason == "auto_deploy":
            return f"自動部署更新（deploy.yml，提交 `{sha}`）" if sha else "自動部署更新（deploy.yml）"
        if reason == "deploy_rollback":
            return f"自動部署失敗回滾（deploy.yml，回退至 `{sha}`）" if sha else "自動部署失敗回滾（deploy.yml）"
        if reason == "db_restore":
            return f"資料庫還原重啟（db-restore.yml，備份 `{bfile}`）" if bfile else "資料庫還原重啟（db-restore.yml）"
        if reason == "restore_rollback":
            return f"資料庫還原失敗回滾（db-restore.yml，備份 `{bfile}`）" if bfile else "資料庫還原失敗回滾（db-restore.yml）"
        if detail:
            return detail
        return f"外部維護作業（{reason}）" if reason else ""

    def _read_restart_reason_marker(self, *, consume: bool = False, max_age_sec: float = 180.0) -> dict[str, Any] | None:
        """讀取部署或還原工作流程寫入的短時效重啟原因標記檔。"""
        mpath = str(getattr(self, "_restart_marker_path", ".restart_reason.json") or ".restart_reason.json")
        if not os.path.isfile(mpath):
            return None
        try:
            with open(mpath, encoding="utf-8") as fh:
                raw = json.load(fh)
        except Exception:
            if consume:
                try:
                    os.unlink(mpath)
                except OSError:
                    pass
            return None
        if consume:
            try:
                os.unlink(mpath)
            except OSError:
                pass
        if not isinstance(raw, dict):
            return None
        raw_ts = raw.get("ts")
        if raw_ts is None or raw_ts == "":
            ts = 0.0
        elif isinstance(raw_ts, bool):
            return None
        else:
            try:
                ts = float(raw_ts)
            except (TypeError, ValueError):
                return None
            if not math.isfinite(ts) or ts < 0.0:
                return None
        if ts > 0.0 and (time.time() - ts) > max_age_sec:
            return None
        return raw

    async def _detect_shutdown_reason(self) -> str:
        """於優雅關機當下快速判定觸發原因（標記檔 → systemd 整機重開機／安全更新 → 訊號類型）。"""
        marker = self._read_restart_reason_marker(consume=False)
        if marker:
            label = self._format_restart_marker(marker)
            if label:
                return label

        if sys.platform.startswith("linux"):
            try:
                proc = await asyncio.create_subprocess_exec(
                    "systemctl",
                    "show",
                    "-p",
                    "ActiveState",
                    "reboot.target",
                    "poweroff.target",
                    "halt.target",
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=0.35)
                except (asyncio.TimeoutError, asyncio.CancelledError):
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass
                    stdout_b = b""
                states = [
                    line.split("=", 1)[1].strip().lower()
                    for line in (stdout_b or b"").decode("utf-8", errors="replace").splitlines()
                    if line.startswith("ActiveState=")
                ]
                reboot_state = states[0] if len(states) > 0 else ""
                poweroff_state = states[1] if len(states) > 1 else ""
                halt_state = states[2] if len(states) > 2 else ""
                if reboot_state in ("activating", "active"):
                    if os.path.exists("/var/run/reboot-required"):
                        pkgs: list[str] = []
                        pkgs_p = "/var/run/reboot-required.pkgs"
                        if os.path.isfile(pkgs_p):
                            try:
                                with open(pkgs_p, encoding="utf-8", errors="replace") as pfh:
                                    pkgs = [ln.strip() for ln in pfh if ln.strip()][:3]
                            except OSError:
                                pkgs = []
                        if pkgs:
                            return f"系統安全更新自動重開機（unattended-upgrades：`{', '.join(pkgs)}`）"
                        return "系統安全更新自動重開機（unattended-upgrades）"
                    return "VM 主機重新開機（System Reboot）"
                if poweroff_state in ("activating", "active") or halt_state in ("activating", "active"):
                    return "VM 主機關機（System Poweroff）"
            except Exception:
                pass

        if getattr(self, "_shutdown_signal_name", "") == "SIGTERM":
            return "手動重啟或 systemd 服務停止（SIGTERM）"
        return "手動中斷或程式關閉（SIGINT / Close）"

    def _resolve_startup_restart_reason(
        self,
        *,
        curr_boot_id: str,
        curr_sha: str,
        marker: dict[str, Any] | None,
    ) -> str:
        """於啟動完成時綜合標記檔、Linux boot_id、Git SHA 與上次關機狀態判定重啟來源。"""
        prev_boot = str(self._prev_boot_id or "").strip()
        prev_sha = str(self._prev_git_sha or "").strip()
        prev_clean = str(self._prev_shutdown_clean or "").strip()
        prev_reason = str(self._prev_shutdown_reason or "").strip()

        if marker:
            reason_code = str(marker.get("reason") or "").strip().lower()
            if reason_code == "auto_deploy" and prev_sha and curr_sha and prev_sha != curr_sha:
                return f"自動部署更新（`{prev_sha}` → `{curr_sha}`）"
            label = self._format_restart_marker(marker)
            if label:
                return label

        if prev_boot and curr_boot_id and prev_boot != curr_boot_id:
            if "安全更新" in prev_reason or "unattended-upgrades" in prev_reason:
                return "VM 整機重開機（系統安全更新）"
            if prev_clean == "1":
                return "VM 整機重開機（System Reboot）"
            return "⚠️ VM 異常重開機（未經優雅關機，可能為主機重啟或異常中斷）"

        if prev_sha and curr_sha and prev_sha != curr_sha:
            return f"程式碼版本更新重啟（`{prev_sha}` → `{curr_sha}`）"

        if self._prev_alive_ts_raw and prev_clean != "1":
            return "⚠️ 異常中斷後自動拉起（未經優雅關機，可能為 OOM / SIGKILL / 閃退）"

        if prev_reason:
            return prev_reason
        if not self._prev_alive_ts_raw:
            return "首次啟動"
        return "服務正常重啟（systemctl restart）"

    async def _notify_startup_ready(self) -> None:
        await self.wait_until_ready()
        await asyncio.sleep(2.0)
        now = time.time()
        last_alive_raw = self._prev_alive_ts_raw
        curr_boot_id = self._read_linux_boot_id()
        curr_sha = self._read_git_short_sha()
        marker = self._read_restart_reason_marker(consume=True)
        restart_reason = self._resolve_startup_restart_reason(
            curr_boot_id=curr_boot_id,
            curr_sha=curr_sha,
            marker=marker,
        )
        await self._run_db(
            self.store.set_meta_many,
            {
                "last_alive_ts": str(int(now)),
                "last_boot_id": curr_boot_id,
                "last_git_sha": curr_sha,
                "last_shutdown_clean": "0",
                "last_shutdown_reason": "",
            },
        )
        sys_notify_cfg = await self._run_db(self.get_system_notify_config)

        # 資料庫自動還原屬於高嚴重度警報：無論是否設定系統通知頻道，都必須私訊 Bot 擁有者
        restore_info = self.store.last_restore_info
        if isinstance(restore_info, dict) and "backup_name" in restore_info and restore_info["backup_name"]:
            r_embed = discord.Embed(
                title="⚠️ [系統警報] 啟動時偵測到資料庫異常並已自動還原",
                color=discord.Color.orange(),
                description="Bot 啟動前檢查到 SQLite 主資料庫異常，已自動隔離損毀檔案並從最新驗證通過的熱備份還原。",
            )
            r_embed.add_field(name="還原來源備份", value=f"`{restore_info['backup_name']}`", inline=False)
            if restore_info.get("backup_age_sec") is not None:
                try:
                    age_txt = _fmt_uptime(float(restore_info["backup_age_sec"]))
                    r_embed.add_field(name="備份年齡（潛在資料回溯窗口）", value=f"約 `{age_txt}`", inline=True)
                except Exception:
                    pass
            r_reason = str(restore_info["reason"])[:200] if "reason" in restore_info and restore_info["reason"] else ""
            r_qdir = str(restore_info["quarantine_dir"]) if "quarantine_dir" in restore_info and restore_info["quarantine_dir"] else ""
            r_embed.add_field(name="觸發原因", value=f"`{r_reason}`", inline=False)
            r_embed.add_field(name="隔離目錄", value=f"`{r_qdir}`", inline=False)
            _set_timed_footer(r_embed, "ACGN Stock Bot 資料庫防護")
            if sys_notify_cfg:
                await self._send_system_status_notice(r_embed)
            await self._notify_owners_dm(r_embed)

        if not sys_notify_cfg:
            return

        downtime_txt = "首次啟動（尚無上次運行紀錄）"
        if last_alive_raw:
            try:
                prev_ts = float(last_alive_raw)
                gap = max(0.0, now - prev_ts)
                downtime_txt = f"約 `{_fmt_uptime(gap)}`（上次心跳 <t:{int(prev_ts)}:T>）"
            except Exception:
                pass

        embed = discord.Embed(
            title="🚀 [系統通知] Bot 已啟動／重啟完成",
            color=discord.Color.green(),
            description="服務已恢復上線，常駐 DDP 即時推播與斷線期間通知補回檢查已自動啟動。",
        )
        embed.add_field(name="重啟來源", value=restart_reason, inline=False)
        embed.add_field(name="推估離線時間", value=downtime_txt, inline=True)
        embed.add_field(name="常駐訂閱數", value=f"`{len(self.realtime._desired_subs)}` 項", inline=True)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        await self._send_system_status_notice(embed)

    async def _notify_owners_dm(self, embed: discord.Embed) -> None:
        """嘗試以私訊通知所有 Bot 擁有者（僅用於高嚴重度系統警報，例如啟動自動還原或備份連續失敗）。"""
        owner_ids: set[int] = set(self._get_env_owner_ids())
        cached_owners = self._owner_ids
        if cached_owners is None:
            try:
                await self.is_bot_owner(0)
            except Exception:
                pass
            cached_owners = self._owner_ids
        if cached_owners:
            owner_ids.update(cached_owners)
        for oid in sorted(owner_ids):
            try:
                user = self.get_user(oid) or await self.fetch_user(oid)
                if user is not None:
                    await user.send(embed=embed)
            except Exception as exc:
                log.warning("私訊通知 Bot 擁有者 %s 失敗: %s", oid, exc)

    def _get_db_backup_lock(self) -> asyncio.Lock:
        if self._db_backup_lock is None:
            self._db_backup_lock = asyncio.Lock()
        return self._db_backup_lock

    @staticmethod
    async def _run_gcloud_subprocess(*args: str, timeout: float = 60.0) -> tuple[int, str, str]:
        """執行 gcloud 子行程；若逾時或取消必先 kill 並 wait 回收，避免孤兒行程殘留。"""
        proc = await asyncio.create_subprocess_exec(
            "gcloud",
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            try:
                await proc.wait()
            except Exception:
                pass
            raise
        return (
            int(proc.returncode or 0),
            (stdout_b or b"").decode("utf-8", errors="replace"),
            (stderr_b or b"").decode("utf-8", errors="replace"),
        )

    async def _sync_backup_to_gcs(self, gz_path: str, sha_path: str) -> tuple[bool, str | None]:
        """若設定 GCS_BACKUP_BUCKET，先傳 .db.gz 再傳 .sha256（以 .sha256 作為完整上傳完成標記）。"""
        bucket = str(GCS_BACKUP_BUCKET or "").strip().rstrip("/")
        if not bucket:
            return (False, None)
        dest = f"{bucket}/" if bucket.startswith("gs://") else f"gs://{bucket}/"
        try:
            rc_gz, _, err_gz = await self._run_gcloud_subprocess("storage", "cp", gz_path, dest, timeout=60.0)
            if rc_gz != 0:
                return (False, err_gz.strip()[:300] or f"exit code {rc_gz}")
            rc_sha, _, err_sha = await self._run_gcloud_subprocess("storage", "cp", sha_path, dest, timeout=60.0)
            if rc_sha != 0:
                return (False, err_sha.strip()[:300] or f"sha256 cp exit code {rc_sha}")
            return (True, None)
        except FileNotFoundError:
            return (False, "gcloud CLI 未安裝")
        except asyncio.TimeoutError:
            return (False, "gcloud storage cp 超時 (60s)")
        except Exception as exc:
            return (False, str(exc)[:300])

    async def _prune_gcs_backups(
        self,
        *,
        retention_days: int = DB_BACKUP_RETENTION_DAYS,
        non_daily_max_days: int = SubscriptionStore.NON_DAILY_BACKUP_MAX_DAYS,
    ) -> tuple[int, str | None]:
        """若設定 GCS_BACKUP_BUCKET 且啟用 GCS_BACKUP_PRUNE_ENABLED，依保留期限清理過期遠端副本。"""
        bucket = str(GCS_BACKUP_BUCKET or "").strip().rstrip("/")
        if not bucket or not GCS_BACKUP_PRUNE_ENABLED:
            return (0, None)
        prune_hold = await self._run_db(self.store.is_backup_prune_held)
        if prune_hold is not None:
            log.warning("備份異常保護鎖生效中，跳過 GCS 過期備份清理: %s", prune_hold)
            return (0, None)
        dest = f"{bucket}/" if bucket.startswith("gs://") else f"gs://{bucket}/"
        try:
            rc_ls, out_ls, err_ls = await self._run_gcloud_subprocess(
                "storage",
                "ls",
                "--all-versions",
                dest,
                timeout=60.0,
            )
            if rc_ls != 0:
                return (0, err_ls.strip()[:300] or f"gcloud storage ls exit code {rc_ls}")
            uris = [
                line.strip()
                for line in out_ls.splitlines()
                if line.strip().startswith("gs://")
            ]
            expired_uris = SubscriptionStore.select_expired_remote_backups(
                uris,
                retention_days=retention_days,
                non_daily_max_days=non_daily_max_days,
            )
            if not expired_uris:
                return (0, None)
            deleted = 0
            for idx in range(0, len(expired_uris), 50):
                prune_hold_now = await self._run_db(self.store.is_backup_prune_held)
                if prune_hold_now is not None:
                    log.warning("備份異常保護鎖已於清理中途生效，立即中止剩餘 GCS 過期備份刪除: %s", prune_hold_now)
                    return (deleted, None)
                chunk = expired_uris[idx : idx + 50]
                rc_rm, _, err_rm = await self._run_gcloud_subprocess(
                    "storage",
                    "rm",
                    "--all-versions",
                    "--",
                    *chunk,
                    timeout=60.0,
                )
                if rc_rm != 0:
                    return (deleted, err_rm.strip()[:300] or f"gcloud storage rm exit code {rc_rm}")
                deleted += len(chunk)
            return (deleted, None)
        except FileNotFoundError:
            return (0, "gcloud CLI 未安裝")
        except asyncio.TimeoutError:
            return (0, "gcloud storage 過期清理超時 (60s)")
        except Exception as exc:
            return (0, str(exc)[:300])

    async def _record_backup_health(
        self,
        *,
        ok: bool,
        detail: str = "",
        scope: str = "all",
        gcs_synced: bool = False,
    ) -> None:
        """記錄備份成功／連續失敗狀態（區分本機與 GCS 同步）；連續失敗達 2 次以上時每 12 小時私訊提醒擁有者。"""
        now = time.time()
        try:
            if ok:
                if scope == "local":
                    await self._run_db(
                        self.store.set_meta_many,
                        {"last_db_local_backup_ok_ts": str(int(now))},
                    )
                    return
                if scope == "gcs":
                    await self._run_db(
                        self.store.set_meta_many,
                        {
                            "last_db_gcs_sync_ok_ts": str(int(now)),
                            "last_db_backup_ok_ts": str(int(now)),
                            "db_backup_fail_streak": "0",
                        },
                    )
                    return
                updates_ok = {
                    "last_db_local_backup_ok_ts": str(int(now)),
                    "last_db_backup_ok_ts": str(int(now)),
                    "db_backup_fail_streak": "0",
                }
                if gcs_synced:
                    updates_ok["last_db_gcs_sync_ok_ts"] = str(int(now))
                await self._run_db(self.store.set_meta_many, updates_ok)
                return
            streak_raw = await self._run_db(self.store.get_meta, "db_backup_fail_streak")
            streak = int(streak_raw or "0") + 1
            last_alert_raw = await self._run_db(self.store.get_meta, "db_backup_fail_alert_ts")
            last_alert_ts = float(last_alert_raw or "0")
            updates = {"db_backup_fail_streak": str(streak)}
            should_alert = streak >= 2 and (now - last_alert_ts) >= 12 * 3600
            if should_alert:
                updates["db_backup_fail_alert_ts"] = str(int(now))
            await self._run_db(self.store.set_meta_many, updates)
            if should_alert:
                embed = discord.Embed(
                    title="⚠️ [系統警報] SQLite 備份／異地同步連續失敗",
                    color=discord.Color.orange(),
                    description=f"備份作業已連續失敗 `{streak}` 次，請檢查磁碟空間或 GCS 權限。",
                )
                if detail:
                    embed.add_field(name="最近錯誤", value=f"`{detail[:250]}`", inline=False)
                _set_timed_footer(embed, "ACGN Stock Bot 資料庫防護")
                await self._notify_owners_dm(embed)
        except Exception as exc:
            log.debug("更新備份健康狀態失敗: %s", exc)

    async def _handle_corrupt_gcs_queue(self, corrupt_entries: list[dict[str, Any]]) -> None:
        """處理已隔離之損壞或缺欄位 GCS 佇列紀錄：記錄告警、更新健康度並私訊擁有者。"""
        if not corrupt_entries:
            return
        reasons = ", ".join(str(e.get("reason") or "unknown") for e in corrupt_entries[:3])
        log.warning("GCS 待補傳佇列偵測到 %d 筆損壞或缺欄位資料（已隔離至 pending_gcs_backup_uploads_corrupt）: %s", len(corrupt_entries), reasons)
        await self._record_backup_health(
            ok=False,
            detail=f"GCS 待補傳佇列損壞或缺欄位（已隔離 {len(corrupt_entries)} 筆）: {reasons}",
            scope="gcs",
        )
        corrupt_embed = discord.Embed(
            title="⚠️ [系統警報] GCS 待補傳佇列偵測到損壞資料（已隔離）",
            color=discord.Color.orange(),
            description=f"系統讀取 GCS 待補傳佇列時發現 `{len(corrupt_entries)}` 筆損壞或缺少必要欄位的紀錄，已隔離保存於 `pending_gcs_backup_uploads_corrupt`，請人工確認異地備份狀態。",
        )
        corrupt_embed.add_field(name="異常摘要", value=f"`{reasons[:250]}`", inline=False)
        _set_timed_footer(corrupt_embed, "ACGN Stock Bot 資料庫防護")
        await self._notify_owners_dm(corrupt_embed)

    async def _load_pending_gcs_uploads(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        corrupt: list[dict[str, Any]] = []
        try:
            items, corrupt = await self._run_db(self.store.load_pending_gcs_uploads)
        except Exception as exc:
            log.warning("讀取 SQLite GCS 待補傳佇列失敗，將僅讀取檔案系統備援清單: %s", exc)
        if corrupt:
            await self._handle_corrupt_gcs_queue(corrupt)
        fb_items, fb_corrupt = await asyncio.to_thread(self.store.load_pending_gcs_fallback)
        if fb_corrupt:
            await self._handle_corrupt_gcs_queue(fb_corrupt)
        if fb_items:
            seen = {str(it.get("filename") or "") for it in items}
            for fb in fb_items:
                fn = str(fb.get("filename") or "")
                if fn and fn not in seen:
                    items.append(fb)
                    seen.add(fn)
        return items

    async def _get_pending_gcs_upload_filenames(self) -> set[str]:
        items = await self._load_pending_gcs_uploads()
        return {str(it.get("filename") or "") for it in items if it.get("filename")}

    async def _save_pending_gcs_uploads(self, items: list[dict[str, Any]]) -> None:
        if len(items) > 50:
            log.warning("GCS 待補傳佇列已累積 %d 份備份，請儘速檢查異地備份連線或權限", len(items))
        await self._run_db(
            self.store.set_meta_many,
            {"pending_gcs_backup_uploads": json.dumps(items, ensure_ascii=False, separators=(",", ":"))},
        )

    async def _enqueue_pending_gcs_upload(
        self,
        *,
        filename: str,
        gz_path: str,
        sha256_path: str,
        prefix: str = "daily",
    ) -> bool:
        try:
            count, corrupt = await self._run_db(
                self.store.enqueue_pending_gcs_upload,
                filename=filename,
                gz_path=gz_path,
                sha256_path=sha256_path,
                prefix=prefix,
            )
            if count > 50:
                log.warning("GCS 待補傳佇列已累積 %d 份備份，請儘速檢查異地備份連線或權限", count)
            if corrupt:
                await self._handle_corrupt_gcs_queue(corrupt)
            return True
        except Exception as exc:
            log.warning("寫入 GCS 待補傳佇列失敗 (%s): %s", filename, exc)
            await self._record_backup_health(
                ok=False,
                detail=f"寫入 GCS 待補傳佇列失敗 ({filename}): {exc}",
                scope="gcs",
            )
            err_embed = discord.Embed(
                title="⚠️ [系統警報] GCS 待補傳佇列寫入失敗",
                color=discord.Color.orange(),
                description="系統無法將異地備份任務寫入持久化待補傳佇列，若背景上傳中斷將無法自動補傳，請檢查 SQLite 狀態。",
            )
            err_embed.add_field(name="備份檔名", value=f"`{filename}`", inline=False)
            err_embed.add_field(name="錯誤訊息", value=f"`{str(exc)[:250]}`", inline=False)
            _set_timed_footer(err_embed, "ACGN Stock Bot 資料庫防護")
            await self._notify_owners_dm(err_embed)
            return False

    async def _remove_pending_gcs_upload(self, filename: str) -> bool:
        db_removed = False
        try:
            db_removed, corrupt = await self._run_db(self.store.remove_pending_gcs_upload, filename)
            if corrupt:
                await self._handle_corrupt_gcs_queue(corrupt)
        except Exception as exc:
            log.warning("移除 GCS 待補傳項目失敗 (%s): %s", filename, exc)
            await self._record_backup_health(
                ok=False,
                detail=f"移除 GCS 待補傳項目失敗 ({filename}): {exc}",
                scope="gcs",
            )
        fb_removed, fb_corrupt = await asyncio.to_thread(self.store.remove_pending_gcs_fallback, filename)
        if fb_corrupt:
            await self._handle_corrupt_gcs_queue(fb_corrupt)
        return bool(db_removed or fb_removed)

    async def _retry_pending_gcs_uploads(self) -> tuple[int, int]:
        """重試先前因關機中斷或暫時錯誤而未完成的 GCS 異地備份上傳（單項原子移除，不覆蓋並發新增）。"""
        if not str(GCS_BACKUP_BUCKET or "").strip():
            return (0, 0)
        items = await self._load_pending_gcs_uploads()
        if not items:
            return (0, 0)
        succeeded = 0
        failed = 0
        for item in items:
            fname = str(item.get("filename") or "")
            gz_path = str(item.get("gz_path") or "")
            sha_path = str(item.get("sha256_path") or "")
            if not (os.path.isfile(gz_path) and os.path.isfile(sha_path)):
                failed += 1
                log.warning("GCS 待補傳備份本機檔案遺失，無法補傳：%s", fname)
                await self._run_db(self.store.record_missing_gcs_upload, item)
                await self._record_backup_health(
                    ok=False,
                    detail=f"GCS 待補傳備份本機檔案遺失: {fname}",
                    scope="gcs",
                )
                miss_embed = discord.Embed(
                    title="⚠️ [系統警報] GCS 待補傳備份的本機檔案已遺失",
                    color=discord.Color.orange(),
                    description="系統嘗試補傳未完成同步的 SQLite 備份至 GCS 時，發現本機備份或 `.sha256` 檔案已不存在，請人工確認異地備份完整性。",
                )
                miss_embed.add_field(name="遺失檔名", value=f"`{fname}`", inline=False)
                _set_timed_footer(miss_embed, "ACGN Stock Bot 資料庫防護")
                await self._notify_owners_dm(miss_embed)
                continue
            ok_s, err_s = await self._sync_backup_to_gcs(gz_path, sha_path)
            if ok_s:
                await self._remove_pending_gcs_upload(fname)
                succeeded += 1
                await self._record_backup_health(ok=True, scope="gcs")
                log.info("已完成 GCS 異地備份補傳：%s", fname)
            else:
                failed += 1
                err_msg = err_s or "unknown error"
                log.warning("GCS 異地備份補傳失敗 (%s): %s", fname, err_msg)
                await self._record_backup_health(
                    ok=False,
                    detail=f"GCS 補傳失敗 ({fname}): {err_msg}",
                    scope="gcs",
                )
        return (succeeded, failed)

    async def run_db_backup(
        self,
        *,
        prefix: str = "daily",
        sync_gcs: bool = True,
        sync_gcs_in_background: bool = False,
    ) -> dict[str, Any]:
        """受並發鎖保護地執行 SQLite 線上熱備份，並視設定同步至 GCS 與清理過期遠端副本。"""
        async with self._get_db_backup_lock():
            protected_pending = await self._get_pending_gcs_upload_filenames()
            info = await asyncio.to_thread(
                self.store.create_hot_backup,
                prefix=prefix,
                retention_days=DB_BACKUP_RETENTION_DAYS,
                protected_filenames=protected_pending,
            )
            prune_skipped = info.get("prune_skipped_reason")
            if prune_skipped:
                warn_embed = discord.Embed(
                    title="⚠️ [系統警報] 新備份體積異常，已暫停自動清理舊備份",
                    color=discord.Color.orange(),
                    description="為防止異常或空資料庫覆蓋歷史健康備份，系統已保留既有本機與遠端備份，請人工確認。",
                )
                warn_embed.add_field(name="新備份檔名", value=f"`{info['filename']}`", inline=False)
                warn_embed.add_field(name="偵測原因", value=f"`{str(prune_skipped)[:250]}`", inline=False)
                _set_timed_footer(warn_embed, "ACGN Stock Bot 資料庫防護")
                await self._notify_owners_dm(warn_embed)

            gcs_enabled = bool(sync_gcs and str(GCS_BACKUP_BUCKET or "").strip())
            gcs_synced = False
            gcs_sync_pending = False
            gcs_error: str | None = None
            gcs_pruned = 0
            gcs_prune_error: str | None = None
            gcs_queue_persisted = True
            gcs_fallback_persisted = False
            if gcs_enabled and sync_gcs_in_background:
                gcs_queue_persisted = await self._enqueue_pending_gcs_upload(
                    filename=str(info["filename"]),
                    gz_path=str(info["path"]),
                    sha256_path=str(info["sha256_path"]),
                    prefix=prefix,
                )
                if gcs_queue_persisted:
                    gcs_sync_pending = True

                    async def _bg_gcs_sync() -> None:
                        try:
                            ok_s, err_s = await self._sync_backup_to_gcs(str(info["path"]), str(info["sha256_path"]))
                        except asyncio.CancelledError:
                            log.warning("背景 SQLite 熱備份異地同步 GCS 被取消 (%s)，已保留於待補傳佇列", info["filename"])
                            raise
                        if not ok_s:
                            err_msg = err_s or "unknown error"
                            log.warning("背景 SQLite 熱備份異地同步 GCS 失敗 (%s): %s（已保留於待補傳佇列）", info["filename"], err_msg)
                            await self._record_backup_health(ok=False, detail=f"GCS 同步失敗: {err_msg}", scope="gcs")
                            return
                        await self._remove_pending_gcs_upload(str(info["filename"]))
                        await self._record_backup_health(ok=True, scope="gcs")
                        if not prune_skipped:
                            async with self._get_db_backup_lock():
                                _, err_p = await self._prune_gcs_backups(retention_days=DB_BACKUP_RETENTION_DAYS)
                            if err_p:
                                log.warning("背景 GCS 過期備份清理失敗: %s", err_p)

                    _t = asyncio.create_task(_bg_gcs_sync())
                    self._bg_tasks.add(_t)
                    _t.add_done_callback(self._bg_tasks.discard)
                else:
                    # 待補傳佇列無法寫入 SQLite：不可啟動無持久化保障的背景任務，改為同步上傳並視需要寫入檔案系統備援保護
                    log.warning("GCS 待補傳佇列寫入失敗 (%s)，改為同步執行異地備份上傳以確保完成", info["filename"])
                    gcs_synced, gcs_error = await self._sync_backup_to_gcs(
                        str(info["path"]),
                        str(info["sha256_path"]),
                    )
                    if gcs_synced:
                        await self._remove_pending_gcs_upload(str(info["filename"]))
                    else:
                        gcs_fallback_persisted, fb_corrupt = await asyncio.to_thread(
                            self.store.enqueue_pending_gcs_fallback,
                            filename=str(info["filename"]),
                            gz_path=str(info["path"]),
                            sha256_path=str(info["sha256_path"]),
                            prefix=prefix,
                        )
                        if fb_corrupt:
                            await self._handle_corrupt_gcs_queue(fb_corrupt)
                        if gcs_fallback_persisted:
                            log.warning(
                                "SQLite 熱備份同步 GCS 失敗 (%s): %s（DB 佇列不可用，已寫入本機備援保護檔待下次補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                        else:
                            log.error(
                                "SQLite 熱備份同步 GCS 失敗且無法寫入任何待補傳佇列 (%s): %s（下次啟動不會自動補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                            unpersisted_embed = discord.Embed(
                                title="🚨 [系統警報] GCS 同步失敗且待補傳佇列均無法持久化",
                                color=discord.Color.red(),
                                description="本次異地備份上傳失敗，且 SQLite 與本機備援保護檔皆無法寫入，下次啟動將**不會**自動補傳，請立即人工處理。",
                            )
                            unpersisted_embed.add_field(name="備份檔名", value=f"`{info['filename']}`", inline=False)
                            unpersisted_embed.add_field(name="同步錯誤", value=f"`{str(gcs_error or 'unknown error')[:250]}`", inline=False)
                            _set_timed_footer(unpersisted_embed, "ACGN Stock Bot 資料庫防護")
                            await self._notify_owners_dm(unpersisted_embed)
                    if not prune_skipped:
                        gcs_pruned, gcs_prune_error = await self._prune_gcs_backups(
                            retention_days=DB_BACKUP_RETENTION_DAYS,
                        )
                        if gcs_prune_error:
                            log.warning("GCS 過期備份清理失敗: %s", gcs_prune_error)
            elif gcs_enabled:
                gcs_synced, gcs_error = await self._sync_backup_to_gcs(
                    str(info["path"]),
                    str(info["sha256_path"]),
                )
                if gcs_synced:
                    await self._remove_pending_gcs_upload(str(info["filename"]))
                else:
                    gcs_queue_persisted = await self._enqueue_pending_gcs_upload(
                        filename=str(info["filename"]),
                        gz_path=str(info["path"]),
                        sha256_path=str(info["sha256_path"]),
                        prefix=prefix,
                    )
                    if gcs_queue_persisted:
                        if gcs_error:
                            log.warning("SQLite 熱備份異地同步 GCS 失敗 (%s): %s（已寫入待補傳佇列）", info["filename"], gcs_error)
                    else:
                        gcs_fallback_persisted, fb_corrupt = await asyncio.to_thread(
                            self.store.enqueue_pending_gcs_fallback,
                            filename=str(info["filename"]),
                            gz_path=str(info["path"]),
                            sha256_path=str(info["sha256_path"]),
                            prefix=prefix,
                        )
                        if fb_corrupt:
                            await self._handle_corrupt_gcs_queue(fb_corrupt)
                        if gcs_fallback_persisted:
                            log.warning(
                                "SQLite 熱備份異地同步 GCS 失敗 (%s): %s（DB 佇列不可用，已寫入本機備援保護檔待下次補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                        else:
                            log.error(
                                "SQLite 熱備份異地同步 GCS 失敗且無法寫入任何待補傳佇列 (%s): %s（下次啟動不會自動補傳）",
                                info["filename"],
                                gcs_error or "unknown error",
                            )
                if not prune_skipped:
                    gcs_pruned, gcs_prune_error = await self._prune_gcs_backups(
                        retention_days=DB_BACKUP_RETENTION_DAYS,
                    )
                    if gcs_prune_error:
                        log.warning("GCS 過期備份清理失敗: %s", gcs_prune_error)
            info["gcs_enabled"] = gcs_enabled
            info["gcs_synced"] = gcs_synced
            info["gcs_sync_pending"] = gcs_sync_pending
            info["gcs_queue_persisted"] = gcs_queue_persisted
            info["gcs_fallback_persisted"] = gcs_fallback_persisted
            info["gcs_error"] = gcs_error
            info["gcs_pruned"] = gcs_pruned
            info["gcs_prune_error"] = gcs_prune_error
            if gcs_enabled and gcs_sync_pending:
                await self._record_backup_health(ok=True, scope="local")
            elif gcs_enabled and not gcs_synced:
                await self._record_backup_health(ok=True, scope="local")
                await self._record_backup_health(ok=False, detail=f"GCS 同步失敗: {gcs_error or 'unknown error'}", scope="gcs")
            else:
                await self._record_backup_health(ok=True, scope="all", gcs_synced=gcs_synced)
            return info

    @tasks.loop(hours=min(24, DB_BACKUP_INTERVAL_HOURS))
    async def daily_db_backup_loop(self) -> None:
        try:
            if str(GCS_BACKUP_BUCKET or "").strip():
                async with self._get_db_backup_lock():
                    await self._retry_pending_gcs_uploads()
            existing = await self._run_db(self.store.list_backups)
            now = time.time()
            recent_daily_candidates = [
                b for b in existing
                if str(b.get("filename", "")).startswith("daily_")
                and bool(b.get("has_sha256"))
                and (now - float(b.get("mtime") or 0.0)) < max(3600.0, DB_BACKUP_INTERVAL_HOURS * 1800.0)
            ]
            verified_recent_daily = None
            for cand in recent_daily_candidates:
                if await self._run_db(self.store.verify_backup_sha256, str(cand["path"])):
                    verified_recent_daily = cand
                    break
            if verified_recent_daily is not None:
                async with self._get_db_backup_lock():
                    can_prune, skip_reason = await self._run_db(
                        self.store.is_recent_backup_healthy_for_prune,
                        str(verified_recent_daily["filename"]),
                    )
                    if not can_prune:
                        log.warning(
                            "近期每日備份 %s 未通過健康基準或保護鎖生效中（%s），已跳過本機與 GCS 過期備份清理。",
                            verified_recent_daily["filename"],
                            skip_reason,
                        )
                        return
                    protected_pending = await self._get_pending_gcs_upload_filenames()
                    pruned_local = await self._run_db(
                        self.store.prune_expired_backups,
                        retention_days=DB_BACKUP_RETENTION_DAYS,
                        protected_filenames=protected_pending,
                    )
                    gcs_pruned = 0
                    if str(GCS_BACKUP_BUCKET or "").strip():
                        gcs_pruned, gcs_prune_err = await self._prune_gcs_backups(
                            retention_days=DB_BACKUP_RETENTION_DAYS,
                        )
                        if gcs_prune_err:
                            log.warning("排程跳過新備份後清理 GCS 過期備份失敗: %s", gcs_prune_err)
                if pruned_local or gcs_pruned:
                    log.info(
                        "排程跳過重複每日備份，已完成過期備份清理 (local_pruned=%d, gcs_pruned=%d)",
                        len(pruned_local),
                        gcs_pruned,
                    )
                return
            info = await self.run_db_backup(prefix="daily")
            log.info(
                "每日 SQLite 熱備份完成：%s (%.1f KB, %.2fs, pruned=%d, gcs=%s, gcs_pruned=%d)",
                info["filename"],
                float(info["size_bytes"]) / 1024.0,
                float(info.get("duration_sec") or 0.0),
                int(info["pruned"]),
                "ok" if info.get("gcs_synced") else ("disabled" if not info.get("gcs_enabled") else "failed"),
                int(info.get("gcs_pruned") or 0),
            )
        except Exception as exc:
            log.warning("每日 SQLite 熱備份排程失敗: %s", exc)
            await self._record_backup_health(ok=False, detail=str(exc))

    @daily_db_backup_loop.before_loop
    async def _before_daily_db_backup_loop(self) -> None:
        await self.wait_until_ready()

    def _write_health_status(self, *, discord_ready: bool | None = None) -> None:
        """原子寫入應用層健康狀態檔（供部署腳本確認 Discord Ready 與 DDP Connected）。"""
        if discord_ready is not None:
            self._discord_ready = bool(discord_ready)
        health_path = getattr(self, "_health_file", "") or "bot_health.json"
        realtime = getattr(self, "realtime", None)
        payload = {
            "pid": os.getpid(),
            "started_at": round(float(getattr(self, "_started_at", time.time())), 3),
            "updated_at": round(time.time(), 3),
            "discord_ready": bool(getattr(self, "_discord_ready", False)),
            "ddp_connected": bool(getattr(realtime, "is_connected", False)) if realtime else False,
            "active_subs": int(getattr(realtime, "active_sub_count", 0)) if realtime else 0,
            "ready_subs": int(getattr(realtime, "ready_sub_count", 0)) if realtime else 0,
            "desired_subs": int(getattr(realtime, "desired_sub_count", 0)) if realtime else 0,
            "failed_subs": int(getattr(realtime, "failed_sub_count", 0)) if realtime else 0,
            "ddp_subs_synced": bool(getattr(realtime, "is_subscriptions_synced", False)) if realtime else False,
            "ddp_resub_state": str(getattr(realtime, "resub_state", "idle")) if realtime else "idle",
        }
        tmp_path = f"{health_path}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp_path, health_path)
        except Exception as exc:
            log.debug("寫入健康狀態檔 %s 失敗: %s", health_path, exc)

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

    async def _on_realtime_connection_state(
        self,
        state: str,
        reason: str | None,
        metric_sec: float,
    ) -> None:
        self._write_health_status()
        if state == "synced":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            self._last_ddp_partial_failure_notice_ts = 0.0
            if getattr(self, "_ddp_sync_stalled_alerted", False):
                await self._check_ddp_sync_watchdog()
            else:
                self._ddp_sync_pending_since_mono = 0.0
            return
        if state == "connected":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            self._cancel_ddp_disconnect_grace_task()
            if self._ddp_recovery_tasks:
                for rt in list(self._ddp_recovery_tasks):
                    if not rt.done():
                        rt.cancel()
                self._ddp_recovery_tasks.clear()
            self._ddp_disconnect_generation = int(getattr(self, "_ddp_disconnect_generation", 0)) + 1
            self._ddp_disconnect_in_flight_gen = None
            self._ddp_disconnect_in_flight_future = None
            self._last_ddp_disconnect_notice_ts = 0.0
            self._last_ddp_disconnect_retry_ts = 0.0
            self._ddp_disconnect_started_mono = 0.0
            return
        if state == "sync_progress":
            return
        if state == "reconnected":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            prev_gen = int(getattr(self, "_ddp_disconnect_generation", 0))
            already_alerted = float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0
            in_flight_fut = (
                self._ddp_disconnect_in_flight_future
                if getattr(self, "_ddp_disconnect_in_flight_gen", None) == prev_gen
                else None
            )
            # 無論系統通知目前是否啟用，重連恢復時皆須先取消寬限計時、遞增世代並重置斷線去重狀態
            self._cancel_ddp_disconnect_grace_task()
            new_gen = prev_gen + 1
            self._ddp_disconnect_generation = new_gen
            self._ddp_disconnect_in_flight_gen = None
            self._ddp_disconnect_in_flight_future = None
            self._last_ddp_disconnect_notice_ts = 0.0
            self._last_ddp_disconnect_retry_ts = 0.0
            self._ddp_disconnect_started_mono = 0.0
            if already_alerted:
                # 納入 _ddp_recovery_tasks 管理，確保非同步查詢設定或頻道期間若再次斷線可立即取消
                task = asyncio.create_task(
                    self._send_ddp_recovery_notice(metric_sec, expected_gen=new_gen)
                )
                if self._ddp_recovery_tasks is None:
                    self._ddp_recovery_tasks = set()
                self._ddp_recovery_tasks.add(task)
                task.add_done_callback(self._ddp_recovery_tasks.discard)
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            elif in_flight_fut is not None:
                # 斷線警報尚在發送中：待該次發送確認成功後再決定是否補發恢復通知，避免警報失敗卻誤發恢復
                task = asyncio.create_task(
                    self._send_deferred_ddp_recovery_notice(in_flight_fut, metric_sec, new_gen)
                )
                if self._ddp_recovery_tasks is None:
                    self._ddp_recovery_tasks = set()
                self._ddp_recovery_tasks.add(task)
                task.add_done_callback(self._ddp_recovery_tasks.discard)
            return
        if state == "disconnected":
            self._ddp_partial_failure_generation = int(getattr(self, "_ddp_partial_failure_generation", 0)) + 1
            if self._ddp_recovery_tasks:
                for rt in list(self._ddp_recovery_tasks):
                    if not rt.done():
                        rt.cancel()
                self._ddp_recovery_tasks.clear()
            gen = int(getattr(self, "_ddp_disconnect_generation", 0))
            self._ddp_disconnect_latest_reason = str(reason or "連線異常")
            self._ddp_disconnect_latest_retry_sec = float(metric_sec or 0.0)
            if float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) <= 0.0:
                self._ddp_disconnect_started_mono = time.monotonic()
            if float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0:
                return
            if getattr(self, "_ddp_disconnect_in_flight_gen", None) == gen:
                return
            cfg_ver_before = int(getattr(self, "_ddp_disconnect_grace_config_version", 0))
            grace_sec = await self._run_db(self._get_ddp_disconnect_grace_sec)
            if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
                return
            if (
                int(getattr(self, "_ddp_disconnect_grace_config_version", 0)) != cfg_ver_before
                and getattr(self, "_ddp_disconnect_grace_latest_sec", None) is not None
            ):
                grace_sec = int(self._ddp_disconnect_grace_latest_sec)
            started_mono = float(getattr(self, "_ddp_disconnect_started_mono", 0.0))
            elapsed = max(0.0, time.monotonic() - started_mono) if started_mono > 0.0 else 0.0
            remaining = float(grace_sec) - elapsed
            if remaining > 0.0:
                existing_task = self._ddp_disconnect_grace_task
                if (
                    existing_task is None
                    or existing_task.done()
                    or getattr(self, "_ddp_disconnect_grace_gen", None) != gen
                ):
                    self._cancel_ddp_disconnect_grace_task()
                    self._ddp_disconnect_grace_gen = gen
                    self._ddp_disconnect_grace_task = asyncio.create_task(
                        self._ddp_disconnect_grace_worker(gen, remaining)
                    )
                return
            await self._dispatch_ddp_disconnect_alert(gen)
            return
        pf_gen = int(getattr(self, "_ddp_partial_failure_generation", 0))
        rt_seq = int(getattr(getattr(self, "realtime", None), "_state_event_seq", 0))
        if not (await self._run_db(self.get_system_notify_config)):
            return
        if (
            int(getattr(self, "_ddp_partial_failure_generation", 0)) != pf_gen
            or int(getattr(getattr(self, "realtime", None), "_state_event_seq", 0)) != rt_seq
        ):
            return
        if state == "partial_failure":
            now = time.time()
            last_pf = float(getattr(self, "_last_ddp_partial_failure_notice_ts", 0.0))
            if (now - last_pf) < 300.0:
                return
            self._last_ddp_partial_failure_notice_ts = now
            failed_map = dict(getattr(self.realtime, "failed_subs", {}) or {})
            ready_cnt = int(getattr(self.realtime, "ready_sub_count", 0))
            desired_cnt = int(getattr(self.realtime, "desired_sub_count", 0))
            detail_lines = [
                f"• `{truncate_label(k, 48)}`：{truncate_label(v, 100)}"
                for k, v in list(failed_map.items())[:5]
            ]
            if len(failed_map) > 5:
                detail_lines.append(f"• …其餘 `{len(failed_map) - 5}` 項失敗")
            embed = discord.Embed(
                title="🚨 [系統警報] DDP 部分即時訂閱失敗",
                color=discord.Color.red(),
                description="部分 DDP 即時訂閱遭伺服器拒絕或多次重試仍失敗，該些公司／類型的即時推播可能受影響。",
            )
            embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
            embed.add_field(name="失敗數量", value=f"`{len(failed_map)}` 項", inline=True)
            if detail_lines:
                embed.add_field(name="失敗明細", value="\n".join(detail_lines), inline=False)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            await self._send_system_status_notice(embed)

    @staticmethod
    def _calc_ddp_sync_timeout_sec(desired_subs: int) -> float:
        """依 DDP 每分鐘 18 條訂閱限流推算批次完整同步的合理超時門檻（至少 300 秒）。"""
        desired = max(1, int(desired_subs))
        return max(300.0, math.ceil(desired / 18) * 60.0 + 180.0)


    def _cancel_ddp_disconnect_grace_task(self) -> None:
        task = self._ddp_disconnect_grace_task
        if task is not None and not task.done():
            task.cancel()
        self._ddp_disconnect_grace_task = None
        self._ddp_disconnect_grace_gen = None

    def reschedule_ddp_disconnect_grace_timer(self, grace_sec: int) -> bool:
        """寬限期設定即時變更時，遞增設定版本並重建待執行的寬限計時任務。"""
        clamped_sec = max(0, min(300, int(grace_sec)))
        self._ddp_disconnect_grace_config_version = (
            int(getattr(self, "_ddp_disconnect_grace_config_version", 0)) + 1
        )
        self._ddp_disconnect_grace_latest_sec = clamped_sec
        task = self._ddp_disconnect_grace_task
        gen = int(getattr(self, "_ddp_disconnect_generation", 0))
        if (
            task is None
            or task.done()
            or getattr(self, "_ddp_disconnect_grace_gen", None) != gen
            or float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) <= 0.0
            or float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0
        ):
            return False
        elapsed = max(0.0, time.monotonic() - float(self._ddp_disconnect_started_mono))
        remaining = max(0.0, float(clamped_sec) - elapsed)
        self._cancel_ddp_disconnect_grace_task()
        self._ddp_disconnect_grace_gen = gen
        self._ddp_disconnect_grace_task = asyncio.create_task(
            self._ddp_disconnect_grace_worker(gen, remaining)
        )
        return True

    def _is_ddp_recovery_valid(self, expected_gen: int) -> bool:
        return (
            int(getattr(self, "_ddp_disconnect_generation", 0)) == expected_gen
            and float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) <= 0.0
        )

    async def _send_ddp_recovery_notice(
        self,
        metric_sec: float,
        *,
        expected_gen: int | None = None,
    ) -> None:
        if not (await self._run_db(self.get_system_notify_config)):
            return
        if expected_gen is not None and not self._is_ddp_recovery_valid(expected_gen):
            return
        embed = discord.Embed(
            title="✅ [系統恢復] DDP 即時長連線已恢復",
            color=discord.Color.green(),
            description="已重新連線至 ACGN Stock，正在背景恢復即時訂閱並觸發斷線期間通知補回檢查。",
        )
        embed.add_field(name="斷線持續時間", value=f"`{_fmt_uptime(metric_sec)}`", inline=True)
        embed.add_field(name="目標訂閱數", value=f"`{len(self.realtime._desired_subs)}` 項", inline=True)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        if (
            expected_gen is not None
            and getattr(self._send_system_status_notice, "__func__", None)
            is ACGNStockBot._send_system_status_notice
        ):
            await self._send_system_status_notice(
                embed,
                ddp_recovery_expected_gen=expected_gen,
            )
        else:
            await self._send_system_status_notice(embed)

    async def _send_deferred_ddp_recovery_notice(
        self,
        in_flight_fut: asyncio.Future[bool],
        metric_sec: float,
        expected_gen: int,
    ) -> None:
        try:
            sent = bool(await in_flight_fut)
        except asyncio.CancelledError:
            return
        except Exception:
            return
        if not sent:
            return
        if (
            int(getattr(self, "_ddp_disconnect_generation", 0)) != expected_gen
            or float(getattr(self, "_ddp_disconnect_started_mono", 0.0)) > 0.0
        ):
            return
        try:
            await self._send_ddp_recovery_notice(metric_sec, expected_gen=expected_gen)
        except Exception as exc:
            log.warning("延後發送 DDP 恢復通知異常: %s", exc)

    async def _ddp_disconnect_grace_worker(self, gen: int, delay_sec: float) -> None:
        try:
            if delay_sec > 0.0:
                await asyncio.sleep(delay_sec)
        except asyncio.CancelledError:
            return
        finally:
            if self._ddp_disconnect_grace_task is asyncio.current_task():
                self._ddp_disconnect_grace_task = None
                self._ddp_disconnect_grace_gen = None
        if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
            return
        try:
            await self._dispatch_ddp_disconnect_alert(gen)
        except Exception as exc:
            log.warning("DDP 斷線寬限期告警任務異常: %s", exc)

    async def _dispatch_ddp_disconnect_alert(self, gen: int) -> None:
        if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
            return
        if not (await self._run_db(self.get_system_notify_config)):
            return
        # 若 await 讀取設定期間已恢復連線，直接放棄過期斷線回呼
        if int(getattr(self, "_ddp_disconnect_generation", 0)) != gen:
            return
        # 同一輪斷線期間僅於成功送出首報後鎖定，避免網站下線連續洗版；若首報發送失敗則以 60 秒退避重試
        if float(getattr(self, "_last_ddp_disconnect_notice_ts", 0.0)) > 0.0:
            return
        if getattr(self, "_ddp_disconnect_in_flight_gen", None) == gen:
            return
        now = time.time()
        last_retry_ts = float(getattr(self, "_last_ddp_disconnect_retry_ts", 0.0))
        if last_retry_ts > 0.0 and (now - last_retry_ts) < 60.0:
            return
        reason = getattr(self, "_ddp_disconnect_latest_reason", "連線異常")
        retry_sec = float(getattr(self, "_ddp_disconnect_latest_retry_sec", 0.0))
        short_reason = truncate_label(str(reason or "連線異常"), 200)
        embed = discord.Embed(
            title="⚠️ [系統警報] DDP 即時長連線中斷",
            color=discord.Color.orange(),
            description=(
                "與 ACGN Stock 伺服器的 WebSocket 即時連線已中斷，系統將自動重連並在恢復後補回遺漏通知"
                "（本次斷線期間不重複告警，恢復連線後將另行通知）。"
            ),
        )
        embed.add_field(name="斷線原因", value=f"`{short_reason}`", inline=False)
        embed.add_field(name="預計重連", value=f"約 `{int(round(retry_sec))}` 秒後重試", inline=True)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        send_fut: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._ddp_disconnect_in_flight_gen = gen
        self._ddp_disconnect_in_flight_future = send_fut
        sent = False
        try:
            sent = bool(await self._send_system_status_notice(embed))
        finally:
            if not send_fut.done():
                send_fut.set_result(sent)
            if getattr(self, "_ddp_disconnect_in_flight_gen", None) == gen:
                self._ddp_disconnect_in_flight_gen = None
                self._ddp_disconnect_in_flight_future = None
        # 僅於世代未變時寫回成功／重試狀態，防止已恢復前的舊回呼重新鎖定新世代
        if int(getattr(self, "_ddp_disconnect_generation", 0)) == gen:
            if sent:
                self._last_ddp_disconnect_notice_ts = time.time()
                self._last_ddp_disconnect_retry_ts = 0.0
            else:
                self._last_ddp_disconnect_retry_ts = time.time()

    async def _check_ddp_sync_watchdog(
        self,
        *,
        now_mono: float | None = None,
        now_wall: float | None = None,
    ) -> str:
        """監察 DDP 已連線後的 syncing／degraded 批次同步進度，逾時未達 synced 時主動告警並於完成後回報恢復。"""
        realtime = getattr(self, "realtime", None)
        mono = time.monotonic() if now_mono is None else float(now_mono)
        wall = time.time() if now_wall is None else float(now_wall)
        if not realtime or not bool(getattr(realtime, "is_connected", False)):
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "inactive"

        desired_cnt = int(getattr(realtime, "desired_sub_count", 0))
        ready_cnt = int(getattr(realtime, "ready_sub_count", 0))
        failed_cnt = int(getattr(realtime, "failed_sub_count", 0))
        resub_state = str(getattr(realtime, "resub_state", "idle"))
        is_synced = bool(getattr(realtime, "is_subscriptions_synced", False))

        if desired_cnt <= 0:
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "inactive"

        if is_synced:
            if getattr(self, "_ddp_sync_stalled_alerted", False):
                started_mono = float(getattr(self, "_ddp_sync_pending_since_mono", 0.0))
                elapsed = max(0.0, mono - started_mono) if started_mono > 0.0 else 0.0
                if await self._run_db(self.get_system_notify_config):
                    embed = discord.Embed(
                        title="✅ [系統恢復] DDP 批次即時訂閱已完成同步",
                        color=discord.Color.green(),
                        description="所有背景批次即時訂閱均已就緒，推播監控恢復完整覆蓋。",
                    )
                    embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
                    embed.add_field(name="同步耗時", value=f"`{_fmt_uptime(elapsed)}`", inline=True)
                    _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
                    sent = await self._send_system_status_notice(embed)
                    if not sent:
                        return "recovery_notify_failed"
                log.info("DDP 批次訂閱已完成完整同步（%d/%d，耗時 %.0fs）", ready_cnt, desired_cnt, elapsed)
                self._ddp_sync_pending_since_mono = 0.0
                self._ddp_sync_stalled_alerted = False
                self._last_ddp_sync_stalled_notice_ts = 0.0
                self._last_ddp_sync_stalled_log_ts = 0.0
                return "recovered"
            self._ddp_sync_pending_since_mono = 0.0
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return "synced"

        # 僅監察仍在進行中或暫時降級的同步狀態；partial_failure 已有專屬失敗警報，idle 則非同步中
        if resub_state not in ("syncing", "degraded"):
            self._ddp_sync_pending_since_mono = 0.0
            self._ddp_sync_stalled_alerted = False
            self._last_ddp_sync_stalled_notice_ts = 0.0
            self._last_ddp_sync_stalled_log_ts = 0.0
            return f"ignored:{resub_state}"

        started_mono = float(getattr(self, "_ddp_sync_pending_since_mono", 0.0))
        if started_mono <= 0.0:
            self._ddp_sync_pending_since_mono = mono
            return "pending"

        elapsed = max(0.0, mono - started_mono)
        timeout_sec = self._calc_ddp_sync_timeout_sec(desired_cnt)
        if elapsed < timeout_sec:
            return "pending"

        # Discord 通知節流與無通知時的日誌節流各自獨立，避免關閉通知期間的日誌阻擋重新開啟後的首次告警
        if await self._run_db(self.get_system_notify_config):
            last_notice = float(getattr(self, "_last_ddp_sync_stalled_notice_ts", 0.0))
            if last_notice > 0.0 and (wall - last_notice) < 600.0:
                return "stalled_throttled"
            embed = discord.Embed(
                title="⚠️ [系統警報] DDP 批次即時訂閱同步超時",
                color=discord.Color.orange(),
                description=(
                    "DDP 連線正常，但背景批次訂閱在預期時間內尚未全部就緒，"
                    "部分公司的即時推播可能暫時延遲。系統仍會持續重試並於完成後通知。"
                ),
            )
            embed.add_field(name="訂閱就緒進度", value=f"`{ready_cnt}/{desired_cnt}` 項", inline=True)
            embed.add_field(name="失敗數量", value=f"`{failed_cnt}` 項", inline=True)
            embed.add_field(name="同步狀態", value=f"`{resub_state}`", inline=True)
            embed.add_field(name="已等待時間", value=f"`{_fmt_uptime(elapsed)}`", inline=True)
            _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
            sent = await self._send_system_status_notice(embed)
            if not sent:
                log.warning(
                    "DDP 批次訂閱同步超時通知發送失敗，將於下輪排程重試（就緒 %d/%d，狀態=%s）",
                    ready_cnt,
                    desired_cnt,
                    resub_state,
                )
                return "stalled_notify_failed"
            self._ddp_sync_stalled_alerted = True
            self._last_ddp_sync_stalled_notice_ts = wall
            log.warning(
                "DDP 批次訂閱同步超時：已持續 %.0fs（門檻 %.0fs），就緒 %d/%d（失敗 %d，狀態=%s）",
                elapsed,
                timeout_sec,
                ready_cnt,
                desired_cnt,
                failed_cnt,
                resub_state,
            )
            return "stalled_alerted"

        # 系統通知未啟用：僅寫入獨立節流後的 warning 日誌，不影響日後開啟通知時的首次告警
        last_log = float(getattr(self, "_last_ddp_sync_stalled_log_ts", 0.0))
        if last_log > 0.0 and (wall - last_log) < 600.0:
            return "stalled_throttled"
        self._last_ddp_sync_stalled_log_ts = wall
        log.warning(
            "DDP 批次訂閱同步超時（系統通知未啟用）：已持續 %.0fs（門檻 %.0fs），就緒 %d/%d（失敗 %d，狀態=%s）",
            elapsed,
            timeout_sec,
            ready_cnt,
            desired_cnt,
            failed_cnt,
            resub_state,
        )
        return "stalled_logged"

    async def _on_rate_limited(
        self,
        source: str,
        target: str,
        reason: str,
        retry_sec: float,
    ) -> None:
        if not (await self._run_db(self.get_system_notify_config)):
            return
        now = time.time()
        rl_key = f"{source}:{target}"
        # 同一來源＋目標 120 秒內僅發一次，避免多條訂閱同時被限流造成洗版
        self._last_rate_limit_notice_ts = {
            k: v for k, v in self._last_rate_limit_notice_ts.items() if (now - v) < 300.0
        }
        if (now - self._last_rate_limit_notice_ts.get(rl_key, 0.0)) < 120.0:
            return
        self._last_rate_limit_notice_ts[rl_key] = now

        src_label = "DDP 常駐長連線訂閱" if source == "ddp_realtime" else "DDP 即時查詢"
        action_txt = (
            f"已自動排定約 `{int(round(retry_sec))}` 秒後重試補訂"
            if retry_sec > 0
            else "本次查詢暫時受限，建議稍候數秒再試"
        )
        embed = discord.Embed(
            title="🚦 [系統警報] 觸發伺服器限流（Rate Limit）",
            color=discord.Color.gold(),
            description="ACGN Stock 伺服器暫時拒絕訂閱請求（每分鐘上限保護），系統已自動節流處理。",
        )
        embed.add_field(name="觸發來源", value=src_label, inline=True)
        embed.add_field(name="目標項目", value=f"`{truncate_label(target, 80)}`", inline=True)
        embed.add_field(name="伺服器回應", value=f"`{truncate_label(reason, 180)}`", inline=False)
        embed.add_field(name="自動處置", value=action_txt, inline=False)
        _set_timed_footer(embed, "ACGN Stock Bot 系統監控")
        await self._send_system_status_notice(embed)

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
        """將單一新上市公司立即寫入記憶體與 SQLite 選單快取，讓 /stock 下拉選單秒現。"""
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

    # ---------- 背景任務 0C：依官方賽季起訖時間自動排程換季清理與博物館 sites.ts 更新偵測 ----------
    def _load_verified_museum_round_keys(self) -> set[str] | None:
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

    def _save_verified_museum_round_keys(self, keys: list[str] | set[str]) -> None:
        """持久化已通過資料驗證的博物館賽季基準鍵清單（去重並穩定排序）。"""
        cleaned = sorted({str(x).strip() for x in keys if str(x).strip()})
        self.store.set_meta("museum_verified_rounds_json", json.dumps(cleaned, ensure_ascii=False))

    def _load_silent_museum_baseline_keys(self) -> set[str]:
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

    def _save_silent_museum_baseline_keys(self, keys: list[str] | set[str]) -> None:
        """持久化初始化需靜默補齊基準的賽季鍵清單；清空時寫回空字串。"""
        cleaned = sorted({str(x).strip() for x in keys if str(x).strip()})
        self.store.set_meta(
            "museum_silent_baseline_rounds_json",
            json.dumps(cleaned, ensure_ascii=False) if cleaned else "",
        )

    def _load_pending_museum_announcements(self) -> list[dict]:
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

    def _save_pending_museum_announcements(self, queue: list[dict]) -> None:
        """持久化待發送博物館公告佇列（依 round 去重，空佇列則清除 meta）。"""
        self.store.set_meta("museum_pending_announce_json", self._serialize_pending_museum_announcements(queue))

    def _complete_announced_museum_round(self, announced_key: str, remaining_queue: list[dict]) -> None:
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
        self,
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

            embeds = build_museum_top3_embeds(
                latest,
                companies,
                sort_key="totalValue",
                title_prefix="[自動更新] ",
                user_map=user_map,
            )
            view = MuseumTop3View(latest, companies, active_tab="totalValue", user_map=user_map)
            await channel.send(
                content=(
                    f"📢 [博物館自動更新] 偵測到歷史博物館已新增 **{latest.get('title') or round_key}**"
                    f"（`{round_key}`），已更新賽季清單與最新一期歷史前 3 名{mention_suffix}"
                ),
                embeds=embeds,
                view=view,
                allowed_mentions=discord.AllowedMentions(users=True),
            )
            sent_any = True
            await self._run_db(self._complete_announced_museum_round, round_key, queue[idx + 1 :])

        return sent_any

    async def _check_and_run_museum_refresh(self, *, force: bool = False) -> bool:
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
            min_wait = 540.0 if pending_round_key else max(60.0, MUSEUM_SITES_CHECK_HOURS * 3600.0 - 60.0)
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
        if MUSEUM_PREFETCH_ENABLED:
            self.start_museum_prefetch(initial_delay=5.0)

        if announce_rounds:
            await self._run_db(self.store.set_meta, "museum_last_announce_try_ts", str(int(now)))
            try:
                await self._flush_pending_museum_announcement(prefetched=prefetched)
            except Exception as ann_exc:
                log.warning("發送歷史博物館自動更新公告失敗，已保留 outbox 將於 10 分鐘後重試: %s", ann_exc)
        return True

    def _compute_next_round_wake(self, end_sec: int | None, now_ts: float | None = None) -> tuple[float, str]:
        """依據伺服器記錄的賽季結束時間與博物館 sites.ts 檢查週期，計算下一次精準喚醒時間點。"""
        now = time.time() if now_ts is None else now_ts
        candidates: list[tuple[float, str]] = []

        pending_round_key = (self.store.get_meta("museum_pending_round_key") or "").strip()
        pending_announce = (self.store.get_meta("museum_pending_announce_json") or "").strip()
        if pending_round_key:
            candidates.append((now + 600.0, "歷史博物館新賽季部署重試"))
        elif pending_announce:
            candidates.append((now + 600.0, "歷史博物館公告補發重試"))
        else:
            check_interval = float(MUSEUM_SITES_CHECK_HOURS * 3600)
            raw_last = (self.store.get_meta("museum_last_sites_check_ts") or "").strip()
            next_sites_check = now + check_interval
            if raw_last:
                try:
                    last_ts = float(raw_last)
                    next_sites_check = max(now + 600.0, last_ts + check_interval)
                except ValueError:
                    pass
            candidates.append((next_sites_check, "歷史博物館 sites.ts 更新檢查"))

        if self.store.list_pending_new_round_unsub_notices():
            candidates.append((now + 300.0, "換季訂閱解除通知補發"))

        if end_sec:
            rollover_ts = float(end_sec) + 15.0
            if rollover_ts > now:
                candidates.append((rollover_ts, "新賽季切換偵測"))
            else:
                # 已過官方結束時間但新賽季尚未建立，改為每 2 分鐘重試直到換季完成
                candidates.append((now + 120.0, "等待官方新賽季建立"))
        else:
            candidates.append((now + 6 * 3600.0, "補查官方賽季時間"))

        return min(candidates, key=lambda item: item[0])

    async def _establish_post_round_baseline_backup(
        self,
        *,
        old_round_id: str,
        new_round_id: str,
        max_attempts: int = 3,
        retry_delay_sec: float = 5.0,
    ) -> bool:
        """換季清理完成後立即建立新賽季基準快照；含有限重試，異常或全失敗時驗證清除／降級鎖定並誠實告警。"""
        attempts = max(1, int(max_attempts))
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                post_info = await self.run_db_backup(prefix="daily", sync_gcs_in_background=True)
                prune_skipped = post_info.get("prune_skipped_reason")
                if prune_skipped:
                    log.warning(
                        "換季清理後備份檔已建立（%s），但異常檢查未通過（%s），未更新新賽季健康基準",
                        post_info["filename"],
                        prune_skipped,
                    )
                    file_cleared, db_invalidated = await asyncio.to_thread(
                        self.store.invalidate_backup_round_reset,
                        self.store.backup_dir,
                    )
                    await self._record_backup_health(
                        ok=False,
                        detail=f"換季後基準快照觸發異常偵測 ({old_round_id} -> {new_round_id}): {prune_skipped}",
                        scope="local",
                    )
                    if not file_cleared and not db_invalidated:
                        crit_embed = discord.Embed(
                            title="🚨 [系統警報] 換季後基準快照異常且 fail-closed 標記清除失敗",
                            color=discord.Color.red(),
                            description="換季後備份觸發異常偵測未建立新基準，且無法刪除 `.backup_round_reset.json` 或寫入 SQLite 失效鍵，請立即人工處理。",
                        )
                        crit_embed.add_field(name="異常原因", value=f"`{str(prune_skipped)[:250]}`", inline=False)
                        _set_timed_footer(crit_embed, "ACGN Stock Bot 資料庫防護")
                        await self._notify_owners_dm(crit_embed)
                    return False
                log.info(
                    "換季清理後已建立新賽季基準快照：%s (%.1f KB)",
                    post_info["filename"],
                    float(post_info["size_bytes"]) / 1024.0,
                )
                return True
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    log.warning(
                        "換季清理後建立新賽季基準快照失敗（第 %d/%d 次），%.1f 秒後重試: %s",
                        attempt + 1,
                        attempts,
                        float(retry_delay_sec),
                        exc,
                    )
                    if retry_delay_sec > 0:
                        await asyncio.sleep(float(retry_delay_sec))

        err_txt = str(last_exc or "unknown error")
        file_cleared, db_invalidated = await asyncio.to_thread(
            self.store.invalidate_backup_round_reset,
            self.store.backup_dir,
        )
        await self._record_backup_health(
            ok=False,
            detail=f"換季後基準快照建立連續失敗 ({old_round_id} -> {new_round_id}): {err_txt}",
            scope="local",
        )
        if file_cleared:
            log.warning(
                "換季清理後建立新賽季基準快照連續失敗 %d 次（%s -> %s），已清除換季標記改採 fail-closed 保護: %s",
                attempts,
                old_round_id,
                new_round_id,
                err_txt,
            )
            alert_title = "⚠️ [系統警報] 換季後基準快照建立失敗（已採 fail-closed 保護）"
            alert_color = discord.Color.orange()
            alert_desc = (
                f"換季清理（`{old_round_id}` → `{new_round_id}`）已完成，但連續 `{attempts}` 次建立新賽季基準快照皆失敗。\n"
                "為避免後續新賽季資料流失逃過異常偵測，系統已清除 `.backup_round_reset.json` 標記（fail-closed），請檢查磁碟／SQLite 狀態並手動執行 `/db_backup`。"
            )
        elif db_invalidated:
            log.error(
                "換季清理後基準快照連續失敗 %d 次（%s -> %s），且無法刪除 .backup_round_reset.json；已改由 SQLite 失效鍵啟用降級 fail-closed 保護: %s",
                attempts,
                old_round_id,
                new_round_id,
                err_txt,
            )
            alert_title = "🚨 [系統警報] 換季後基準快照失敗且標記檔無法刪除（已降級鎖定）"
            alert_color = discord.Color.red()
            alert_desc = (
                f"換季清理（`{old_round_id}` → `{new_round_id}`）已完成，但連續 `{attempts}` 次建立新賽季基準快照皆失敗，且無法刪除 `.backup_round_reset.json` 標記檔。\n"
                "系統已改由 SQLite 失效鍵啟用降級 fail-closed 保護，請人工檢查備份目錄權限並移除標記檔後執行 `/db_backup`。"
            )
        else:
            log.error(
                "換季清理後基準快照連續失敗 %d 次（%s -> %s），且無法刪除 .backup_round_reset.json 或寫入 SQLite 失效鍵，fail-closed 未能成功建立: %s",
                attempts,
                old_round_id,
                new_round_id,
                err_txt,
            )
            alert_title = "🚨 [系統警報] 換季後基準快照失敗且 fail-closed 未能成功建立"
            alert_color = discord.Color.red()
            alert_desc = (
                f"換季清理（`{old_round_id}` → `{new_round_id}`）已完成，但連續 `{attempts}` 次建立新賽季基準快照皆失敗，且 `.backup_round_reset.json` 無法刪除、SQLite 降級鎖定亦寫入失敗（fail-closed 未能成功建立）。\n"
                "請立即人工檢查磁碟與資料庫狀態，並手動移除殘留標記檔。"
            )
        fail_embed = discord.Embed(
            title=alert_title,
            color=alert_color,
            description=alert_desc,
        )
        fail_embed.add_field(name="最近錯誤", value=f"`{err_txt[:250]}`", inline=False)
        _set_timed_footer(fail_embed, "ACGN Stock Bot 資料庫防護")
        await self._notify_owners_dm(fail_embed)
        return False

    async def _sync_round_state_once(self) -> tuple[int | None, int | None]:
        """向官方伺服器查詢一次當前賽季，同步起訖時間、檢查博物館 sites.ts 更新與換季自動清理。"""
        # 1) 檢查博物館 sites.ts 是否有新賽季上線，以及補發未完成的換季訂閱解除通知
        try:
            await self._check_and_run_museum_refresh()
        except Exception as m_exc:
            log.warning("博物館自動更新排程執行失敗: %s", m_exc)
        try:
            await self._flush_pending_new_round_unsub_notices()
        except Exception as u_exc:
            log.warning("補發換季訂閱解除通知失敗: %s", u_exc)

        # 2) 向官方查詢當前賽季紀錄（含 beginDate / endDate）
        round_doc = await self.api.get_current_round(use_cache=False)
        if not round_doc or not round_doc.get("_id"):
            return None, None

        new_round_id = str(round_doc["_id"])
        saved_round_id = await self._run_db(self.store.get_meta, "current_round_id")
        begin_sec = _ejson_unix_sec(round_doc.get("beginDate"))
        end_sec = _ejson_unix_sec(round_doc.get("endDate"))

        if begin_sec:
            await self._run_db(self.store.set_meta, "round_begin_ts", str(begin_sec))
        if end_sec:
            await self._run_db(self.store.set_meta, "round_end_ts", str(end_sec))

        # 首次啟動僅記錄當前賽季 ID
        if not saved_round_id:
            await self._run_db(self.store.set_meta, "current_round_id", new_round_id)
            log.info("首次記錄當前賽季 ID：%s（結束 %s）", new_round_id, end_sec)
            return begin_sec, end_sec

        if new_round_id == saved_round_id:
            return begin_sec, end_sec

        period_txt = (
            f"<t:{begin_sec}:d> <t:{begin_sec}:T> ～ <t:{end_sec}:d> <t:{end_sec}:T>"
            if (begin_sec and end_sec)
            else "已開始"
        )

        # 換賽季清理前先建立一份 pre_round 熱備份（失敗重試一次；GCS 改背景同步避免卡住換季流程）
        pre_err: Exception | None = None
        for attempt in range(2):
            try:
                pre_info = await self.run_db_backup(prefix="pre_round", sync_gcs_in_background=True)
                log.info("換賽季清理前已建立熱備份：%s (%.1f KB)", pre_info["filename"], float(pre_info["size_bytes"]) / 1024.0)
                pre_err = None
                break
            except Exception as bk_exc:
                pre_err = bk_exc
                if attempt == 0:
                    await asyncio.sleep(1.0)
        if pre_err is not None:
            log.warning("換賽季前建立熱備份連續失敗（不阻斷換季清理）: %s", pre_err)
            pre_alert = discord.Embed(
                title="⚠️ [系統警報] 換賽季前熱備份失敗",
                color=discord.Color.orange(),
                description="系統嘗試建立 `pre_round` 熱備份兩次皆失敗，已繼續執行換季清理，請儘速檢查資料庫狀態。",
            )
            pre_alert.add_field(name="錯誤訊息", value=f"`{str(pre_err)[:250]}`", inline=False)
            _set_timed_footer(pre_alert, "ACGN Stock Bot 資料庫防護")
            await self._notify_owners_dm(pre_alert)

        # 偵測到新賽季：清理非保留資料（同交易持久化通知 outbox）並更新賽季紀錄
        stats = await self._run_db(
            self.store.cleanup_for_new_round,
            saved_round_id,
            new_round_id,
            period_txt,
        )
        await self._run_db(self.store.set_meta, "current_round_id", new_round_id)
        if not stats.get("round_reset_marker_written", True):
            log.warning("換季備份基準標記寫入失敗，後續備份輪替可能因賽季表歸零暫停，請人工確認備份目錄權限。")
            rr_alert = discord.Embed(
                title="⚠️ [系統警報] 換季備份基準標記寫入失敗",
                color=discord.Color.orange(),
                description="新賽季資料清理已完成，但無法寫入 `.backup_round_reset.json` 標記，下一次備份可能誤觸發保護鎖並暫停舊備份輪替，請檢查磁碟空間或權限。",
            )
            _set_timed_footer(rr_alert, "ACGN Stock Bot 資料庫防護")
            await self._notify_owners_dm(rr_alert)
        else:
            # 換季清理完成後立即建立新賽季基準快照（含有限重試；全失敗時清除換季標記改採 fail-closed 並告警）
            await self._establish_post_round_baseline_backup(
                old_round_id=saved_round_id,
                new_round_id=new_round_id,
            )
        self.company_catalog = []
        self._settled_foundation_ids.clear()
        if await self._run_db(self._save_json_meta, "cache_company_catalog", []):
            self._persisted_company_catalog = []
        else:
            self._persisted_company_catalog = None
        self.api._cache.clear()
        await self.sync_realtime_watchers()
        affected_channels: dict[int, dict[int, dict[str, int]]] = stats.get("affected_channels") or {}
        stats_summary = {k: v for k, v in stats.items() if k != "affected_channels"}
        stats_summary["affected_channel_count"] = len(affected_channels)
        log.info(
            "偵測到新賽季 (%s -> %s)，已完成自動清理：%s",
            saved_round_id,
            new_round_id,
            stats_summary,
        )

        embed = discord.Embed(
            title="🔄 新賽季開始 — 已自動清理舊賽季資料",
            description=(
                f"偵測到賽季切換：`{saved_round_id}` → **`{new_round_id}`**\n"
                f"賽季時間：{period_txt}\n"
                f"博物館自動更新：每 `{MUSEUM_SITES_CHECK_HOURS}` 小時監看 `sites.ts`，新賽季上線後自動更新"
            ),
            color=discord.Color.green(),
        )
        embed.add_field(
            name="已自動清理項目",
            value=(
                f"• 定時推播訂閱：`{stats['deleted_scheduled']}` 筆\n"
                f"• 股價變動通知：`{stats['deleted_price_alerts']}` 筆\n"
                f"• 指定價位通知：`{stats['deleted_target_alerts']}` 筆\n"
                f"• 新買賣單追蹤：`{stats.get('deleted_order_alerts', 0)}` 筆\n"
                f"• 即時成交追蹤：`{stats.get('deleted_trade_alerts', 0)}` 筆\n"
                f"• VIP 監察通知：`{stats.get('deleted_vip_alerts', 0)}` 筆（並清空舊賽季 VIP 快照）\n"
                f"• 新創投資追蹤：`{stats.get('deleted_foundation_invest_alerts', 0)}` 筆\n"
                f"• 一般玩家名冊：`{stats['deleted_users']}` 筆（並重置舊排行榜名次）"
            ),
            inline=False,
        )
        embed.add_field(
            name="已完整保留項目",
            value=(
                f"• 帳號綁定（`/bind`）：`{stats['kept_bindings']}` 筆\n"
                f"• 已釘選／具自訂別稱／已綁定玩家名冊：`{stats['kept_users']}` 筆"
            ),
            inline=False,
        )
        _set_timed_footer(embed, "請於新賽季公司上市後重新訂閱所需通知。")

        if await self._run_db(self.get_system_notify_config):
            try:
                await self._send_system_status_notice(embed)
            except Exception as sys_exc:
                log.warning("發送換賽季系統公告失敗: %s", sys_exc)
        else:
            log.info("未開啟系統監控通知頻道，略過發送換賽季系統公告")

        await self._flush_pending_new_round_unsub_notices()
        return begin_sec, end_sec

    async def _flush_pending_new_round_unsub_notices(self) -> None:
        """從持久化 outbox 逐頻道補發／發送換季訂閱解除通知，並依字數與提及上限自動分批。"""
        flush_lock = getattr(self, "_new_round_unsub_flush_lock", None)
        if flush_lock is None:
            flush_lock = asyncio.Lock()
            self._new_round_unsub_flush_lock = flush_lock

        async with flush_lock:
            pending_outboxes = await self._run_db(self.store.list_pending_new_round_unsub_notices)
            if not pending_outboxes:
                return

            kind_labels = (
                ("scheduled", "定時推播訂閱"),
                ("price", "股價變動通知"),
                ("target", "指定價位通知"),
                ("order", "新買賣單追蹤"),
                ("trade", "即時成交追蹤"),
                ("vip", "VIP 監察通知"),
                ("foundation_invest", "新創投資追蹤"),
            )
            base_title = "🔔 新賽季開始 — 舊賽季訂閱已自動解除"
            total_rounds = len(pending_outboxes)

            for r_idx, outbox in enumerate(pending_outboxes):
                old_round_id = str(outbox.get("old_round_id") or "").strip()
                new_round_id = str(outbox.get("new_round_id") or "").strip()
                period_txt = str(outbox.get("period_txt") or "").strip() or "已開始"
                raw_channels = outbox.get("channels") or {}
                if not new_round_id or not isinstance(raw_channels, dict):
                    continue

                base_event_key = f"new_round_unsub:{new_round_id}"
                channel_items: list[tuple[int, dict[str, Any]]] = []
                for ch_key, ch_entry in raw_channels.items():
                    try:
                        ch_id = int(ch_key)
                    except (TypeError, ValueError):
                        continue
                    if ch_id > 0 and isinstance(ch_entry, dict):
                        channel_items.append((ch_id, ch_entry))
                channel_items.sort(key=lambda item: item[0])
                total_channels = len(channel_items)

                for idx, (ch_id, ch_entry) in enumerate(channel_items):
                    target_user_ids = sorted(
                        {int(uid) for uid in (ch_entry.get("user_ids") or []) if int(uid or 0) > 0}
                    )
                    raw_counts = ch_entry.get("counts") or {}
                    channel_counts = {
                        str(k): int(v or 0)
                        for k, v in raw_counts.items()
                        if int(v or 0) > 0
                    }
                    total_cleared = sum(channel_counts.values())
                    if not target_user_ids and total_cleared <= 0:
                        await self._run_db(self.store.mark_new_round_unsub_channel_handled, new_round_id, ch_id)
                        continue

                    cleared_lines = [
                        f"• {label}：`{channel_counts[kind]}` 筆"
                        for kind, label in kind_labels
                        if channel_counts.get(kind, 0) > 0
                    ]

                    if target_user_ids:
                        batches = chunk_mention_user_ids(
                            target_user_ids,
                            title=base_title,
                            max_content_len=2000,
                            max_users_per_batch=80,
                        )
                        if len(batches) > 1:
                            batches = chunk_mention_user_ids(
                                target_user_ids,
                                title=f"{base_title}（第 999/999 批）",
                                max_content_len=2000,
                                max_users_per_batch=80,
                            )
                        summary_line = (
                            f"本頻道共 `{len(target_user_ids)}` 位使用者的 `{total_cleared}` 筆舊賽季訂閱已隨換季自動解除。"
                        )
                    else:
                        batches = [[]]
                        summary_line = f"本頻道共 `{total_cleared}` 筆舊賽季訂閱已隨換季自動解除。"

                    total_batches = len(batches)
                    channel_handled = True

                    for b_idx, batch_uids in enumerate(batches):
                        batch_title = (
                            base_title
                            if total_batches == 1
                            else f"{base_title}（第 {b_idx + 1}/{total_batches} 批）"
                        )
                        batch_event_key = (
                            base_event_key
                            if total_batches == 1
                            else f"{base_event_key}:b{b_idx + 1}"
                        )
                        embed = discord.Embed(
                            title=batch_title,
                            description=(
                                f"偵測到賽季切換：`{old_round_id}` → **`{new_round_id}`**\n"
                                f"賽季時間：{period_txt}\n"
                                f"{summary_line}"
                            ),
                            color=discord.Color.blue(),
                        )
                        embed.add_field(
                            name="本頻道已解除項目",
                            value="\n".join(cleared_lines) or "• 舊賽季公司／新創訂閱已清空",
                            inline=False,
                        )
                        embed.add_field(
                            name="已自動保留項目（無需重新設定）",
                            value=(
                                "• 帳號綁定（`/bind`）與已釘選／自訂別稱玩家名冊\n"
                                "• 新創開辦通知（`/sub_foundation`）與市場事件通知（`/sub_market_events`）"
                            ),
                            inline=False,
                        )
                        _set_timed_footer(
                            embed,
                            "新賽季公司上市後，歡迎使用 /sub、/sub_price、/sub_target 等指令重新訂閱。",
                        )

                        mentions = format_mentions(batch_uids) if batch_uids else None
                        try:
                            _, send_status = await self._deliver_to_channel(
                                batch_event_key,
                                ch_id,
                                content=_build_push_content(embed, mentions),
                                embed=embed,
                                allowed_mentions=discord.AllowedMentions(users=bool(batch_uids)),
                                recipient_user_ids=batch_uids if batch_uids else None,
                                skip_subscription_recheck=True,
                            )
                            if send_status == "permanent":
                                log.warning("換季訂閱解除通知頻道 %s 無法存取（已刪除或無權限）", ch_id)
                                break
                            if send_status != "ok":
                                channel_handled = False
                                log.warning(
                                    "換季訂閱解除通知至頻道 %s（賽季 %s 第 %d/%d 批）暫時未送達 (%s)，保留 outbox 待補發",
                                    ch_id,
                                    new_round_id,
                                    b_idx + 1,
                                    total_batches,
                                    send_status,
                                )
                        except Exception as exc:
                            channel_handled = False
                            log.warning(
                                "發送換季訂閱解除通知至頻道 %s（賽季 %s 第 %d/%d 批）失敗，保留 outbox 待重試: %s",
                                ch_id,
                                new_round_id,
                                b_idx + 1,
                                total_batches,
                                exc,
                            )
                            break

                        if b_idx + 1 < total_batches:
                            await asyncio.sleep(0.3)

                    if channel_handled:
                        await self._run_db(
                            self.store.mark_new_round_unsub_channel_handled,
                            new_round_id,
                            ch_id,
                        )

                    if idx + 1 < total_channels or r_idx + 1 < total_rounds:
                        await asyncio.sleep(0.3)

    async def _run_round_scheduler(self) -> None:
        """依官方伺服器記錄的賽季起訖時間自動排程喚醒，平時零額外輪詢。"""
        await self.wait_until_ready()
        while not self.is_closed():
            try:
                _begin_sec, end_sec = await self._sync_round_state_once()
                wake_ts, label = await self._run_db(self._compute_next_round_wake, end_sec)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("賽季自動排程同步失敗，5 分鐘後重試: %s", exc)
                wake_ts = time.time() + 300.0
                label = "連線重試"

            self._round_next_wake_ts = wake_ts
            self._round_next_event_label = label
            log.info("新賽季自動排程已就緒：下次喚醒=%s（%s）", _format_utc8_ts(wake_ts), label)

            try:
                while not self.is_closed():
                    remaining = wake_ts - time.time()
                    if remaining <= 0:
                        break
                    # 每小時分片休眠，避免超長 sleep 受系統時間調整影響並保持可即時取消
                    await asyncio.sleep(min(remaining, 3600.0))
            except asyncio.CancelledError:
                raise

    # ---------- 背景任務 1：定時推播（同頻道合併卡片並 @所有到期訂閱者） ----------
    def _get_meta_json_lock(self) -> threading.Lock:
        lock = getattr(self, "_meta_json_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._meta_json_lock = lock
        return lock

    def get_bind_user_lock(self, discord_user_id: int) -> asyncio.Lock:
        """取得指定 Discord 使用者專屬的綁定流程鎖，協調新 /bind 建立與舊驗證提交。"""
        uid = int(discord_user_id)
        lock = self._bind_user_locks.get(uid)
        if lock is None:
            if len(self._bind_user_locks) > 1000:
                for k, lk in list(self._bind_user_locks.items()):
                    if not lk.locked() and k not in self._pending_binds:
                        self._bind_user_locks.pop(k, None)
            lock = asyncio.Lock()
            self._bind_user_locks[uid] = lock
        return lock

    async def _run_db(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """將同步 SQLite 操作移至背景執行緒執行，避免資料庫鎖等待阻塞 asyncio 事件迴圈。"""
        return await asyncio.to_thread(fn, *args, **kwargs)

    async def _retry_pending_deliveries(self) -> None:
        """從 SQLite 持久化送達佇列定期補發所有到期（next_retry_at <= now）的失敗通知，並每 6 小時清理超過 7 天的舊送達與掛單配對紀錄。"""
        try:
            now_ts = time.time()
            if (now_ts - self._last_delivery_prune_ts) >= 6 * 3600:
                self._last_delivery_prune_ts = now_ts
                try:
                    pruned = await self._run_db(self.store.prune_old_notification_deliveries, max_age_sec=7 * 86400)
                    if pruned > 0:
                        log.info("定期清理完成：已清除 %d 筆超過 7 天之舊通知送達／掛單配對紀錄", pruned)
                except Exception as prune_exc:
                    log.warning("定期清理舊通知與掛單配對紀錄失敗: %s", prune_exc)
                try:
                    await self.storyteller.prune_persisted_state()
                except Exception as ai_prune_exc:
                    log.warning("定期清理過期 AI 說書人冷卻紀錄失敗: %s", ai_prune_exc)
            await self._run_db(self.store.recover_expired_sending_deliveries)
            await self._run_db(self.store.expire_stale_pending_deliveries, max_age_sec=CATCHUP_MAX_AGE_SEC)
            due_rows = await self._run_db(
                self.store.list_due_pending_deliveries,
                max_age_sec=CATCHUP_MAX_AGE_SEC,
                limit=20,
            )
            if not due_rows:
                return
            for row in due_rows:
                ev_key = str(row["event_key"])
                ch_id = int(row["channel_id"])
                lock_key = f"{ev_key}#{ch_id}"
                if ev_key in self._in_flight_events or lock_key in self._in_flight_events:
                    continue
                async with self._get_delivery_lock(lock_key):
                    # 進鎖後原子認領 pending -> sending（附租約），並依最新訂閱表複查有效收件人
                    claimed = await self._run_db(self.store.claim_pending_delivery, ev_key, ch_id, lease_sec=60.0)
                    if not claimed:
                        continue
                    raw_payload = str(claimed.get("payload_json") or "")
                    if not raw_payload:
                        await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "dead_letter")
                        log.warning("通知 %s（頻道 %s）缺少持久化 payload，已轉為 dead_letter", ev_key, ch_id)
                        continue
                    try:
                        data = json.loads(raw_payload)
                        embed_dict = data.get("embed")
                        if not isinstance(embed_dict, dict):
                            raise ValueError("missing embed dict")
                        embed = discord.Embed.from_dict(embed_dict)
                        content = data.get("content")
                    except Exception as parse_exc:
                        await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "dead_letter")
                        log.warning("通知 %s（頻道 %s）payload 解析失敗，已轉為 dead_letter: %s", ev_key, ch_id, parse_exc)
                        continue

                    active_recips_for_send: list[int] | None = None
                    base_content_for_send: str | None = (
                        data.get("content_without_mentions")
                        if isinstance(data.get("content_without_mentions"), str)
                        else None
                    )
                    try:
                        recips = data.get("recipient_user_ids")
                        if isinstance(recips, list):
                            norm_recips = [int(x) for x in recips if str(x).isdigit()]
                            mem_bl = getattr(self, "blacklisted_user_ids", set())
                            db_bl = await self._run_db(self.store.list_blacklisted_user_ids)
                            all_bl = mem_bl | db_bl
                            if bool(data.get("skip_subscription_recheck")):
                                active_recips = [u for u in norm_recips if u not in all_bl]
                            else:
                                active_list = await self._run_db(
                                    self.store.filter_active_recipients_for_event,
                                    ev_key,
                                    ch_id,
                                    norm_recips,
                                )
                                active_recips = [u for u in active_list if u not in all_bl]
                            if not active_recips:
                                await self._run_db(self.store.delete_pending_delivery, ev_key, ch_id)
                                continue
                            active_recips_for_send = active_recips
                            if active_recips != norm_recips:
                                mention_str = format_mentions(active_recips)
                                if base_content_for_send is not None:
                                    content = f"{base_content_for_send} {mention_str}".strip() if base_content_for_send else mention_str
                                else:
                                    content = _build_push_content(embed, mention_str)
                    except Exception as db_exc:
                        # SQLite 暫時性錯誤不得誤判為 payload 損壞，也不得消耗 Discord 發送重試額度
                        log.warning("通知 %s（頻道 %s）查詢有效收件人時資料庫暫時失敗，保留待重試: %s", ev_key, ch_id, db_exc)
                        try:
                            await self._run_db(
                                self.store.release_sending_delivery_without_penalty,
                                ev_key,
                                ch_id,
                                retry_delay_sec=30.0,
                            )
                        except Exception:
                            pass
                        continue

                    self._in_flight_events.add(lock_key)
                    try:
                        _, send_status = await self._send_channel_notification(
                            ch_id,
                            content=content,
                            embed=embed,
                            allowed_mentions=discord.AllowedMentions(users=True),
                            recipient_user_ids=active_recips_for_send,
                            content_without_mentions=base_content_for_send,
                        )
                        if send_status == "ok":
                            await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "delivered")
                            log.info("背景補發成功：%s → 頻道 %s", ev_key, ch_id)
                        elif send_status == "cancelled":
                            await self._run_db(self.store.delete_pending_delivery, ev_key, ch_id)
                        elif send_status == "permanent":
                            await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "permanent")
                            log.warning("背景補發頻道 %s 永久失效（403/404），停止重試 (%s)", ch_id, ev_key)
                        else:
                            final_st = await self._run_db(self.store.mark_notification_delivery, ev_key, ch_id, "pending")
                            if final_st == "dead_letter":
                                log.warning("通知 %s（頻道 %s）已達重試上限，轉為 dead_letter", ev_key, ch_id)
                    finally:
                        self._in_flight_events.discard(lock_key)
        except Exception as exc:
            log.warning("背景補發 pending 通知時發生錯誤: %s", exc)

    @tasks.loop(seconds=SCHEDULE_CHECK_SECONDS)
    async def scheduled_push_loop(self) -> None:
        try:
            await self._run_db(self.store.set_meta, "last_alive_ts", str(int(time.time())))
            self._write_health_status()
            await self._retry_pending_deliveries()
            due_subs = await self._run_db(self.store.list_due_scheduled_subs)
            if not due_subs:
                return

            log.info("定時推播檢查：發現 %d 筆到期訂閱。", len(due_subs))
            by_company: dict[str, list] = defaultdict(list)
            for sub in due_subs:
                by_company[sub.company_id].append(sub)

            for cid, subs in by_company.items():
                try:
                    company = self.realtime.get_company_snapshot(cid) or await self.api.get_company_detail(cid, use_cache=False)
                    if not company:
                        log.warning("定時推播略過：找不到公司資料 (%s)", cid)
                        continue

                    try:
                        vip_extra = await self.api.get_company_vip_extra_shares(cid, use_cache=True)
                    except Exception as vip_exc:
                        log.warning("定時推播取得 VIP 加權失敗 (%s)，改以 0 繼續推播: %s", cid, vip_exc)
                        vip_extra = 0.0

                    embed = build_company_embed(
                        company,
                        title_prefix="[定時推播] ",
                        vip_level=0,
                        vip_extra_shares=vip_extra,
                    )

                    by_channel: dict[int, list] = defaultdict(list)
                    for sub in subs:
                        by_channel[sub.channel_id].append(sub)

                    mem_bl = getattr(self, "blacklisted_user_ids", set())
                    db_bl = await self._run_db(self.store.list_blacklisted_user_ids)
                    all_bl = mem_bl | db_bl
                    for ch_id, ch_subs in by_channel.items():
                        active_subs = [s for s in ch_subs if s.user_id not in all_bl]
                        if not active_subs:
                            continue
                        try:
                            recip_ids = [s.user_id for s in active_subs]
                            mentions = format_mentions(recip_ids)
                            _, send_status = await self._send_channel_notification(
                                ch_id,
                                content=_build_push_content(embed, mentions),
                                embed=embed,
                                allowed_mentions=discord.AllowedMentions(users=True),
                                recipient_user_ids=recip_ids,
                                content_without_mentions=_build_push_content(embed, ""),
                            )
                            if send_status == "ok":
                                log.info("定時推播已發送：公司=%s 頻道=%s 訂閱數=%d", cid, ch_id, len(active_subs))
                                for s in active_subs:
                                    await self._run_db(self.store.mark_scheduled_sent, s.channel_id, s.user_id, cid)
                            else:
                                log.warning("定時推播未成功送達（%s）：公司=%s 頻道=%s，保留到期狀態待下次重試", send_status, cid, ch_id)
                        except Exception as ch_exc:
                            log.warning("定時推播發送至頻道 %s 失敗 (%s): %s", ch_id, cid, ch_exc)
                except Exception as exc:
                    log.warning("定時推播失敗 (%s): %s", cid, exc)
                await asyncio.sleep(3.5)
        except Exception as outer_exc:
            log.exception("scheduled_push_loop 發生未預期例外: %s", outer_exc)

    @scheduled_push_loop.before_loop
    async def before_scheduled_push(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(seconds=30)
    async def ddp_sync_watchdog_loop(self) -> None:
        """固定 30 秒週期監察 DDP 批次訂閱同步與健康狀態，不受 /set_intervals 推播週期影響。"""
        try:
            await self._retry_dirty_realtime_watchers_if_needed()
            await self._retry_foundation_invest_snapshots_if_needed()
            self._write_health_status()
            await self._check_ddp_sync_watchdog()
        except Exception as exc:
            log.exception("ddp_sync_watchdog_loop 發生未預期例外: %s", exc)

    @ddp_sync_watchdog_loop.before_loop
    async def before_ddp_sync_watchdog(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(minutes=VIP_WATCH_MINUTES)
    async def vip_watch_loop(self) -> None:
        """定期輪詢 VIP 實際升級／Lv.5 降級、公司 Lv.5 名單異動與第 7 名專屬全數 Lv.4 威脅提醒。"""
        try:
            await run_vip_watch_cycle()
        except Exception as exc:
            log.exception("vip_watch_loop 發生未預期例外: %s", exc)

    @vip_watch_loop.before_loop
    async def before_vip_watch(self) -> None:
        await self.wait_until_ready()
        # 啟動後稍候 30 秒再啟動首次 VIP 輪詢，避免與啟動階段 DDP 訂閱與排行榜同步競爭配額
        await asyncio.sleep(30.0)

    # ---------- 即時長連線回呼 1：股價更新 + 指定價位達標（毫秒級推播，0 重複訂閱） ----------
    async def _on_realtime_company_changed(
        self,
        company: dict,
        old_last: int | None,
        old_list: int | None,
    ) -> None:
        cid = str(company.get("_id") or "")
        if not cid:
            return
        # 依公司 ID 串行化處理，避免多 worker 並行時較舊事件晚完成而倒退覆寫 SQLite 價格快照
        async with self._company_price_locks[cid]:
            await self._on_realtime_company_changed_locked(cid, company, old_last, old_list)

    async def _on_realtime_company_changed_locked(
        self,
        cid: str,
        company: dict,
        old_last: int | None,
        old_list: int | None,
    ) -> None:
        try:
            new_last = company.get("lastPrice")
            new_list = company.get("listPrice")

            # 同步更新公司下拉選單快取中的即時價格
            for item in self.company_catalog:
                if item.get("_id") == cid:
                    item["lastPrice"] = new_last
                    item["listPrice"] = new_list
                    if company.get("totalValue") is not None:
                        item["totalValue"] = company.get("totalValue")
                    break

            price_subs = [
                a for a in await self._run_db(self.store.list_all_price_alerts) if a.company_id == cid
            ]
            target_subs = [
                t for t in await self._run_db(self.store.list_all_target_price_alerts) if t.company_id == cid
            ]
            if not price_subs and not target_subs:
                return

            # 1) 股價變動通知（精簡卡片：只顯示價格變動與漲跌幅，不重複輸出完整公司資料）
            changed_subs = [
                s for s in price_subs if (s.last_price != new_last or s.list_price != new_list)
            ]
            if changed_subs:
                ref = changed_subs[0]
                cname = company.get("companyName") or ref.company_name or cid

                def _fmt_price_delta(old_v: int | None, new_v: int | None) -> str:
                    if old_v is None or new_v is None or old_v == new_v:
                        return ""
                    diff = new_v - old_v
                    sign = "+" if diff > 0 else ""
                    if old_v > 0:
                        pct = diff / old_v * 100.0
                        return f"（`{sign}{fmt_num(diff)}` / `{sign}{pct:.1f}%`）"
                    return f"（`{sign}{fmt_num(diff)}`）"

                diff_last = (
                    (new_last - ref.last_price)
                    if (new_last is not None and ref.last_price is not None)
                    else 0
                )
                diff_list = (
                    (new_list - ref.list_price)
                    if (new_list is not None and ref.list_price is not None)
                    else 0
                )
                trend = diff_last if diff_last != 0 else diff_list
                if trend > 0:
                    icon, color = "📈", discord.Color.green()
                elif trend < 0:
                    icon, color = "📉", discord.Color.red()
                else:
                    icon, color = "📊", discord.Color.gold()

                embed = discord.Embed(
                    title=f"{icon} [股價即時更新] {cname}",
                    url=f"{BASE_URL}/company/detail/{cid}",
                    description=(
                        f"• 最後價格：`${fmt_num(ref.last_price)}` → **`${fmt_num(new_last)}`**"
                        f"{_fmt_price_delta(ref.last_price, new_last)}\n"
                        f"• 參考價格：`${fmt_num(ref.list_price)}` → **`${fmt_num(new_list)}`**"
                        f"{_fmt_price_delta(ref.list_price, new_list)}"
                    ),
                    color=color,
                )
                pic = company.get("pictureSmall") or company.get("pictureBig")
                if pic:
                    embed.set_thumbnail(url=pic)
                _set_timed_footer(embed, f"Company ID: {cid}")

                by_channel: dict[int, list] = defaultdict(list)
                for sub in changed_subs:
                    by_channel[sub.channel_id].append(sub)

                price_event_key = f"price:{cid}:{ref.last_price}->{new_last}:{ref.list_price}->{new_list}:{int(time.time() * 1000)}"
                for ch_id, ch_subs in by_channel.items():
                    mentions = format_mentions([s.user_id for s in ch_subs])
                    _, send_status = await self._deliver_to_channel(
                        price_event_key,
                        ch_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=discord.AllowedMentions(users=True),
                        recipient_user_ids=[s.user_id for s in ch_subs],
                    )
                    if send_status == "permanent":
                        log.warning("即時股價通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, cid)

                await self._run_db(self.store.update_price_alert_snapshot, cid, new_last, new_list)

            # 2) 指定價位達標通知
            need_resync = False
            vip_extra: float | None = None
            for alert in target_subs:
                current_val = new_last if alert.price_field == "lastPrice" else new_list
                if current_val is None:
                    continue

                hit = (
                    current_val >= alert.target_price
                    if alert.direction == "above"
                    else current_val <= alert.target_price
                )

                if hit and not alert.triggered:
                    if vip_extra is None:
                        try:
                            vip_extra = await self.api.get_company_vip_extra_shares(cid, use_cache=True)
                        except Exception:
                            vip_extra = 0.0
                    field_name = PRICE_FIELD_LABEL.get(alert.price_field, alert.price_field)
                    dir_name = DIRECTION_LABEL.get(alert.direction, alert.direction)
                    embed = build_company_embed(
                        company,
                        title_prefix="[指定價位達標] ",
                        vip_level=0,
                        vip_extra_shares=vip_extra,
                    )
                    embed.color = (
                        discord.Color.green() if alert.direction == "above" else discord.Color.red()
                    )
                    embed.description = (
                        f"觸發條件：{field_name} **{dir_name} `${fmt_num(alert.target_price)}`**\n"
                        f"目前 {field_name}：**`${fmt_num(current_val)}`**"
                        + ("（單次觸發，已自動移除此提醒）" if alert.one_shot else "（持續監控中）")
                    )
                    mentions = format_mentions([alert.user_id])
                    target_event_key = f"target:{alert.id}:{current_val}:{int(time.time() * 1000)}"
                    _, send_status = await self._deliver_to_channel(
                        target_event_key,
                        alert.channel_id,
                        content=_build_push_content(embed, mentions),
                        embed=embed,
                        allowed_mentions=discord.AllowedMentions(users=True),
                        recipient_user_ids=[alert.user_id],
                        skip_subscription_recheck=bool(alert.one_shot),
                    )
                    if send_status == "permanent":
                        log.warning("指定價位通知頻道 %s 無法存取（已刪除或無權限）(%s)", alert.channel_id, cid)
                    if alert.one_shot:
                        await self._run_db(self.store.delete_target_price_alert_by_id, alert.id)
                        need_resync = True
                    else:
                        await self._run_db(self.store.set_target_price_triggered, alert.id, True)
                elif not hit and alert.triggered:
                    await self._run_db(self.store.set_target_price_triggered, alert.id, False)

            if need_resync:
                await self.sync_realtime_watchers()
        except Exception as exc:
            log.warning("處理即時股價事件失敗 (%s): %s", cid, exc)

    # ---------- 即時長連線回呼 2：新買賣單推播 ----------
    # ---------- 斷線／重啟通知補回水位管理 ----------
    def _load_log_watermarks(self) -> dict[str, dict]:
        raw = self.store.get_meta("catchup_log_watermarks")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_log_watermarks(self, watermarks: dict[str, dict]) -> None:
        try:
            self.store.set_meta(
                "catchup_log_watermarks",
                json.dumps(watermarks, ensure_ascii=False, separators=(",", ":")),
            )
        except Exception as exc:
            log.warning("儲存通知補回水位失敗: %s", exc)

    def _record_log_watermark(
        self,
        cid: str,
        kind: str,  # "order" | "trade"
        doc_id: str | None = None,
        created_ms: int | None = None,
        advance_ms: bool = True,
    ) -> None:
        if not cid:
            return
        with self._get_meta_json_lock():
            wm = self._load_log_watermarks()
            entry = wm.get(cid)
            if not isinstance(entry, dict):
                entry = {"last_order_ms": 0, "last_trade_ms": 0, "seen_ids": []}
            if advance_ms:
                ts_ms = int(created_ms or 0) or int(time.time() * 1000)
                key_ms = "last_order_ms" if kind == "order" else "last_trade_ms"
                if ts_ms > int(entry.get(key_ms) or 0):
                    entry[key_ms] = ts_ms
            if doc_id:
                seen = [str(x) for x in (entry.get("seen_ids") or []) if x]
                if doc_id not in seen:
                    seen.append(doc_id)
                entry["seen_ids"] = seen[-40:]
            if advance_ms:
                # 僅清理明顯早於公司共用水位（超過 5 分鐘緩衝）的個別訂閱起始水位，避免延遲抵達的即時事件繞過保護
                cur_ms = int(entry.get("last_order_ms" if kind == "order" else "last_trade_ms") or 0)
                prune_before = cur_ms - 300_000
                sub_key = "order_sub_starts" if kind == "order" else "trade_sub_starts"
                sub_map = entry.get(sub_key)
                if isinstance(sub_map, dict) and prune_before > 0:
                    pruned_map: dict[str, Any] = {}
                    for k, v in sub_map.items():
                        if isinstance(v, dict):
                            if kind == "order":
                                kept_sides = {
                                    s: int(ts)
                                    for s, ts in v.items()
                                    if int(ts or 0) > prune_before
                                }
                                if kept_sides:
                                    pruned_map[k] = kept_sides
                            else:
                                if int(v.get("start_ms") or 0) > prune_before:
                                    pruned_map[k] = v
                        elif int(v or 0) > prune_before:
                            pruned_map[k] = int(v)
                    if pruned_map:
                        entry[sub_key] = pruned_map
                    else:
                        entry.pop(sub_key, None)
            wm[cid] = entry
            self._save_log_watermarks(wm)

    def _record_subscriber_start_watermarks(
        self,
        cid: str,
        kind: str,  # "order" | "trade"
        rules: dict[tuple[int, int], Any],
        start_ms: int,
        *,
        advance_company_if_empty: bool = False,
    ) -> None:
        """記錄個別訂閱者 (channel_id, user_id) 的訂閱／範圍擴大起始水位，避免覆寫公司共用水位。"""
        if not cid or not rules:
            return
        ts_ms = int(start_ms or 0) or int(time.time() * 1000)
        map_key = "order_sub_starts" if kind == "order" else "trade_sub_starts"
        comp_key = "last_order_ms" if kind == "order" else "last_trade_ms"
        with self._get_meta_json_lock():
            wm = self._load_log_watermarks()
            entry = wm.get(cid)
            if not isinstance(entry, dict):
                entry = {"last_order_ms": 0, "last_trade_ms": 0, "seen_ids": []}
            sub_map = entry.get(map_key)
            if not isinstance(sub_map, dict):
                sub_map = {}
            for (ch_id, uid), rule in rules.items():
                k = f"{int(ch_id)}:{int(uid)}"
                if kind == "order" and isinstance(rule, dict):
                    existing = sub_map.get(k)
                    merged = dict(existing) if isinstance(existing, dict) else (
                        {"buy": int(existing), "sell": int(existing)} if existing else {}
                    )
                    for side, side_ts in rule.items():
                        if int(side_ts) > int(merged.get(side) or 0):
                            merged[side] = int(side_ts)
                    sub_map[k] = merged
                elif kind == "trade" and isinstance(rule, dict):
                    sub_map[k] = {
                        "start_ms": int(rule.get("start_ms") or ts_ms),
                        "prev_min_total": rule.get("prev_min_total"),
                    }
                else:
                    prev_val = int(sub_map.get(k) or 0) if not isinstance(sub_map.get(k), dict) else 0
                    if ts_ms > prev_val:
                        sub_map[k] = ts_ms
            entry[map_key] = sub_map
            if advance_company_if_empty and ts_ms > int(entry.get(comp_key) or 0):
                entry[comp_key] = ts_ms
            wm[cid] = entry
            self._save_log_watermarks(wm)

    @staticmethod
    def _order_passes_sub_start_watermark(
        order_sub_starts: dict[str, Any],
        channel_id: int,
        user_id: int,
        order_side: str,
        order_created_ms: int,
    ) -> bool:
        if not order_sub_starts or order_created_ms <= 0:
            return True
        rule = order_sub_starts.get(f"{channel_id}:{user_id}")
        if rule is None:
            return True
        if isinstance(rule, dict):
            cutoff = int(rule.get(order_side) or 0)
        else:
            cutoff = int(rule or 0)
        return cutoff <= 0 or order_created_ms > cutoff

    @staticmethod
    def _trade_passes_sub_start_watermark(
        trade_sub_starts: dict[str, Any],
        channel_id: int,
        user_id: int,
        total_money: int,
        trade_created_ms: int,
    ) -> bool:
        if not trade_sub_starts or trade_created_ms <= 0:
            return True
        rule = trade_sub_starts.get(f"{channel_id}:{user_id}")
        if rule is None:
            return True
        if isinstance(rule, dict):
            start_ms = int(rule.get("start_ms") or 0)
            prev_min = rule.get("prev_min_total")
            if start_ms <= 0 or trade_created_ms > start_ms:
                return True
            return prev_min is not None and total_money >= int(prev_min)
        cutoff = int(rule or 0)
        return cutoff <= 0 or trade_created_ms > cutoff

    def _load_market_begins(self) -> dict[str, int]:
        raw = self.store.get_meta("catchup_market_begins")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return {str(k): int(v) for k, v in data.items() if v} if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_market_begins(self, begins: dict[str, int]) -> None:
        try:
            self.store.set_meta(
                "catchup_market_begins",
                json.dumps(begins, ensure_ascii=False, separators=(",", ":")),
            )
        except Exception as exc:
            log.warning("儲存系統事件水位失敗: %s", exc)

    def _merge_market_begins(self, updates: dict[str, int]) -> dict[str, int]:
        """在鎖內原子合併 catchup_market_begins，並強制同一事件鍵水位僅單調遞增，防止亂序回呼倒退覆蓋。"""
        with self._get_meta_json_lock():
            current = self._load_market_begins()
            changed = False
            for ev_key, ts in updates.items():
                val = int(ts)
                prev = int(current.get(ev_key, 0) or 0)
                if val > prev:
                    current[ev_key] = val
                    changed = True
            if changed:
                self._save_market_begins(current)
            return current

    async def _on_realtime_log_ready(self, cid: str, logs: list[dict]) -> None:
        """
        companyLog 訂閱就緒時，依 SQLite 水位時間戳自動補回斷線／重啟期間遺漏的：
        1) 新買賣單（含公司釋股）
        2) 即時成交紀錄
        僅補回 CATCHUP_MAX_AGE_SEC（6 小時）內且未通知過的紀錄，避免首次訂閱或長時關機洗版。
        """
        try:
            now_ms = int(time.time() * 1000)
            min_allowed_ms = now_ms - CATCHUP_MAX_AGE_SEC * 1000
            wm = await self._run_db(self._load_log_watermarks)
            entry = wm.get(cid) if isinstance(wm.get(cid), dict) else {}
            seen_ids = set(str(x) for x in (entry.get("seen_ids") or []))
            last_order_ms = int(entry.get("last_order_ms") or 0)
            last_trade_ms = int(entry.get("last_trade_ms") or 0)

            has_order_sub = any(s.company_id == cid for s in await self._run_db(self.store.list_all_order_alerts))
            has_trade_sub = any(s.company_id == cid for s in await self._run_db(self.store.list_all_trade_alerts))

            # 若離線期間熱門股超過預設 30 筆 companyLog 視窗，最多向後補查 1 頁（offset=30，共約 60 筆）
            extra_page_failed = False
            active_cutoffs = []
            if has_order_sub and last_order_ms > 0:
                active_cutoffs.append(max(last_order_ms, min_allowed_ms))
            if has_trade_sub and last_trade_ms > 0:
                active_cutoffs.append(max(last_trade_ms, min_allowed_ms))
            if active_cutoffs and len(logs) >= 28:
                earliest_cutoff = min(active_cutoffs)
                oldest_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                if oldest_ms > earliest_cutoff:
                    try:
                        extra_logs = await self.api.get_company_logs_page(cid, offset=30)
                        if extra_logs:
                            merged_by_id = {str(d.get("_id") or ""): d for d in logs if d.get("_id")}
                            for ed in extra_logs:
                                eid = str(ed.get("_id") or "")
                                if eid and eid not in merged_by_id:
                                    merged_by_id[eid] = ed
                            logs = sorted(
                                merged_by_id.values(),
                                key=lambda d: _ejson_unix_ms(d.get("createdAt")),
                            )
                    except Exception as page_exc:
                        extra_page_failed = True
                        log.debug("補查公司 %s 較早一頁 companyLog 失敗，沿用預設 30 筆視窗並保留水位: %s", cid, page_exc)

            # 1) 補回新買賣單（含公司釋股）
            if has_order_sub:
                order_catchup_ok = True
                if last_order_ms > 0:
                    cutoff_o = max(last_order_ms, min_allowed_ms)
                    missed_orders: list[dict] = []
                    for doc in logs:
                        ltype = doc.get("logType")
                        if ltype not in ("購買下單", "販賣下單", "公司釋股"):
                            continue
                        doc_id = str(doc.get("_id") or "")
                        synth_id = f"log:{doc_id}"
                        doc_ms = _ejson_unix_ms(doc.get("createdAt"))
                        has_pending = doc_id and doc_ms >= min_allowed_ms and (await self._run_db(self.store.has_pending_delivery, f"order:{cid}:{synth_id}"))
                        if not doc_id or (not has_pending and (doc_ms <= cutoff_o or synth_id in seen_ids)):
                            continue
                        if ltype == "公司釋股":
                            uid = "!system"
                        else:
                            raw_uids = doc.get("userId")
                            uid = raw_uids[0] if isinstance(raw_uids, list) and raw_uids else str(raw_uids or "")
                        data = doc.get("data") or {}
                        missed_orders.append(
                            {
                                "_id": synth_id,
                                "companyId": cid,
                                "orderType": "購入" if ltype == "購買下單" else "賣出",
                                "userId": str(uid),
                                "unitPrice": data.get("price"),
                                "amount": data.get("amount", 0),
                                "done": 0,
                                "createdAt": doc.get("createdAt"),
                                "_source": "log",
                                "_catchup": True,
                                "_preserve_watermark": extra_page_failed,
                            }
                        )
                    for item in missed_orders[-CATCHUP_MAX_ITEMS_PER_COMPANY:]:
                        if not await self._on_realtime_order_added(item):
                            order_catchup_ok = False
                    if len(missed_orders) > CATCHUP_MAX_ITEMS_PER_COMPANY:
                        overflow_orders = missed_orders[:-CATCHUP_MAX_ITEMS_PER_COMPANY]
                        oldest_log_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                        may_have_more = extra_page_failed or (len(logs) >= 58 and oldest_log_ms > cutoff_o)
                        await self._send_catchup_overflow_summary(
                            cid=cid,
                            kind="order",
                            overflow_count=len(overflow_orders),
                            may_have_more=may_have_more,
                            cutoff_ms=cutoff_o,
                            first_overflow_id=str(overflow_orders[0].get("_id") or ""),
                        )
                if order_catchup_ok and not extra_page_failed:
                    await self._run_db(self._record_log_watermark, cid, "order", created_ms=now_ms)

            # 2) 補回即時成交
            if has_trade_sub:
                trade_catchup_ok = True
                if last_trade_ms > 0:
                    cutoff_t = max(last_trade_ms, min_allowed_ms)
                    missed_trades: list[dict] = []
                    for doc in logs:
                        if doc.get("logType") != "交易紀錄":
                            continue
                        doc_id = str(doc.get("_id") or "")
                        doc_ms = _ejson_unix_ms(doc.get("createdAt"))
                        has_pending = doc_id and doc_ms >= min_allowed_ms and (await self._run_db(self.store.has_pending_delivery, f"trade:{cid}:{doc_id}"))
                        if not doc_id or (not has_pending and (doc_ms <= cutoff_t or doc_id in seen_ids)):
                            continue
                        item = dict(doc)
                        item["_catchup"] = True
                        item["_preserve_watermark"] = extra_page_failed
                        missed_trades.append(item)
                    for item in missed_trades[-CATCHUP_MAX_ITEMS_PER_COMPANY:]:
                        if not await self._on_realtime_trade_added(item):
                            trade_catchup_ok = False
                    if len(missed_trades) > CATCHUP_MAX_ITEMS_PER_COMPANY:
                        overflow_trades = missed_trades[:-CATCHUP_MAX_ITEMS_PER_COMPANY]
                        oldest_log_ms = min((_ejson_unix_ms(d.get("createdAt")) for d in logs), default=0)
                        may_have_more = extra_page_failed or (len(logs) >= 58 and oldest_log_ms > cutoff_t)
                        await self._send_catchup_overflow_summary(
                            cid=cid,
                            kind="trade",
                            overflow_count=len(overflow_trades),
                            may_have_more=may_have_more,
                            cutoff_ms=cutoff_t,
                            first_overflow_id=str(overflow_trades[0].get("_id") or ""),
                        )
                if trade_catchup_ok and not extra_page_failed:
                    await self._run_db(self._record_log_watermark, cid, "trade", created_ms=now_ms)
        except Exception as exc:
            log.warning("補回公司 %s 斷線期間掛單／成交紀錄失敗: %s", cid, exc)

    async def _send_catchup_overflow_summary(
        self,
        *,
        cid: str,
        kind: str,
        overflow_count: int,
        may_have_more: bool,
        cutoff_ms: int,
        first_overflow_id: str,
    ) -> None:
        """當斷線補發事件超過單公司防洗版上限（8 筆）時，補發一張精簡摘要卡提示訂閱者尚有較舊紀錄未逐筆展開。"""
        if overflow_count <= 0:
            return
        if kind == "order":
            subs = [s for s in await self._run_db(self.store.list_all_order_alerts) if s.company_id == cid]
            kind_label = "新買賣單"
        else:
            subs = [s for s in await self._run_db(self.store.list_all_trade_alerts) if s.company_id == cid]
            kind_label = "即時成交紀錄"
        if not subs:
            return

        cname = subs[0].company_name
        count_text = f"至少 `{overflow_count}` 筆" if may_have_more else f"`{overflow_count}` 筆"
        embed = discord.Embed(
            title=f"[補發超額摘要] {cname}",
            url=f"{BASE_URL}/company/detail/{cid}",
            description=(
                f"斷線／重啟期間此公司遺漏的{kind_label}超過防洗版上限；"
                f"已逐筆補發最新 `{CATCHUP_MAX_ITEMS_PER_COMPANY}` 筆，另有 {count_text} 較舊紀錄未逐筆展開。\n"
                f"請點擊上方標題前往公司頁面查看完整紀錄。"
            ),
            color=discord.Color.orange(),
        )
        _set_timed_footer(embed, f"Company ID: {cid}")

        by_channel: dict[int, list] = defaultdict(list)
        for s in subs:
            by_channel[s.channel_id].append(s)

        summary_key = f"catchup_overflow:{kind}:{cid}:{cutoff_ms}:{first_overflow_id}"
        for ch_id, ch_subs in by_channel.items():
            mentions = format_mentions([s.user_id for s in ch_subs])
            await self._deliver_to_channel(
                summary_key,
                ch_id,
                content=_build_push_content(embed, mentions),
                embed=embed,
                allowed_mentions=discord.AllowedMentions(users=True),
                recipient_user_ids=[s.user_id for s in ch_subs],
            )

    def _get_user_delivery_locks(self, user_ids: list[int] | set[int] | tuple[int, ...]) -> list[asyncio.Lock]:
        """以固定 64 條 User ID 條紋鎖池回傳遞增排序後的鎖清單，協調黑名單操作與在途發送並避免死鎖。"""
        stripes = getattr(self, "_user_delivery_lock_stripes", None)
        if not stripes:
            stripes = tuple(asyncio.Lock() for _ in range(64))
            self._user_delivery_lock_stripes = stripes
        indices = sorted({int(u) % len(stripes) for u in user_ids if int(u) > 0})
        return [stripes[i] for i in indices]

    async def add_user_to_blacklist_and_sync(
        self,
        target_id: int,
        *,
        reason: str = "",
        added_by: int = 0,
        clear_subs: bool = True,
    ) -> tuple[bool, int]:
        """將使用者加入黑名單、清理待發佇列並等待該使用者的在途發送鎖釋放，防止黑名單競態。"""
        is_new = await self._run_db(self.store.add_blacklisted_user, 
            target_id,
            reason=reason,
            added_by=added_by,
        )
        self.blacklisted_user_ids.add(target_id)
        removed_subs = 0
        try:
            if clear_subs:
                removed_subs = await self._run_db(self.store.remove_all_user_subscriptions, target_id)
                if removed_subs > 0:
                    await self.sync_realtime_watchers()
            else:
                await self._run_db(self.store.prune_user_from_pending_deliveries, target_id)
        finally:
            # 柵欄等待放進 finally：即使訂閱同步發生例外，仍必須等待該使用者的在途發送鎖結算
            async with contextlib.AsyncExitStack() as stack:
                for lock in self._get_user_delivery_locks([target_id]):
                    await stack.enter_async_context(lock)
        return is_new, removed_subs

    async def _send_channel_notification(
        self,
        channel_id: int,
        *,
        content: str | None = None,
        embed: discord.Embed,
        allowed_mentions: discord.AllowedMentions | None = None,
        max_attempts: int = 3,
        recipient_user_ids: list[int] | None = None,
        content_without_mentions: str | None = None,
    ) -> tuple[discord.Message | None, str]:
        """發送頻道通知，區分永久失效（403/404）、已取消（黑名單阻斷）與暫時性失敗（自動短退避重試）。
        每次實際呼叫 channel.send() 前皆於使用者鎖內複核黑名單，避免黑名單與在途發送競態。
        回傳 (message_or_none, status)，status 為 'ok' | 'cancelled' | 'permanent' | 'transient'。
        """
        norm_recips: list[int] = (
            list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
            if recipient_user_ids is not None
            else []
        )
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            try:
                channel = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
                if not isinstance(channel, discord.abc.Messageable):
                    return (None, "permanent")
                async with contextlib.AsyncExitStack() as stack:
                    if norm_recips:
                        for lock in self._get_user_delivery_locks(norm_recips):
                            await stack.enter_async_context(lock)
                        mem_bl = getattr(self, "blacklisted_user_ids", set())
                        active_recips = [u for u in norm_recips if u not in mem_bl]
                        if not active_recips:
                            return (None, "cancelled")
                        if active_recips != norm_recips:
                            mention_str = format_mentions(active_recips)
                            if content_without_mentions is not None:
                                attempt_content = (
                                    f"{content_without_mentions} {mention_str}".strip()
                                    if content_without_mentions
                                    else mention_str
                                )
                            else:
                                attempt_content = _build_push_content(embed, mention_str)
                        else:
                            attempt_content = content
                    else:
                        attempt_content = content
                    msg_obj = await channel.send(
                        content=attempt_content,
                        embed=embed,
                        allowed_mentions=allowed_mentions,
                    )
                return (msg_obj, "ok")
            except discord.NotFound as exc:
                err_code = getattr(exc, "code", None)
                if err_code in (None, 10003, 10004):
                    await self._cleanup_dead_channels(
                        [channel_id],
                        reason=f"discord_404_{err_code or 'unknown_channel'}",
                    )
                return (None, "permanent")
            except discord.Forbidden:
                return (None, "permanent")
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(1.0 * (2 ** attempt))
        log.warning("頻道 %s 通知重試 %d 次後仍暫時失敗: %s", channel_id, max_attempts, last_exc)
        return (None, "transient")

    def _get_delivery_lock(self, lock_key: str) -> asyncio.Lock:
        """以固定 256 條條紋鎖池提供單頻道送達序列化，避免鎖字典隨事件鍵無界增長。"""
        return self._delivery_lock_stripes[hash(lock_key) % len(self._delivery_lock_stripes)]

    async def _deliver_to_channel(
        self,
        event_key: str,
        channel_id: int,
        *,
        content: str | None = None,
        embed: discord.Embed,
        allowed_mentions: discord.AllowedMentions | None = None,
        recipient_user_ids: list[int] | None = None,
        skip_subscription_recheck: bool = False,
    ) -> tuple[discord.Message | None, str]:
        """統一單頻道發送、共用 (event_key, channel_id) 鎖定與 SQLite 持久化送達狀態寫入。"""
        if not event_key:
            return await self._send_channel_notification(
                channel_id,
                content=content,
                embed=embed,
                allowed_mentions=allowed_mentions,
            )

        lock_key = f"{event_key}#{channel_id}"
        async with self._get_delivery_lock(lock_key):
            if channel_id in (await self._run_db(self.store.get_delivered_channel_ids, event_key)):
                return (None, "ok")
            if recipient_user_ids is not None:
                uniq_recips = list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
                if uniq_recips:
                    mem_bl = getattr(self, "blacklisted_user_ids", set())
                    active_recips = [
                        u for u in await self._run_db(self.store.filter_active_recipients_for_event, event_key, channel_id, uniq_recips)
                        if u not in mem_bl
                    ]
                    if not active_recips:
                        return (None, "ok")
                    if active_recips != uniq_recips:
                        recipient_user_ids = active_recips
                        content = _build_push_content(embed, format_mentions(active_recips))
            self._in_flight_events.add(lock_key)
            try:
                msg_obj, send_status = await self._send_channel_notification(
                    channel_id,
                    content=content,
                    embed=embed,
                    allowed_mentions=allowed_mentions,
                    recipient_user_ids=recipient_user_ids,
                    content_without_mentions=_build_push_content(embed, ""),
                )
                if send_status == "ok":
                    await self._run_db(self.store.mark_notification_delivery, event_key, channel_id, "delivered")
                elif send_status == "cancelled":
                    await self._run_db(self.store.delete_pending_delivery, event_key, channel_id)
                    return (None, "ok")
                elif send_status == "permanent":
                    await self._run_db(self.store.mark_notification_delivery, event_key, channel_id, "permanent")
                else:
                    payload_obj: dict[str, Any] = {
                        "content": content,
                        "embed": embed.to_dict(),
                    }
                    if recipient_user_ids is not None:
                        uniq_recips = list(dict.fromkeys(int(u) for u in recipient_user_ids if int(u) > 0))
                        payload_obj["recipient_user_ids"] = uniq_recips
                        payload_obj["content_without_mentions"] = _build_push_content(embed, "")
                    if skip_subscription_recheck:
                        payload_obj["skip_subscription_recheck"] = True
                    payload_json = json.dumps(
                        payload_obj,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    await self._run_db(self.store.mark_notification_delivery, 
                        event_key,
                        channel_id,
                        "pending",
                        payload_json=payload_json,
                    )
                return (msg_obj, send_status)
            finally:
                self._in_flight_events.discard(lock_key)

    async def _on_realtime_order_added(self, order: dict) -> bool:
        oid = str(order.get("_id") or "")
        cid = str(order.get("companyId") or "")
        otype_raw = order.get("orderType", "")
        t_key = "buy" if otype_raw == "購入" else ("sell" if otype_raw == "賣出" else "")
        if not oid or not cid or not t_key:
            return True
        event_key = f"order:{cid}:{oid}"

        source = str(order.get("_source") or "orders")
        uid = str(order.get("userId") or "")
        total_amount = max(0, int(order.get("amount", 0)))
        remain = max(0, total_amount - int(order.get("done", 0)))
        price = order.get("unitPrice")

        # 跨來源配對去重（companyOrders 與 companyLog 若在短時間內命中同一筆下單，僅通知一次）
        # 以訂單 createdAt 時差（±15 秒內，與 SQLite 持久化配對窗口一致）挑選最接近的異來源候選，
        # 並於配對成功後一次性消耗，避免多筆同條件訂單交錯到達時錯配。
        now_ts = time.time()
        order_created_ms = _ejson_unix_ms(order.get("createdAt")) or int(now_ts * 1000)
        self._recent_order_fingerprints = [
            e for e in self._recent_order_fingerprints if (now_ts - e["ts"]) < 60.0
        ]
        matched_idx: int | None = None
        best_sort_key: tuple[int, float] | None = None
        for idx, e in enumerate(self._recent_order_fingerprints):
            if e.get("consumed"):
                continue
            if e["source"] == source:
                continue
            if (
                e["cid"] != cid
                or e["t_key"] != t_key
                or e["uid"] != uid
                or e["price"] != price
            ):
                continue
            created_diff_ms = abs(order_created_ms - int(e.get("created_ms") or 0))
            if created_diff_ms > 15_000:
                continue
            exact_match = (remain == e["remain"]) or (total_amount > 0 and total_amount == e["amount"])
            partial_fill_match = (
                (source == "orders" and e["source"] == "log" and remain <= e["amount"])
                or (source == "log" and e["source"] == "orders" and e["remain"] <= total_amount)
            )
            if exact_match or partial_fill_match:
                sort_key = (created_diff_ms, float(e.get("ts") or 0.0))
                if best_sort_key is None or sort_key < best_sort_key:
                    best_sort_key = sort_key
                    matched_idx = idx

        def _format_order_value(orig_qty: int, rem_qty: int, display_name: str) -> str:
            safe_name = escape_markdown_link_label(display_name)
            if orig_qty > rem_qty:
                prefix = "原釋出" if uid == "!system" else "原掛單"
                return f"`${fmt_num(price)}` × {prefix} `{fmt_num(orig_qty)}` 股（剩 `{fmt_num(rem_qty)}` 股｜{safe_name}）"
            return f"`${fmt_num(price)}` × `{fmt_num(rem_qty)}` 股（{safe_name}）"

        if matched_idx is not None:
            matched_entry = self._recent_order_fingerprints[matched_idx]
            # 一次性消耗此筆即時指紋，避免 60 秒內另一筆同條件的獨立訂單（例如瞬間成交的 log 單）被誤配對
            matched_entry["consumed"] = True
            partner_ids: list[str] = matched_entry.setdefault("partner_ids", [])
            if oid not in partner_ids:
                partner_ids.append(oid)
            # 若兩來源揭露了「原釋出／原掛單股數 > 盤口剩餘股數」（下單瞬間部分成交），
            # 原地更新已發送的卡片（或寫入合併股數給尚未送完的第一筆任務）
            merged_orig = max(int(matched_entry.get("amount") or 0), total_amount)
            merged_rem = min(int(matched_entry.get("remain") or 0), remain)
            if merged_orig > merged_rem:
                matched_entry["merged_qty"] = (merged_orig, merged_rem)
                sent_msgs = matched_entry.get("sent_messages") or []
                base_embed = matched_entry.get("embed")
                label_txt = matched_entry.get("label")
                uname_txt = matched_entry.get("uname")
                if sent_msgs and base_embed is not None and label_txt and uname_txt:
                    updated_embed = base_embed.copy()
                    updated_embed.set_field_at(
                        0,
                        name=label_txt,
                        value=_format_order_value(merged_orig, merged_rem, uname_txt),
                        inline=False,
                    )
                    for sent_msg in sent_msgs:
                        try:
                            await sent_msg.edit(embed=updated_embed)
                        except Exception:
                            pass
            # 僅在第一來源已完整送達時才補記第二來源送達狀態與水位；若第一來源仍在發送中，交由其完成後統一寫入
            if matched_entry.get("done"):
                primary_ek = str(matched_entry.get("event_key") or "")
                if primary_ek:
                    await self._run_db(self.store.record_order_source_link, 
                        event_key=event_key,
                        source=source,
                        company_id=cid,
                        order_type=t_key,
                        user_id=uid,
                        unit_price=price,
                        amount=total_amount,
                        remain=remain,
                        created_ms=order_created_ms,
                        matched_event_key=primary_ek,
                    )
                    await self._run_db(self.store.bind_order_source_pair, primary_ek, event_key)
                for ch_id in matched_entry.get("succeeded_channels") or []:
                    await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "delivered")
                for ch_id in matched_entry.get("permanent_channels") or []:
                    await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "permanent")
                # pending 由第一來源 event_key 持久化 payload 負責背景補發，不另建重複 pending
                if not matched_entry.get("had_transient_failure"):
                    try:
                        await self._run_db(self._record_log_watermark, 
                            cid,
                            "order",
                            doc_id=oid,
                            created_ms=order_created_ms,
                            advance_ms=not bool(order.get("_preserve_watermark")),
                        )
                    except Exception:
                        pass
                return not bool(matched_entry.get("had_transient_failure"))
            return True

        fp_entry: dict[str, Any] = {
            "event_key": event_key,
            "cid": cid,
            "t_key": t_key,
            "uid": uid,
            "price": price,
            "amount": total_amount,
            "remain": remain,
            "source": source,
            "ts": now_ts,
            "created_ms": order_created_ms,
            "sent_messages": [],
            "merged_qty": None,
            "embed": None,
            "label": None,
            "uname": None,
            "partner_ids": [],
            "consumed": False,
            "done": False,
            "had_transient_failure": False,
            "succeeded_channels": [],
            "permanent_channels": [],
            "pending_channels": [],
        }
        if event_key in self._in_flight_events:
            return True
        self._in_flight_events.add(event_key)
        self._recent_order_fingerprints.append(fp_entry)

        try:
            order_sub_starts: dict[str, Any] = {}
            if order_created_ms > 0:
                wm_entry = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
                raw_starts = wm_entry.get("order_sub_starts") if isinstance(wm_entry, dict) else None
                if isinstance(raw_starts, dict):
                    order_sub_starts = raw_starts
            subs = [
                s
                for s in await self._run_db(self.store.list_all_order_alerts)
                if s.company_id == cid
                and s.watch_type in ("both", t_key)
                and oid not in set(s.seen_order_ids)
                and self._order_passes_sub_start_watermark(
                    order_sub_starts, s.channel_id, s.user_id, t_key, order_created_ms
                )
            ]
            if not subs:
                fp_entry["done"] = True
                return True

            # 優先從本地 SQLite 名冊 0ms 取得玩家名稱，查不到才以 1.2 秒超時向遠端補查
            raw_uname: str | None = None
            if uid and not is_special_account_id(uid):
                try:
                    raw_uname = await self._run_db(self.store.get_saved_user_name, uid)
                except Exception:
                    raw_uname = None
                if not raw_uname:
                    try:
                        uinfo = await asyncio.wait_for(self.api.get_user_info_http(uid), timeout=1.2)
                        raw_uname = (uinfo or {}).get("name")
                        if raw_uname:
                            await self._run_db(self.store.upsert_user, user_id=uid, name=raw_uname)
                    except Exception:
                        raw_uname = None
            custom_names = getattr(self, "bound_display_names", None)
            uname = format_user_display(
                uid,
                raw_uname,
                fsc_member_ids=self.fsc_member_ids,
                user_roles_map=self.user_roles_map,
                custom_display_names=custom_names,
            )
            cname = subs[0].company_name

            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            if t_key == "buy":
                label = "🟢 新增買單"
            elif uid == "!system":
                label = "🔴 新增賣單（🏢 公司釋股）"
            else:
                label = "🔴 新增賣單"
            is_catchup = bool(order.get("_catchup"))
            title_prefix = "[補發新單通知]" if is_catchup else "[即時新單通知]"

            # 若另一來源已在送出前完成配對，直接套用合併後的原股數／剩餘股數
            merged_qty = fp_entry.get("merged_qty")
            if merged_qty:
                init_orig, init_rem = merged_qty
            else:
                init_orig = max(total_amount, remain)
                init_rem = remain

            embed = discord.Embed(
                title=f"{title_prefix} {cname}",
                url=f"{BASE_URL}/company/detail/{cid}",
                color=discord.Color.green() if t_key == "buy" else discord.Color.red(),
            )
            embed.add_field(
                name=label,
                value=_format_order_value(init_orig, init_rem, uname),
                inline=False,
            )
            _set_timed_footer(embed, f"Company ID: {cid}")

            fp_entry["embed"] = embed
            fp_entry["label"] = label
            fp_entry["uname"] = uname

            # 持久化一次性 1 對 1 跨來源掛單配對：重連補發時原子認領尚未配對的異來源紀錄並繼承其送達狀態，
            # 確保同一用戶在同分鐘內以相同價格掛出多筆同方向單時，第二筆補發不會被第一筆的紀錄誤跳過。
            already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, event_key)
            claimed_partner_key: str | None = None
            if is_catchup:
                claimed_partner_key = await self._run_db(self.store.claim_cross_source_order_link, 
                    event_key=event_key,
                    source=source,
                    company_id=cid,
                    order_type=t_key,
                    user_id=uid,
                    unit_price=price,
                    amount=total_amount,
                    remain=remain,
                    created_ms=order_created_ms,
                )
                if claimed_partner_key:
                    partner_done_chs = await self._run_db(self.store.get_delivered_channel_ids, claimed_partner_key)
                    for ch_id in partner_done_chs:
                        await self._run_db(self.store.mark_notification_delivery, event_key, ch_id, "delivered")
                    already_done_chs = already_done_chs | partner_done_chs
            sent_msgs: list[discord.Message] = []
            succeeded_chs: list[int] = []
            permanent_chs: list[int] = []
            pending_chs: list[int] = []
            had_transient_failure = False

            for ch_id, ch_subs in by_channel.items():
                if ch_id in already_done_chs:
                    succeeded_chs.append(ch_id)
                    continue
                ch_recip_uids = sorted({int(s.user_id) for s in ch_subs if int(s.user_id) > 0})
                ch_embed = embed
                if len(ch_recip_uids) == 1 and uid and not is_special_account_id(uid):
                    try:
                        p_aliases = await self._run_db(self.store.get_user_roster_aliases, ch_recip_uids[0])
                    except Exception:
                        p_aliases = {}
                    if p_aliases and uid in p_aliases:
                        ch_uname = format_user_display(
                            uid,
                            raw_uname,
                            fsc_member_ids=self.fsc_member_ids,
                            user_roles_map=self.user_roles_map,
                            custom_display_names=custom_names,
                            personal_aliases=p_aliases,
                        )
                        ch_embed = discord.Embed(
                            title=f"{title_prefix} {cname}",
                            url=f"{BASE_URL}/company/detail/{cid}",
                            color=discord.Color.green() if t_key == "buy" else discord.Color.red(),
                        )
                        ch_embed.add_field(
                            name=label,
                            value=_format_order_value(init_orig, init_rem, ch_uname),
                            inline=False,
                        )
                        _set_timed_footer(ch_embed, f"Company ID: {cid}")
                mentions = format_mentions([s.user_id for s in ch_subs])
                msg_obj, send_status = await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(ch_embed, mentions),
                    embed=ch_embed,
                    allowed_mentions=discord.AllowedMentions(users=True),
                    recipient_user_ids=[s.user_id for s in ch_subs],
                )
                if send_status == "ok" and msg_obj is not None:
                    sent_msgs.append(msg_obj)
                    succeeded_chs.append(ch_id)
                elif send_status == "permanent":
                    permanent_chs.append(ch_id)
                    log.warning("即時新單通知頻道 %s 無法存取（已刪除或無權限，略過重試）(%s)", ch_id, cid)
                else:
                    had_transient_failure = True
                    pending_chs.append(ch_id)

            fp_entry["sent_messages"] = sent_msgs
            fp_entry["succeeded_channels"] = succeeded_chs
            fp_entry["permanent_channels"] = permanent_chs
            fp_entry["pending_channels"] = pending_chs
            fp_entry["had_transient_failure"] = had_transient_failure
            fp_entry["done"] = True

            # 持久化此筆掛單來源紀錄（若重連補發時已認領對方則記錄綁定關係）
            await self._run_db(self.store.record_order_source_link, 
                event_key=event_key,
                source=source,
                company_id=cid,
                order_type=t_key,
                user_id=uid,
                unit_price=price,
                amount=total_amount,
                remain=remain,
                created_ms=order_created_ms,
                matched_event_key=claimed_partner_key,
            )

            # 同步送達狀態與配對綁定至發送期間配對進來的跨來源 ID
            for p_oid in list(fp_entry.get("partner_ids") or []):
                p_key = f"order:{cid}:{p_oid}"
                await self._run_db(self.store.bind_order_source_pair, event_key, p_key)
                for ch_id in succeeded_chs:
                    await self._run_db(self.store.mark_notification_delivery, p_key, ch_id, "delivered")
                for ch_id in permanent_chs:
                    await self._run_db(self.store.mark_notification_delivery, p_key, ch_id, "permanent")
                # pending 由主事件 event_key 持久化 payload 負責背景補發，避免重複排入兩筆 pending

            # 若另一來源恰好在 channel.send 進行期間完成配對，補做一次原地更新
            late_merged = fp_entry.get("merged_qty")
            if late_merged and late_merged != (init_orig, init_rem) and sent_msgs:
                l_orig, l_rem = late_merged
                if l_orig > l_rem:
                    updated_embed = embed.copy()
                    updated_embed.set_field_at(
                        0,
                        name=label,
                        value=_format_order_value(l_orig, l_rem, uname),
                        inline=False,
                    )
                    for sent_msg in sent_msgs:
                        try:
                            await sent_msg.edit(embed=updated_embed)
                        except Exception:
                            pass

            # 僅在無暫時性發送失敗時才標記已送達與推進補發水位，避免暫時異常導致通知永久遺失
            if not had_transient_failure:
                current_ids = [
                    str(o["_id"])
                    for o in self.realtime.docs["orders"].values()
                    if o.get("companyId") == cid and o.get("_id")
                ]
                for done_oid in [oid] + list(fp_entry.get("partner_ids") or []):
                    if done_oid not in current_ids:
                        current_ids.append(done_oid)
                    await self._run_db(self._record_log_watermark, 
                        cid,
                        "order",
                        doc_id=done_oid,
                        created_ms=_ejson_unix_ms(order.get("createdAt")) or int(time.time() * 1000),
                        advance_ms=not bool(order.get("_preserve_watermark")),
                    )
                await self._run_db(self.store.update_order_alert_seen, cid, current_ids)
                return True
            log.warning("即時新單 %s (%s) 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", oid, cid)
            return False
        except Exception as exc:
            log.warning("處理即時新買賣單事件失敗 (%s): %s", cid, exc)
            return False
        finally:
            self._in_flight_events.discard(event_key)

    # ---------- 即時長連線回呼 3：新創計畫推播與到期結果排程 ----------
    def _load_tracked_foundations(self) -> dict[str, dict]:
        raw = self.store.get_meta("tracked_foundations")
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_tracked_foundations(self, tracked: dict[str, dict]) -> None:
        try:
            self.store.set_meta("tracked_foundations", json.dumps(tracked, ensure_ascii=False))
        except Exception as exc:
            log.debug("儲存 tracked_foundations 失敗: %s", exc)

    def _persist_tracked_foundation(self, foundation: dict) -> tuple[str, int, dict] | None:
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

    def _prune_expired_tracked_foundations(self, now_ts: float) -> list[dict]:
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

    def _remove_tracked_foundation(self, fid: str) -> bool:
        """在鎖內原子移除單筆已結算的新創追蹤紀錄，避免覆蓋同時新增的其他新創。"""
        with self._get_meta_json_lock():
            tracked = self._load_tracked_foundations()
            if fid not in tracked:
                return False
            tracked.pop(fid, None)
            self._save_tracked_foundations(tracked)
            return True

    def _ensure_foundation_end_task(self, fid: str, end_ts: int, record: dict) -> int:
        existing = self._foundation_end_tasks.get(fid)
        if existing and not existing.done():
            return end_ts
        self._foundation_end_tasks[fid] = asyncio.create_task(
            self._wait_and_check_foundation_result(fid, record)
        )
        return end_ts

    def _reschedule_foundation_end_check(self, fid: str, next_info: dict) -> asyncio.Task | None:
        """當新創延遲結算或 API 暫時異常時，排程下一輪背景覆查任務。"""
        if self.is_closed():
            return None
        self._ensure_foundation_end_task(fid, int(next_info.get("end_ts") or 0), next_info)
        return self._foundation_end_tasks.get(fid)

    def schedule_foundation_end_check(self, foundation: dict) -> int | None:
        """依據新創發起時間（createdAt + 12 小時）排定到期結果檢查任務。"""
        persisted = self._persist_tracked_foundation(foundation)
        if not persisted:
            return None
        fid, end_ts, record = persisted
        return self._ensure_foundation_end_task(fid, end_ts, record)

    async def schedule_foundation_end_check_async(self, foundation: dict) -> int | None:
        """非同步版本：先於背景執行緒持久化追蹤紀錄，再於事件迴圈建立到期檢查任務。"""
        persisted = await self._run_db(self._persist_tracked_foundation, foundation)
        if not persisted:
            return None
        fid, end_ts, record = persisted
        return self._ensure_foundation_end_task(fid, end_ts, record)

    async def _bootstrap_foundation_schedules(self) -> None:
        """啟動時恢復未結算的新創到期排程，並掃描盤面現有進行中的新創計畫。"""
        await self.wait_until_ready()
        try:
            now = time.time()
            # 1) 恢復 SQLite 裡先前已追蹤但尚未結算的新創（鎖內原子清理超過 24 小時的過期舊紀錄）
            active_infos = await self._run_db(self._prune_expired_tracked_foundations, now)
            for info in active_infos:
                await self.schedule_foundation_end_check_async(info)

            # 2) 主動抓取一次盤面目前進行中的新創並排入到期檢查，同時補發斷線期間剛發起且未通知的新創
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

    async def _wait_and_check_foundation_result(self, fid: str, info: dict) -> None:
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
                        allowed_mentions=discord.AllowedMentions(users=True),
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

    async def _on_realtime_foundation_added(self, foundation: dict) -> None:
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
                        allowed_mentions=discord.AllowedMentions(users=True),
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
        self,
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
                    allowed_mentions=discord.AllowedMentions(users=True),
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
                    allowed_mentions=discord.AllowedMentions(users=True),
                    recipient_user_ids=uids,
                )

    def _get_foundation_invest_lock(self, fid: str) -> asyncio.Lock:
        stripes = getattr(self, "_foundation_invest_lock_stripes", None)
        if not stripes:
            stripes = tuple(asyncio.Lock() for _ in range(64))
            self._foundation_invest_lock_stripes = stripes
        idx = hashlib.sha256(fid.encode("utf-8")).digest()[0] % len(stripes)
        return stripes[idx]

    async def remove_foundation_invest_alert_locked(
        self,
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

    def _ensure_foundation_snapshot_state(self) -> None:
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

    def _load_foundation_invest_snapshots(self) -> dict[str, list[dict]]:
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

    def _save_foundation_invest_snapshots(self, snapshots: dict[str, list[dict]]) -> bool:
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

    def _load_foundation_invest_sub_baselines_from_db(self) -> dict[str, dict[str, list[dict]]]:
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

    def _save_foundation_invest_sub_baselines_to_db(self, baselines: dict[str, dict[str, list[dict]]]) -> bool:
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
        self,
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
        self,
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

    def _prune_foundation_invest_sub_baselines(self, fid: str, sub_keys: list[str]) -> bool:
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

    def _get_foundation_invest_sub_baselines(self, fid: str) -> dict[str, list[dict]]:
        self._ensure_foundation_snapshot_state()
        with self._get_meta_json_lock():
            sub_map = self._foundation_sub_baselines.get(str(fid or "").strip())
            if not sub_map:
                return {}
            return {k: [dict(i) for i in v] for k, v in sub_map.items()}

    def _update_foundation_invest_snapshot(
        self,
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

    def _remove_foundation_invest_snapshot(self, fid: str) -> bool:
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

    def _flush_dirty_foundation_invest_snapshots(self) -> bool:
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

    def _restore_foundation_invest_snapshots_for_realtime(self) -> dict[str, list[dict]]:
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

    async def _retry_foundation_invest_snapshots_if_needed(self) -> bool:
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
        self,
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
                                    allowed_mentions=discord.AllowedMentions(users=True),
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


    # ---------- 即時長連線回呼 4：即時成交交易追蹤 ----------
    async def _on_realtime_trade_added(self, trade_log: dict) -> bool:
        cid = str(trade_log.get("companyId") or "")
        if not cid:
            return True
        trade_id = str(trade_log.get("_id") or "")
        event_key = f"trade:{cid}:{trade_id}" if trade_id else ""
        if trade_id:
            wm_entry = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
            if (
                trade_id in set(str(x) for x in (wm_entry.get("seen_ids") or []))
                and not (await self._run_db(self.store.has_pending_delivery, event_key))
            ):
                return True
        if event_key and event_key in self._in_flight_events:
            return True
        if event_key:
            self._in_flight_events.add(event_key)
        try:
            data = trade_log.get("data") or {}
            price = int(data.get("price") or 0)
            amount = int(data.get("amount") or 0)
            total_money = price * amount
            if price <= 0 or amount <= 0:
                return True

            trade_created_ms = _ejson_unix_ms(trade_log.get("createdAt"))
            trade_sub_starts: dict[str, Any] = {}
            if trade_created_ms > 0:
                wm_entry_t = (await self._run_db(self._load_log_watermarks)).get(cid) or {}
                raw_t_starts = wm_entry_t.get("trade_sub_starts") if isinstance(wm_entry_t, dict) else None
                if isinstance(raw_t_starts, dict):
                    trade_sub_starts = raw_t_starts
            subs = [
                s
                for s in await self._run_db(self.store.list_all_trade_alerts)
                if s.company_id == cid
                and total_money >= s.min_total
                and self._trade_passes_sub_start_watermark(
                    trade_sub_starts, s.channel_id, s.user_id, total_money, trade_created_ms
                )
            ]
            if not subs:
                return True

            uids = trade_log.get("userId") or []
            buyer_uid = str(uids[0]) if len(uids) >= 1 and uids[0] else ""
            seller_uid = str(uids[1]) if len(uids) >= 2 and uids[1] else ""

            lookup_uids = [u for u in (buyer_uid, seller_uid) if u and not u.startswith("!")]
            name_map: dict[str, str] = {}
            if lookup_uids:
                infos = await asyncio.gather(*(self.api.get_user_info_http(u) for u in lookup_uids))
                for u, info in zip(lookup_uids, infos):
                    uname = (info or {}).get("name")
                    name_map[u] = uname or u[:8]
                    if uname:
                        await self._run_db(self.store.upsert_user, user_id=u, name=uname)

            custom_names = getattr(self, "bound_display_names", None)
            buyer_name = format_user_display(
                buyer_uid,
                name_map.get(buyer_uid),
                fsc_member_ids=self.fsc_member_ids,
                user_roles_map=self.user_roles_map,
                custom_display_names=custom_names,
            )
            if not seller_uid:
                seller_name = "🏢 公司釋股"
            else:
                seller_name = format_user_display(
                    seller_uid,
                    name_map.get(seller_uid),
                    fsc_member_ids=self.fsc_member_ids,
                    user_roles_map=self.user_roles_map,
                    custom_display_names=custom_names,
                )
            cname = subs[0].company_name
            created_sec = _ejson_unix_sec(trade_log.get("createdAt"))
            time_txt = f"<t:{created_sec}:T>" if created_sec else "剛剛"

            trade_prefix = "🤝 [補發成交]" if trade_log.get("_catchup") else "🤝 [即時成交]"
            embed = discord.Embed(
                title=f"{trade_prefix} {cname}",
                url=f"{BASE_URL}/company/detail/{cid}",
                color=discord.Color.gold(),
            )
            embed.add_field(name="成交單價", value=f"`${fmt_num(price)}`", inline=True)
            embed.add_field(name="成交股數", value=f"`{fmt_num(amount)}` 股", inline=True)
            embed.add_field(name="成交總額", value=f"**`${fmt_num(total_money)}`**", inline=True)
            embed.add_field(name="買方", value=escape_markdown_link_label(buyer_name), inline=True)
            embed.add_field(name="賣方", value=escape_markdown_link_label(seller_name), inline=True)
            embed.add_field(name="成交時間", value=time_txt, inline=True)
            _set_timed_footer(embed, f"Company ID: {cid}")

            by_channel: dict[int, list] = defaultdict(list)
            for s in subs:
                by_channel[s.channel_id].append(s)

            already_done_chs = (await self._run_db(self.store.get_delivered_channel_ids, event_key)) if event_key else set()
            had_transient_failure = False
            for ch_id, ch_subs in by_channel.items():
                if ch_id in already_done_chs:
                    continue
                ch_recip_uids = sorted({int(s.user_id) for s in ch_subs if int(s.user_id) > 0})
                ch_embed = embed
                if len(ch_recip_uids) == 1:
                    try:
                        p_aliases = await self._run_db(self.store.get_user_roster_aliases, ch_recip_uids[0])
                    except Exception:
                        p_aliases = {}
                    if p_aliases and ((buyer_uid and buyer_uid in p_aliases) or (seller_uid and seller_uid in p_aliases)):
                        ch_buyer = format_user_display(
                            buyer_uid,
                            name_map.get(buyer_uid),
                            fsc_member_ids=self.fsc_member_ids,
                            user_roles_map=self.user_roles_map,
                            custom_display_names=custom_names,
                            personal_aliases=p_aliases,
                        )
                        ch_seller = (
                            "🏢 公司釋股"
                            if not seller_uid
                            else format_user_display(
                                seller_uid,
                                name_map.get(seller_uid),
                                fsc_member_ids=self.fsc_member_ids,
                                user_roles_map=self.user_roles_map,
                                custom_display_names=custom_names,
                                personal_aliases=p_aliases,
                            )
                        )
                        ch_embed = discord.Embed(
                            title=f"{trade_prefix} {cname}",
                            url=f"{BASE_URL}/company/detail/{cid}",
                            color=discord.Color.gold(),
                        )
                        ch_embed.add_field(name="成交單價", value=f"`${fmt_num(price)}`", inline=True)
                        ch_embed.add_field(name="成交股數", value=f"`{fmt_num(amount)}` 股", inline=True)
                        ch_embed.add_field(name="成交總額", value=f"**`${fmt_num(total_money)}`**", inline=True)
                        ch_embed.add_field(name="買方", value=escape_markdown_link_label(ch_buyer), inline=True)
                        ch_embed.add_field(name="賣方", value=escape_markdown_link_label(ch_seller), inline=True)
                        ch_embed.add_field(name="成交時間", value=time_txt, inline=True)
                        _set_timed_footer(ch_embed, f"Company ID: {cid}")
                mentions = format_mentions([s.user_id for s in ch_subs])
                _, send_status = await self._deliver_to_channel(
                    event_key,
                    ch_id,
                    content=_build_push_content(ch_embed, mentions),
                    embed=ch_embed,
                    allowed_mentions=discord.AllowedMentions(users=True),
                    recipient_user_ids=[s.user_id for s in ch_subs],
                )
                if send_status == "permanent":
                    log.warning("即時成交通知頻道 %s 無法存取（已刪除或無權限，略過重試）(%s)", ch_id, cid)
                elif send_status == "transient":
                    had_transient_failure = True

            if not had_transient_failure:
                await self._run_db(self._record_log_watermark, 
                    cid,
                    "trade",
                    doc_id=trade_id or None,
                    created_ms=_ejson_unix_ms(trade_log.get("createdAt")) or int(time.time() * 1000),
                    advance_ms=not bool(trade_log.get("_preserve_watermark")),
                )
                return True
            log.warning("即時成交 %s (%s) 仍有頻道暫時發送失敗，已持久化 pending 佇列待背景補發", trade_id or "-", cid)
            return False
        except Exception as exc:
            log.warning("處理即時成交事件失敗 (%s): %s", cid, exc)
            return False
        finally:
            if event_key:
                self._in_flight_events.discard(event_key)


    # ---------- 即時長連線回呼 5：系統市場事件（股價更新／高價釋股／低量釋股） ----------
    async def _dispatch_market_event_notice(
        self,
        event_type: str,
        trigger_kind: str,  # 'triggered' | 'window_start'
        begin_sec: int | None,
        end_sec: int | None,
        snapshot: dict,
        lead_minutes: int | None = None,
        is_catchup: bool = False,
    ) -> None:
        subs = [
            s
            for s in await self._run_db(self.store.list_all_market_event_alerts, event_type=event_type)
            if s.notify_mode in ("both", trigger_kind)
            and (trigger_kind != "window_start" or lead_minutes is None or s.lead_minutes == lead_minutes)
        ]
        if not subs:
            return

        meta = MARKET_EVENT_META[event_type]
        ev_label = str(meta["label"])
        thresh_key = meta["threshold_key"]
        thresh_label = meta["threshold_label"]
        thresh_val = snapshot.get(thresh_key) if thresh_key else None

        window_txt = (
            f"<t:{begin_sec}:d> <t:{begin_sec}:T> ～ <t:{end_sec}:d> <t:{end_sec}:T>"
            if (begin_sec and end_sec)
            else "待官方更新"
        )

        if trigger_kind == "triggered":
            trig_prefix = "✅ [補發系統事件]" if is_catchup else "✅ [系統事件觸發]"
            trig_desc = (
                "系統於機器人斷線／重啟期間已完成本次結算／釋股作業，以下為最新一輪隨機區間。"
                if is_catchup
                else "官方剛剛完成本次結算／釋股作業，並已更新下一輪隨機區間。"
            )
            embed = discord.Embed(
                title=f"{trig_prefix} {ev_label}已執行",
                url=BASE_URL,
                description=trig_desc,
                color=discord.Color.green(),
            )
            embed.add_field(
                name="下一輪預計區間",
                value=f"{window_txt}" + (f"\n距離開始：<t:{begin_sec}:R>" if begin_sec else ""),
                inline=False,
            )
        elif lead_minutes and lead_minutes > 0:
            embed = discord.Embed(
                title=f"⏰ [提早 {lead_minutes} 分鐘預警] {ev_label}區間即將開始",
                url=BASE_URL,
                description=f"距離進入隨機觸發區間還有 **{lead_minutes} 分鐘**，可提前準備掛單或留意盤面。",
                color=discord.Color.orange(),
            )
            embed.add_field(
                name="即將開始的區間",
                value=f"{window_txt}" + (f"\n距離開始：<t:{begin_sec}:R>" if begin_sec else ""),
                inline=False,
            )
        else:
            embed = discord.Embed(
                title=f"🔔 [進入區間提醒] {ev_label}區間已開始",
                url=BASE_URL,
                description="目前已進入隨機觸發區間，系統將於本區間內隨時執行，請留意盤面與掛單。",
                color=discord.Color.gold(),
            )
            embed.add_field(
                name="本次預計區間",
                value=f"{window_txt}" + (f"\n區間截止：<t:{end_sec}:R>" if end_sec else ""),
                inline=False,
            )

        if thresh_label and thresh_val is not None:
            embed.add_field(name=str(thresh_label), value=f"`${fmt_num(thresh_val)}`", inline=True)
        _set_timed_footer(embed, "可使用 /market_events 查看全部系統區間與門檻")

        by_channel: dict[int, list] = defaultdict(list)
        for s in subs:
            by_channel[s.channel_id].append(s)

        mkt_event_key = f"market:{event_type}:{trigger_kind}:{begin_sec or 0}:{lead_minutes or 0}"
        already_done_chs = await self._run_db(self.store.get_delivered_channel_ids, mkt_event_key)
        for ch_id, ch_subs in by_channel.items():
            if ch_id in already_done_chs:
                continue
            mentions = format_mentions([s.user_id for s in ch_subs])
            _, send_status = await self._deliver_to_channel(
                mkt_event_key,
                ch_id,
                content=_build_push_content(embed, mentions),
                embed=embed,
                allowed_mentions=discord.AllowedMentions(users=True),
                recipient_user_ids=[s.user_id for s in ch_subs],
            )
            if send_status == "permanent":
                log.warning("系統市場事件通知頻道 %s 無法存取（已刪除或無權限）(%s)", ch_id, event_type)

    def _get_market_window_leads(self, event_type: str) -> set[int]:
        """查詢指定市場事件需要排程提早提醒的分鐘數集合（純同步，供 _run_db 呼叫）。"""
        return {
            s.lead_minutes
            for s in self.store.list_all_market_event_alerts(event_type=event_type)
            if s.notify_mode in ("both", "window_start")
        }

    def _install_market_window_reminder_tasks(
        self,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
        lead_set: set[int],
    ) -> None:
        """純事件迴圈排程安裝（不含任何 SQLite I/O）。"""
        for key in [k for k in list(self._market_window_tasks.keys()) if k[0] == event_type]:
            t = self._market_window_tasks.pop(key, None)
            if t and not t.done():
                t.cancel()
        if not begin_sec:
            return
        now = time.time()
        for lead_min in sorted(lead_set):
            wake_ts = float(begin_sec) - float(lead_min) * 60.0
            if wake_ts <= now:
                continue

            async def _runner(lm: int = lead_min, target_wake: float = wake_ts) -> None:
                try:
                    while not self.is_closed():
                        rem = target_wake - time.time()
                        if rem <= 0:
                            break
                        await asyncio.sleep(min(rem, 1800.0))
                    if self.is_closed():
                        return
                    snap = self.realtime.get_variables_snapshot()
                    meta = MARKET_EVENT_META[event_type]
                    cur_begin = _var_unix_sec(snap.get(meta["begin_key"])) or begin_sec
                    cur_end = _var_unix_sec(snap.get(meta["end_key"])) or end_sec
                    if cur_begin != begin_sec:
                        return
                    await self._dispatch_market_event_notice(
                        event_type=event_type,
                        trigger_kind="window_start",
                        begin_sec=cur_begin,
                        end_sec=cur_end,
                        snapshot=snap,
                        lead_minutes=lm,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("系統市場事件進入區間提醒失敗 (%s, -%dm): %s", event_type, lm, exc)
                finally:
                    key = (event_type, lm)
                    if self._market_window_tasks.get(key) is asyncio.current_task():
                        self._market_window_tasks.pop(key, None)

            self._market_window_tasks[(event_type, lead_min)] = asyncio.create_task(_runner())

    def _schedule_market_window_reminder(
        self,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
    ) -> None:
        lead_set = self._get_market_window_leads(event_type) if begin_sec else set()
        self._install_market_window_reminder_tasks(event_type, begin_sec, end_sec, lead_set)

    async def _schedule_market_window_reminder_async(
        self,
        event_type: str,
        begin_sec: int | None,
        end_sec: int | None,
    ) -> None:
        """非同步版本：先於背景執行緒查詢提早提醒設定，再於事件迴圈建立排程任務。"""
        lead_set = await self._run_db(self._get_market_window_leads, event_type) if begin_sec else set()
        self._install_market_window_reminder_tasks(event_type, begin_sec, end_sec, lead_set)

    def reschedule_market_window_reminders(self, event_types: list[str] | None = None) -> None:
        """訂閱或取消系統市場事件後，立即依目前快取的官方變數重整提早提醒排程。"""
        snap = self.realtime.get_variables_snapshot()
        if not snap:
            return
        for ev_key in (event_types or list(MARKET_EVENT_ORDER)):
            meta = MARKET_EVENT_META.get(ev_key)
            if not meta:
                continue
            b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
            e_sec = _var_unix_sec(snap.get(meta["end_key"]))
            self._schedule_market_window_reminder(ev_key, b_sec, e_sec)

    async def reschedule_market_window_reminders_async(self, event_types: list[str] | None = None) -> None:
        """非同步版本：於背景執行緒查詢設定後重整提早提醒排程。"""
        snap = self.realtime.get_variables_snapshot()
        if not snap:
            return
        for ev_key in (event_types or list(MARKET_EVENT_ORDER)):
            meta = MARKET_EVENT_META.get(ev_key)
            if not meta:
                continue
            b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
            e_sec = _var_unix_sec(snap.get(meta["end_key"]))
            await self._schedule_market_window_reminder_async(ev_key, b_sec, e_sec)

    async def _on_realtime_variable_changed(
        self,
        var_id: str,
        old_val: object,
        new_val: object,
        snapshot: dict,
    ) -> None:
        try:
            if var_id == "__ready__":
                saved_begins = await self._run_db(self._load_market_begins)
                pending_updates: dict[str, int] = {}
                now_sec = int(time.time())
                for ev_key, meta in MARKET_EVENT_META.items():
                    b_sec = _var_unix_sec(snapshot.get(meta["begin_key"]))
                    e_sec = _var_unix_sec(snapshot.get(meta["end_key"]))
                    prev_begin = saved_begins.get(ev_key)
                    if (
                        prev_begin
                        and b_sec
                        and b_sec > prev_begin
                        and (now_sec - prev_begin) <= (CATCHUP_MAX_AGE_SEC * 2)
                        and self._last_notified_market_begin.get(ev_key) != b_sec
                    ):
                        await self._dispatch_market_event_notice(
                            event_type=ev_key,
                            trigger_kind="triggered",
                            begin_sec=b_sec,
                            end_sec=e_sec,
                            snapshot=snapshot,
                            is_catchup=True,
                        )
                        self._last_notified_market_begin[ev_key] = b_sec
                    if b_sec and b_sec != prev_begin:
                        pending_updates[ev_key] = b_sec
                    await self._schedule_market_window_reminder_async(ev_key, b_sec, e_sec)
                if pending_updates:
                    await self._run_db(self._merge_market_begins, pending_updates)
                return

            ev_key = MARKET_BEGIN_KEY_TO_EVENT.get(var_id)
            if not ev_key:
                return

            meta = MARKET_EVENT_META[ev_key]
            new_begin = _var_unix_sec(new_val)
            if not new_begin:
                return

            # 稍等 1 秒讓同批更新的 End / Threshold 變數也同步到位
            await asyncio.sleep(1.0)
            latest_snap = self.realtime.get_variables_snapshot() or snapshot
            new_end = _var_unix_sec(latest_snap.get(meta["end_key"]))
            await self._schedule_market_window_reminder_async(ev_key, new_begin, new_end)

            if self._last_notified_market_begin.get(ev_key) == new_begin:
                return

            await self._dispatch_market_event_notice(
                event_type=ev_key,
                trigger_kind="triggered",
                begin_sec=new_begin,
                end_sec=new_end,
                snapshot=latest_snap,
            )
            self._last_notified_market_begin[ev_key] = new_begin
            await self._run_db(self._merge_market_begins, {ev_key: new_begin})
        except Exception as exc:
            log.warning("處理系統市場事件變動失敗 (%s): %s", var_id, exc)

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
    await interaction.response.defer()
    ctype = chart_type.value if chart_type else "line"
    tf = timeframe.value if timeframe else "24h"
    try:
        raw_q = company.strip()
        url_cid = extract_acgn_company_id(raw_q)
        data = None
        if url_cid or (len(raw_q) == 17 and raw_q.isalnum()):
            data = await bot.api.resolve_company(raw_q)
        else:
            fuzzy_hits = search_museum_companies_fuzzy(bot.company_catalog, raw_q, limit=5) if bot.company_catalog else []
            if fuzzy_hits:
                data = await bot.api.get_company_detail(str(fuzzy_hits[0]["_id"]), use_cache=True)
            if not data:
                data = await bot.api.resolve_company(raw_q)
        if not data:
            await interaction.followup.send(f"找不到符合「{company}」的公司。")
            return

        embed, file = await build_company_chart_message(
            bot.api,
            data,
            chart_type=ctype,
            timeframe=tf,
            store=bot.store,
        )
        view = CompanyChartView(
            company_id=str(data["_id"]),
            requester_id=interaction.user.id,
            chart_type=ctype,
            timeframe=tf,
        )
        await interaction.followup.send(embed=embed, file=file, view=view)
    except ValueError as val_exc:
        await interaction.followup.send(str(val_exc), ephemeral=True)
    except Exception as exc:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("/chart 查詢失敗 (%s, company=%s): %s", err_id, company, exc)
        await interaction.followup.send(f"產生圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=True)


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
    await interaction.response.defer()
    fuzzy_note: str | None = None
    fuzzy_candidates: list[dict] = []
    try:
        raw_q = company.strip()
        url_cid = extract_acgn_company_id(raw_q)
        data = None
        if url_cid or (len(raw_q) == 17 and raw_q.isalnum()):
            data = await bot.api.resolve_company(raw_q)
        else:
            fuzzy_hits = search_museum_companies_fuzzy(bot.company_catalog, raw_q, limit=25) if bot.company_catalog else []
            if fuzzy_hits:
                top_score = _score_museum_company_match(fuzzy_hits[0], raw_q)
                data = await bot.api.get_company_detail(str(fuzzy_hits[0]["_id"]), use_cache=True)
                if data and top_score < 950.0 and len(fuzzy_hits) > 1:
                    fuzzy_candidates = fuzzy_hits
                    fuzzy_note = f"模糊搜尋「{raw_q}」共找到 `{len(fuzzy_hits)}` 家相近公司，已顯示最接近結果（可於下方選單切換）："
            if not data:
                data = await bot.api.resolve_company(raw_q)
        if not data:
            await interaction.followup.send(f"找不到符合「{company}」的公司。")
            return

        cid = data["_id"]
        vip_extra, (chair_disp, mgr_disp) = await asyncio.gather(
            bot.api.get_company_vip_extra_shares(cid),
            resolve_company_officers(bot.api, bot.store, data),
        )
        effective_vip = vip_level if vip_level is not None else 0
    except Exception as exc:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("/stock 查詢失敗 (%s, company=%s): %s", err_id, company, exc)
        await interaction.followup.send(f"查詢失敗，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=True)
        return

    embed = build_company_embed(
        data,
        vip_level=effective_vip,
        vip_extra_shares=vip_extra,
        bound_position=None,
        chairman_display=chair_disp,
        manager_display=mgr_disp,
    )
    view = CompanyDashboardView(
        company_id=cid,
        requester_id=interaction.user.id,
        manual_vip_level=vip_level,
        active_tab="overview",
        fuzzy_candidates=fuzzy_candidates,
    )
    await interaction.followup.send(content=fuzzy_note, embed=embed, view=view)


@bot.tree.command(name="bind", description="透過個人簡介驗證碼綁定你的 ACGN 帳號（1 對 1 唯一綁定）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(user="輸入 ACGN User ID、貼上個人頁網址，或從下拉選單選取你的帳號")
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_bind(interaction: discord.Interaction, user: str) -> None:
    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(user)

    # 1) 先檢查自己是否已有綁定（免多打外部 API）
    existing_self = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
    if existing_self is not None:
        if existing_self.acgn_user_id == uid:
            await interaction.followup.send(
                f"ℹ️ 你目前已經綁定 ACGN 帳號 **{existing_self.acgn_user_name}**（`{existing_self.acgn_user_id}`），無需重複綁定。",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"⛔ 你目前已綁定 ACGN 帳號 **{existing_self.acgn_user_name}**（`{existing_self.acgn_user_id}`），禁止重複綁定。\n"
            "若要更換綁定帳號，請先執行 `/unbind` 解除現有綁定後再重新 `/bind`。",
            ephemeral=True,
        )
        return

    # 2) 解析並確認 ACGN 帳號存在
    acgn_name = await _resolve_acgn_account_name(uid)
    if not acgn_name:
        all_saved = await bot._run_db(bot.store.search_users, "", limit=5000, discord_user_id=interaction.user.id)
        q_low = uid.lower()
        exact_saved = [
            u for u in all_saved
            if (u.name or "").strip().lower() == q_low
            or ((u.alias or "").strip().lower() == q_low and u.alias.strip())
        ]
        if len(exact_saved) == 1:
            uid = exact_saved[0].user_id
            acgn_name = await _resolve_acgn_account_name(uid) or exact_saved[0].name

    if not acgn_name:
        await interaction.followup.send(
            f"找不到 ACGN 帳號 `{uid}`，請確認 ACGN User ID（個人頁網址 `/accountInfo/` 後方的字串）是否正確，或從下拉選單選取。",
            ephemeral=True,
        )
        return

    # 3) 檢查目標 ACGN 帳號是否已被其他 Discord 帳號綁定
    existing_acgn = await bot._run_db(bot.store.get_bound_account_by_acgn_id, uid)
    if existing_acgn is not None and existing_acgn.discord_user_id != interaction.user.id:
        await interaction.followup.send(
            f"⛔ ACGN 帳號 **{acgn_name}**（`{uid}`）已被其他 Discord 帳號綁定，禁止重複綁定。",
            ephemeral=True,
        )
        return

    # 4) 檢查是否遭金管會禁止編輯個人簡介
    try:
        acct = await bot.api.get_account_info(uid, use_cache=True)
        ban_list = (acct.get("profile") or {}).get("ban") or [] if acct else []
        if "editUserAbout" in ban_list:
            await interaction.followup.send(
                f"⛔ ACGN 帳號 **{acgn_name}**（`{uid}`）目前被金融管理會禁止編輯個人簡介，無法透過簡介驗證碼自動綁定。\n"
                "請聯繫 Bot 開發者協助人工驗證與綁定。",
                ephemeral=True,
            )
            return
    except Exception as exc:
        log.debug("檢查 profile.ban 失敗（略過不阻擋驗證流程）: %s", exc)

    # 5) 產生 10 分鐘有效的個人簡介驗證碼（僅存記憶體，透過每使用者鎖與驗證提交協調）
    async with bot.get_bind_user_lock(interaction.user.id):
        now = time.time()
        if len(bot._pending_binds) > 500:
            bot._pending_binds = {
                k: v for k, v in bot._pending_binds.items()
                if float(v.get("expires_at", 0.0)) > now
            }
        code = _generate_bind_verify_code()
        expires_at = now + BIND_VERIFY_TTL_SEC
        bot._pending_binds[interaction.user.id] = {
            "acgn_user_id": uid,
            "acgn_name": acgn_name,
            "code": code,
            "expires_at": expires_at,
        }

    embed = discord.Embed(
        title="🔐 請先驗證 ACGN 帳號所有權",
        description=(
            f"欲綁定帳號：**{acgn_name}**（`{uid}`）\n\n"
            f"**步驟 1**：前往 [ACGN 個人資訊頁]({BASE_URL}/accountInfo/{uid})，點擊編輯個人資訊。\n"
            f"**步驟 2**：將以下驗證碼貼到「**個人簡介**」任一處並按下儲存：\n"
            f"```\n{code}\n```"
            f"**步驟 3**：儲存後回到這裡，點擊下方「**✅ 我已貼上，立即驗證**」。\n\n"
            "• 📱 **手機版快速複製**：直接長按本訊息選「複製文字」，或點下方「**📋 單獨顯示驗證碼**」取得純文字驗證碼。\n"
            f"• 有效期限：<t:{int(expires_at)}:R>（10 分鐘內有效）\n"
            "• 驗證完成後即可把個人簡介裡的驗證碼刪除。"
        ),
        color=discord.Color.blurple(),
    )
    _set_timed_footer(embed)
    view = BindVerifyView(
        discord_user_id=interaction.user.id,
        acgn_user_id=uid,
        acgn_name=acgn_name,
        code=code,
        expires_at=expires_at,
    )
    await interaction.followup.send(content=code, embed=embed, view=view, ephemeral=True)


@bot.tree.command(name="unbind", description="解除目前 Discord 帳號與 ACGN 帳號的綁定")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_unbind(interaction: discord.Interaction) -> None:
    removed = await bot._run_db(bot.store.unbind_account, interaction.user.id)
    if removed:
        await bot._run_db(bot.refresh_bound_display_names_sync)
        await interaction.response.send_message("已解除你的 ACGN 帳號綁定。", ephemeral=True)
    else:
        await interaction.response.send_message("你目前尚未綁定任何 ACGN 帳號。", ephemeral=True)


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
    bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
    if not bound:
        await interaction.response.send_message(
            "⛔ 你尚未綁定 ACGN 帳號，請先使用 `/bind` 完成綁定後再設定公開顯示名稱。",
            ephemeral=True,
        )
        return

    raw_target = name.strip()
    if not raw_target and use_discord_name:
        raw_target = str(getattr(interaction.user, "display_name", "") or getattr(interaction.user, "name", "")).strip()

    try:
        updated = await bot._run_db(bot.store.set_bound_display_name, interaction.user.id, raw_target)
    except ValueError as exc:
        await interaction.response.send_message(
            f"⛔ {exc}請移除 `http(s)://`、`www.` 或邀請連結後再試。",
            ephemeral=True,
        )
        return
    await bot._run_db(bot.refresh_bound_display_names_sync)
    if not updated:
        await interaction.response.send_message("⛔ 找不到你的綁定紀錄，請重新執行 `/bind`。", ephemeral=True)
        return
    if updated.display_name:
        await interaction.response.send_message(
            f"✅ 已將你綁定的 ACGN 帳號（`{updated.acgn_user_id}`）公開顯示名稱設為 **{escape_markdown_link_label(updated.display_name)}**。\n"
            "往後在即時成交／新單通知、公司股東與玩家查詢中皆會以此名稱顯示。",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            f"✅ 已清除你的自訂公開顯示名稱（`{updated.acgn_user_id}`），將恢復顯示官方帳號名稱。",
            ephemeral=True,
        )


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
    bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
    if not bound:
        await interaction.response.send_message(
            "你尚未綁定 ACGN 帳號，請先使用 `/bind` 綁定。",
            ephemeral=True,
        )
        return

    ephemeral = not public
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        embed, err = await build_holdings_embed(
            bot.api,
            bot.store,
            bound.acgn_user_id,
            limit=limit,
            viewer_discord_id=interaction.user.id if (ephemeral or interaction.guild_id is None) else None,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /me 查詢個人資料失敗", err_id)
        await interaction.followup.send(f"查詢個人資料時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not embed:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return
    await interaction.followup.send(embed=embed, view=HoldingsActionView(bound.acgn_user_id, ephemeral=ephemeral), ephemeral=ephemeral)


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
    target_uid = _normalize_user_id_input(user) if user else None
    is_self = not target_uid
    if is_self:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請從選單選取玩家，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        target_uid = bound.acgn_user_id

    ephemeral = (not public) if is_self else False
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        embed, err = await build_portfolio_dividends_embed(
            bot.api,
            bot.store,
            target_uid,
            max_companies=max_companies,
            include_vip_dilution=include_vip_dilution,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /dividends 統計失敗", err_id)
        await interaction.followup.send(f"統計本季預估總分紅時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not embed:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return
    await interaction.followup.send(
        embed=embed,
        view=DividendsChartView(
            target_uid,
            max_companies=max_companies,
            include_vip_dilution=include_vip_dilution,
            ephemeral=ephemeral,
        ),
        ephemeral=ephemeral,
    )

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
    target_uid = _normalize_user_id_input(user) if user else None
    used_self_binding = False
    if not target_uid:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if bound:
            target_uid = bound.acgn_user_id
            used_self_binding = True

    ephemeral = (not public) if used_self_binding else False

    if company:
        await interaction.response.defer(ephemeral=ephemeral)
        try:
            embed, err = await build_single_company_vip_embed(
                bot.api,
                bot.store,
                company,
                user_id=target_uid,
            )
        except Exception:
            err_id = f"ERR-{secrets.token_hex(3).upper()}"
            log.exception("[%s] /vip_plan 單一公司試算失敗", err_id)
            await interaction.followup.send(f"試算單一公司 VIP 門檻時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
            return
        if not embed:
            await interaction.followup.send(err, ephemeral=ephemeral)
            return
        await interaction.followup.send(embed=embed, ephemeral=ephemeral)
        return

    if not target_uid:
        await interaction.response.send_message(
            "請從選單選取玩家、指定 `company` 試算單一公司，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
            ephemeral=True,
        )
        return

    chosen_mode = mode.value if mode else "maintain"
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        ctx, err = await fetch_vip_plan_context(
            bot.api,
            bot.store,
            target_uid,
            max_companies=max_companies,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /vip_plan 消費規劃失敗", err_id)
        await interaction.followup.send(f"試算 VIP 產品消費規劃時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not ctx:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return

    if not ctx["entries"] and chosen_mode != "purchases":
        chosen_mode = "purchases"
    embed, _ = build_vip_plan_embed(ctx, mode=chosen_mode, page=0)
    view = VipPlanView(ctx, mode=chosen_mode)
    await interaction.followup.send(embed=embed, view=view, ephemeral=ephemeral)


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
    raw_q = user.strip() if user else ""
    fuzzy_note: str | None = None
    fuzzy_candidates: list[SavedUser] = []
    target_uid: str | None = None
    is_self = False

    if raw_q:
        links = extract_acgn_links(raw_q)
        norm_uid = _normalize_user_id_input(raw_q)
        if links or (len(norm_uid) == 17 and norm_uid.isalnum()) or norm_uid.startswith("!"):
            target_uid = norm_uid
        else:
            all_users = await bot._run_db(bot.store.search_users, "", limit=5000, discord_user_id=interaction.user.id)
            matched_users = search_saved_users_fuzzy(all_users, raw_q, limit=25, allow_fuzzy=True)
            if matched_users:
                picked = matched_users[0]
                target_uid = picked.user_id
                if _score_saved_user_match(picked, raw_q) < 100.0 and len(matched_users) > 1:
                    fuzzy_candidates = matched_users
                    fuzzy_note = f"模糊搜尋「{raw_q}」共找到 `{len(matched_users)}` 位相近玩家，已顯示最接近結果（可於下方選單切換）："
            else:
                target_uid = norm_uid
    else:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請從選單選取玩家、輸入玩家名稱，或先用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        target_uid = bound.acgn_user_id
        is_self = True

    ephemeral = (not public) if is_self else False
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        embed, err = await build_holdings_embed(
            bot.api,
            bot.store,
            target_uid,
            limit=limit,
            viewer_discord_id=interaction.user.id if (ephemeral or interaction.guild_id is None) else None,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] /player 查詢玩家資料失敗", err_id)
        await interaction.followup.send(f"查詢玩家資料時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=ephemeral)
        return

    if not embed:
        await interaction.followup.send(err, ephemeral=ephemeral)
        return
    await interaction.followup.send(
        content=fuzzy_note,
        embed=embed,
        view=HoldingsActionView(target_uid, limit=limit, fuzzy_candidates=fuzzy_candidates, ephemeral=ephemeral),
        ephemeral=ephemeral,
    )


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
    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(user)
    acgn_name = await _resolve_acgn_account_name(uid)
    if not acgn_name:
        await interaction.followup.send(
            f"找不到玩家 `{uid}`，請從選單選取或確認 User ID 是否正確。",
            ephemeral=True,
        )
        return

    await bot._run_db(bot.store.upsert_user, user_id=uid, name=acgn_name)
    await bot._run_db(bot.store.set_user_roster_pref, discord_user_id=interaction.user.id, user_id=uid, alias=alias, pinned=True)
    alias_txt = f"（別稱：`{alias.strip()}`）" if alias.strip() else ""
    await interaction.followup.send(
        f"已於你的**個人名冊**釘選玩家 ★ **{acgn_name}**{alias_txt}，往後在任何伺服器與私訊都會優先顯示於你的下拉選單最上方（不影響其他使用者）。",
        ephemeral=True,
    )


@bot.tree.command(name="user_remove", description="取消個人名冊中的玩家釘選與自訂別稱（不影響其他使用者）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(user="從下拉選單選取要取消釘選／移除別稱的玩家")
@app_commands.autocomplete(user=user_autocomplete)
async def cmd_user_remove(interaction: discord.Interaction, user: str) -> None:
    uid = _normalize_user_id_input(user)
    removed = await bot._run_db(bot.store.remove_user_roster_pref, discord_user_id=interaction.user.id, user_id=uid)
    if removed:
        await interaction.response.send_message(
            f"已從你的**個人名冊**取消玩家 `{uid}` 的釘選與自訂別稱（不影響其他使用者）。",
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            "你的個人名冊中目前沒有該玩家的釘選或自訂別稱紀錄。",
            ephemeral=True,
        )


SYNC_RANK_GLOBAL_COOLDOWN_SEC = 600.0  # 全域 10 分鐘冷卻（防止多人連按觸發官方限流）


@bot.tree.command(name="sync_rank_users", description="從最新一季財富排行榜批次匯入玩家至下拉選單（全域 10 分鐘冷卻）")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.describe(limit="匯入前幾名玩家（10~100，預設 100）")
async def cmd_sync_rank_users(
    interaction: discord.Interaction,
    limit: app_commands.Range[int, 10, 100] = 100,
) -> None:
    is_owner = await bot.is_bot_owner(interaction.user.id)
    now = time.time()

    if bot._rank_sync_lock.locked():
        await interaction.response.send_message(
            "⏳ 系統正在同步財富排行榜中，請稍候再試。", ephemeral=True
        )
        return

    elapsed = now - bot._last_manual_rank_sync_ts
    if not is_owner and elapsed < SYNC_RANK_GLOBAL_COOLDOWN_SEC:
        rem = int(SYNC_RANK_GLOBAL_COOLDOWN_SEC - elapsed) + 1
        mins, secs = divmod(rem, 60)
        wait_txt = f"{mins} 分 {secs} 秒" if mins else f"{secs} 秒"
        await interaction.response.send_message(
            f"⏳ `/sync_rank_users` 全域冷卻中，請於 **{wait_txt}** 後再試"
            "（系統背景亦會定期自動同步最新排行榜）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    used_fallback = False
    async with bot._rank_sync_lock:
        try:
            season_id, rank_users = await bot.api.get_latest_wealth_rank_users(
                limit=limit,
                use_cache=False,
            )
            if rank_users:
                count = await bot._run_db(bot.store.bulk_upsert_rank_users, rank_users)
            else:
                used_fallback = True
                fallback_users = await bot.api.get_early_season_fallback_users(
                    limit=limit,
                    use_cache=False,
                )
                count = await bot._run_db(bot.store.bulk_upsert_discovered_users, fallback_users)
            bot._last_manual_rank_sync_ts = time.time()
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("匯入玩家名冊", exc), ephemeral=True)
            return

    if count == 0:
        await interaction.followup.send("目前查無可匯入的財富排行榜或開季活躍玩家資料。", ephemeral=True)
        return

    if used_fallback:
        await interaction.followup.send(
            f"本輪尚無財富排行榜，已自動改從新創／公司／金管會匯入 **{count}** 位活躍玩家至選單名冊，"
            "現在可直接在 `/bind`、`/player`、`/dividends` 與 `/user_add` 下拉選單中點選。",
            ephemeral=True,
        )
        return

    await interaction.followup.send(
        f"已成功從財富排行榜（季度 `{season_id}`）匯入 **{count}** 位玩家至選單名冊，"
        "現在可直接在 `/bind`、`/player`、`/dividends` 與 `/user_add` 下拉選單中點選。",
        ephemeral=True,
    )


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
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_scheduled_sub,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=comp["_id"],
            company_name=comp.get("companyName", comp["_id"]),
            interval_minutes=interval_minutes,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 訂閱 **{comp.get('companyName')}** 定時推播：每 `{interval_minutes}` 分鐘在本頻道 @通知。"
    )


@bot.tree.command(name="unsub_schedule", description="取消你的定時推播通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_schedule_autocomplete)
async def cmd_unsub_schedule(interaction: discord.Interaction, company: str | None = None) -> None:
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="sched"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何定時推播訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="sched")
        await interaction.response.send_message("請從下方選單勾選要取消的定時推播：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_scheduled_sub, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 定時推播。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的定時推播。")


@bot.tree.command(name="sub_price", description="從選單選取公司，訂閱股價更新通知（變動時會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="從下拉選單選取公司（可輸入關鍵字篩選）")
@app_commands.autocomplete(company=company_autocomplete)
async def cmd_sub_price(interaction: discord.Interaction, company: str) -> None:
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_price_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=comp["_id"],
            company_name=comp.get("companyName", comp["_id"]),
            last_price=comp.get("lastPrice"),
            list_price=comp.get("listPrice"),
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 股價更新通知"
        f"（目前最後價 `${fmt_num(comp.get('lastPrice'))}` / 參考價 `${fmt_num(comp.get('listPrice'))}`），變動時將 @通知。"
    )


@bot.tree.command(name="unsub_price", description="取消你的股價更新通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_price_alert_autocomplete)
async def cmd_unsub_price(interaction: discord.Interaction, company: str | None = None) -> None:
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="price"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何股價更新通知訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="price")
        await interaction.response.send_message("請從下方選單勾選要取消的股價更新通知：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_price_alert, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 股價更新通知。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的股價更新通知。")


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
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    field_val = price_type.value if price_type else "lastPrice"
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        alert_id = await bot._run_db(
            bot.store.add_target_price_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=comp["_id"],
            company_name=comp.get("companyName", comp["_id"]),
            price_field=field_val,
            direction=direction.value,
            target_price=target_price,
            one_shot=one_shot,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    mode_text = "單次觸發" if one_shot else "持續監控"
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 建立指定價位通知（編號 `#{alert_id}`）：**{comp.get('companyName')}** "
        f"{PRICE_FIELD_LABEL[field_val]} **{DIRECTION_LABEL[direction.value]} `${fmt_num(target_price)}`**（{mode_text}），達標時將 @通知。"
    )


@bot.tree.command(name="unsub_target", description="取消你的指定價位通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(alert_id="選填：從下拉選單選取通知；留空則彈出互動多選選單")
@app_commands.autocomplete(alert_id=channel_target_alert_autocomplete)
async def cmd_unsub_target(interaction: discord.Interaction, alert_id: int | None = None) -> None:
    if alert_id is None:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="target"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何指定價位通知。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="target")
        await interaction.response.send_message("請從下方選單勾選要取消的指定價位通知：", view=view, ephemeral=True)
        return

    removed = await bot._run_db(bot.store.remove_target_price_alert, interaction.channel_id, interaction.user.id, alert_id)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.response.send_message(f"已取消你的指定價位通知 `#{alert_id}`。")
    else:
        await interaction.response.send_message(f"本頻道找不到屬於你的編號 `#{alert_id}` 通知。")


@bot.tree.command(name="sub_orders", description="從選單選取公司，追蹤新掛出的買單／賣單通知（會 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(
    company="從下拉選單選取公司（可輸入關鍵字篩選）",
    order_type="要追蹤的掛單類型（預設同時追蹤買單與賣單）",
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
) -> None:
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company, use_cache=False)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    cid = comp["_id"]
    wtype = order_type.value if order_type else "both"

    # 先取得目前盤面掛單作為基準快照，避免既有舊單立即洗版
    try:
        buy_orders, sell_orders = await asyncio.gather(
            bot.api.get_company_orders(cid, "buy", offset=0, use_cache=False),
            bot.api.get_company_orders(cid, "sell", offset=0, use_cache=False),
        )
        seen_ids = [str(o["_id"]) for o in (buy_orders + sell_orders) if o.get("_id")]
    except Exception:
        seen_ids = []

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_order_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=cid,
            company_name=comp.get("companyName", cid),
            watch_type=wtype,
            seen_order_ids=seen_ids,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot._run_db(bot._record_log_watermark, cid, "order", created_ms=int(time.time() * 1000))
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 新買賣單追蹤"
        f"（追蹤類型：**{ORDER_WATCH_LABEL[wtype]}**），有新掛單時將在本頻道 @通知。"
    )


@bot.tree.command(name="unsub_orders", description="取消你的新買賣單追蹤通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_order_alert_autocomplete)
async def cmd_unsub_orders(interaction: discord.Interaction, company: str | None = None) -> None:
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="order"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何新買賣單追蹤訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="order")
        await interaction.response.send_message("請從下方選單勾選要取消的新買賣單追蹤：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_order_alert, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 新買賣單追蹤通知。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的新買賣單追蹤。")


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
    await interaction.response.defer()
    try:
        items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢新創計畫", exc), ephemeral=True)
        return

    if foundation and foundation.strip():
        raw_q = foundation.strip()
        links = extract_acgn_links(raw_q)
        q = links[0][1] if links else raw_q

        scored: list[tuple[float, int, dict]] = []
        for f in items:
            sc = _score_museum_company_match(f, q)
            if sc > 0:
                total_inv = sum(int(i.get("amount") or 0) for i in (f.get("invest") or []))
                scored.append((sc, total_inv, f))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

        if not scored:
            # 若該新創剛結算成功上市，自動提示已上市
            comp = await bot.api.get_company_detail(q, use_cache=True)
            if comp:
                cname = comp.get("companyName") or q
                await interaction.followup.send(
                    f"新創計畫 **{cname}** 已成功上市！請改用 `/stock` 查詢該公司資料。"
                )
                return
            await interaction.followup.send(f"目前進行中的新創計畫中找不到符合「{raw_q}」的項目。")
            return

        best_score, _, target = scored[0]
        fuzzy_note: str | None = None
        ordered_items = items
        if not links and best_score < 950.0 and len(scored) > 1:
            matched_ids = {str(f.get("_id") or "") for _, _, f in scored}
            ordered_items = [f for _, _, f in scored] + [
                f for f in items if str(f.get("_id") or "") not in matched_ids
            ]
            fuzzy_note = f"模糊搜尋「{raw_q}」共找到 `{len(scored)}` 項相近新創，已顯示最接近結果（可於下方選單切換）："

        uids = {str(f["founder"]) for f in ordered_items[:15] if f.get("founder")}
        founder_map = await _resolve_foundation_user_names(uids)
        embed = await build_foundation_detail_embed(target)
        view = FoundationBrowserView(ordered_items, founder_map, selected_fid=str(target.get("_id") or ""))
        await interaction.followup.send(content=fuzzy_note, embed=embed, view=view)
        return

    if not items:
        await interaction.followup.send("目前沒有進行中的新創計畫。")
        return

    uids = {str(f["founder"]) for f in items[:15] if f.get("founder")}
    founder_map = await _resolve_foundation_user_names(uids)
    embed = await _build_foundations_list_embed(items, founder_map)
    view = FoundationBrowserView(items, founder_map, selected_fid=None)
    await interaction.followup.send(embed=embed, view=view)


@bot.tree.command(name="sub_foundation", description="訂閱本頻道的新創計畫通知（有新公司發起新創時自動 @通知你）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def cmd_sub_foundation(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    try:
        items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
        seen_ids = [str(f["_id"]) for f in items if f.get("_id")]
        for f in items:
            await bot.schedule_foundation_end_check_async(f)
    except Exception:
        items = []
        seen_ids = []

    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_foundation_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            seen_foundation_ids=seen_ids,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.sync_realtime_watchers()
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟本頻道的**新創計畫通知**（目前盤面已有 `{len(items)}` 筆進行中新創計畫），"
        "之後有新公司發起新創、或新創到期結算（成功上市／失敗）時皆會自動 @通知。"
    )


@bot.tree.command(name="unsub_foundation", description="取消本頻道的新創計畫通知")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def cmd_unsub_foundation(interaction: discord.Interaction) -> None:
    removed = await bot._run_db(bot.store.remove_foundation_alert, interaction.channel_id, interaction.user.id)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.response.send_message("已取消你在本頻道的新創計畫通知。")
    else:
        await interaction.response.send_message("你在本頻道尚未訂閱新創計畫通知。", ephemeral=True)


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
    await interaction.response.defer(ephemeral=True)
    try:
        items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=False)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢新創計畫", exc), ephemeral=True)
        return

    raw_q = foundation.strip()
    links = extract_acgn_links(raw_q)
    q = links[0][1] if links else raw_q

    scored: list[tuple[float, int, dict]] = []
    for f in items:
        sc = _score_museum_company_match(f, q)
        if sc > 0:
            total_inv = sum(int(i.get("amount") or 0) for i in (f.get("invest") or []))
            scored.append((sc, total_inv, f))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)

    if not scored:
        try:
            comp = await bot.api.get_company_detail(q, use_cache=True)
        except Exception:
            comp = None
        if comp:
            cname = comp.get("companyName") or q
            await interaction.followup.send(
                f"新創計畫 **{cname}** 已成功上市！請改用 `/sub_price`、`/sub_orders`、`/sub_trades` 或 `/sub_vip` 訂閱該公司。",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            f"目前進行中的新創計畫中找不到符合「{raw_q}」的項目。",
            ephemeral=True,
        )
        return

    target = scored[0][2]
    fid = str(target.get("_id") or "")
    cname = str(target.get("companyName") or fid)
    await open_foundation_invest_setup(
        interaction,
        fid=fid,
        cname=cname,
        foundation=target,
        use_followup=True,
    )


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
    if foundation and foundation.strip():
        raw_q = foundation.strip()
        links = extract_acgn_links(raw_q)
        q = links[0][1] if links else raw_q
        deferred = False
        if bot._get_foundation_invest_lock(q).locked():
            await interaction.response.defer(ephemeral=True)
            deferred = True
        removed, already_settled = await bot.remove_foundation_invest_alert_locked(
            interaction.channel_id,
            interaction.user.id,
            q,
        )
        if not removed and not already_settled:
            subs = await bot._run_db(
                bot.store.list_channel_foundation_invest_alerts,
                interaction.channel_id,
                user_id=interaction.user.id,
            )
            matched = next(
                (s for s in subs if q.lower() in s.company_name.lower() or s.foundation_id == q),
                None,
            )
            if matched:
                if not deferred and bot._get_foundation_invest_lock(matched.foundation_id).locked():
                    await interaction.response.defer(ephemeral=True)
                    deferred = True
                removed, already_settled = await bot.remove_foundation_invest_alert_locked(
                    interaction.channel_id,
                    interaction.user.id,
                    matched.foundation_id,
                )
        if removed:
            msg = "已取消你在本頻道的該項新創投資即時追蹤。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg)
        elif already_settled:
            msg = "⚠️ 該新創剛剛已完成結算；若先前有勾選上市自動轉追蹤，請使用 `/subscriptions` 或 `/unsubscribe` 管理轉換後的訂閱。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        else:
            msg = "你在本頻道尚未追蹤該新創的投資異動。"
            if deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        return

    options = await asyncio.to_thread(
        build_unsubscribe_options,
        bot.store,
        interaction.channel_id,
        interaction.user.id,
        category="foundation_invest",
    )
    if not options:
        await interaction.response.send_message(
            "你在本頻道目前沒有任何新創投資即時追蹤訂閱。",
            ephemeral=True,
        )
        return
    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="foundation_invest",
    )
    await interaction.response.send_message(
        "請勾選要取消的新創投資追蹤（支援多選）：",
        view=view,
        ephemeral=True,
    )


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
    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    cid = comp["_id"]
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_trade_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            company_id=cid,
            company_name=comp.get("companyName", cid),
            min_total=min_total,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot._run_db(bot._record_log_watermark, cid, "trade", created_ms=int(time.time() * 1000))
    await bot.sync_realtime_watchers()
    cond_txt = f"成交總額 ≥ `${fmt_num(min_total)}`" if min_total > 0 else "全部成交"
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{comp.get('companyName')}** 即時成交追蹤（條件：**{cond_txt}**），"
        "有新成交時將透過長連線即時 @通知。"
    )


@bot.tree.command(name="unsub_trades", description="取消你的即時成交追蹤通知（留空將彈出互動多選選單）")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(company="選填：從下拉選單選取公司；留空則彈出互動多選選單")
@app_commands.autocomplete(company=channel_trade_alert_autocomplete)
async def cmd_unsub_trades(interaction: discord.Interaction, company: str | None = None) -> None:
    if not company:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="trade"
        )
        if not options:
            await interaction.response.send_message("你在本頻道沒有任何即時成交追蹤訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="trade")
        await interaction.response.send_message("請從下方選單勾選要取消的即時成交追蹤：", view=view, ephemeral=True)
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    cid = comp["_id"] if comp else company.strip()
    removed = await bot._run_db(bot.store.remove_trade_alert, interaction.channel_id, interaction.user.id, cid)
    if removed:
        await bot.sync_realtime_watchers()
        await interaction.followup.send(f"已取消你的 **{comp.get('companyName') if comp else cid}** 即時成交追蹤。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的即時成交追蹤。")


@bot.tree.command(
    name="market_events",
    description="查看目前股價更新、高價釋股與低量釋股區間倒數及高低價門檻",
)
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def cmd_market_events(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    snap = bot.realtime.get_variables_snapshot()
    if not snap or "recordListPriceBegin" not in snap:
        try:
            snap = await bot.api.get_system_variables(use_cache=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("查詢系統市場排程", exc), ephemeral=True)
            return

    now = time.time()
    embed = discord.Embed(
        title="⚡ ACGN 股市系統排程與門檻",
        url=BASE_URL,
        color=discord.Color.teal(),
    )

    for ev_key in MARKET_EVENT_ORDER:
        meta = MARKET_EVENT_META[ev_key]
        b_sec = _var_unix_sec(snap.get(meta["begin_key"]))
        e_sec = _var_unix_sec(snap.get(meta["end_key"]))
        if b_sec and e_sec:
            if now < b_sec:
                state = f"⏳ 尚未進入區間（<t:{b_sec}:R>開始）"
            elif now <= e_sec:
                state = f"🟢 **已進入隨機觸發區間**（<t:{e_sec}:R>截止）"
            else:
                state = "🔄 等待官方結算更新"
            val = f"<t:{b_sec}:d> <t:{b_sec}:T> ～ <t:{e_sec}:d> <t:{e_sec}:T>\n{state}"
        else:
            val = "尚未取得資料"
        embed.add_field(name=str(meta["label"]), value=val, inline=False)

    high_th = snap.get("highPriceThreshold")
    low_th = snap.get("lowPriceThreshold")
    embed.add_field(name="高價公司價格下限", value=f"`${fmt_num(high_th)}`", inline=True)
    embed.add_field(name="低價公司價格上限", value=f"`${fmt_num(low_th)}`", inline=True)
    _set_timed_footer(embed, "可使用 /sub_market_events 在伺服器頻道開啟即時通知")
    await interaction.followup.send(embed=embed)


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
    mode_val = notify_mode.value if notify_mode else "both"
    eff_lead = int(lead_minutes) if mode_val in ("both", "window_start") else 0
    target_events = list(MARKET_EVENT_ORDER) if event.value == "all" else [event.value]
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_market_event_alerts_batch,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            event_types=target_events,
            notify_mode=mode_val,
            lead_minutes=eff_lead,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.response.send_message(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    await bot.reschedule_market_window_reminders_async(target_events)
    ev_names = "、".join(str(MARKET_EVENT_META[k]["short"]) for k in target_events)
    mode_lbl = MARKET_NOTIFY_MODE_LABEL.get(mode_val, mode_val)
    lead_note = f"，進區間前 **提早 `{eff_lead}` 分鐘** 預警" if eff_lead > 0 else ""
    await interaction.response.send_message(
        f"已為 {interaction.user.mention} 開啟本頻道的系統市場事件通知：**{ev_names}**（模式：`{mode_lbl}`{lead_note}）。"
    )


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
    if event is None:
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, interaction.user.id, category="market"
        )
        if not options:
            await interaction.response.send_message("你在這個頻道目前沒有任何系統市場事件訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="market")
        await interaction.response.send_message("請從下方選單勾選要取消的系統市場事件通知：", view=view, ephemeral=True)
        return

    targets = list(MARKET_EVENT_ORDER) if event.value == "all" else [event.value]
    removed = sum(
        1
        for ev_key in targets
        if await bot._run_db(bot.store.remove_market_event_alert, interaction.channel_id, interaction.user.id, ev_key)
    )
    if removed:
        await bot.reschedule_market_window_reminders_async(targets)
        await interaction.response.send_message(
            f"已為 {interaction.user.mention} 取消 **{removed}** 筆系統市場事件通知。"
        )
    else:
        await interaction.response.send_message("你在這個頻道沒有對應的系統市場事件訂閱。", ephemeral=True)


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
    sc = scope.value
    cfg = await bot._run_db(bot.get_current_intervals)
    poll_min = cfg["vip_watch_min"]

    if sc in ("all_vip", "all_holdings"):
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            scope_lbl = VIP_ALERT_SCOPE_LABEL.get(sc, sc)
            await interaction.response.send_message(
                f"⛔ 訂閱「**{scope_lbl}**」需要先綁定你的 ACGN 帳號，請先使用 `/bind` 完成驗證後再訂閱。\n"
                "（若只想監察特定公司的整體 Lv.5 名單異動，可改選 `指定單一公司` 並填入 `company`。）",
                ephemeral=True,
            )
            return
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_vip_alert,
                channel_id=interaction.channel_id,
                user_id=interaction.user.id,
                scope=sc,
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.response.send_message(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        scope_lbl = VIP_ALERT_SCOPE_LABEL.get(sc, sc)
        await interaction.response.send_message(
            f"已為 {interaction.user.mention} 開啟本頻道的 **VIP 監察通知（{scope_lbl}）**（綁定帳號：**{bound.acgn_user_name}**）。\n"
            f"• 輪詢週期：每 `{poll_min}` 分鐘背景檢查一次（首次將靜默建立基線，不補發歷史通知）\n"
            "• 通知規則：個人實際升級與 **Lv.5 降級**（忽略一般換季降級）、公司整體 Lv.5 名單進出，以及僅當你排在該公司 Lv.5 **第 7 名**時啟用全數 Lv.4 威脅提醒。"
        )
        return

    if not company or not company.strip():
        await interaction.response.send_message(
            "❌ 選擇「**指定單一公司**」時必須指定 `company` 參數，請從下拉選單挑選公司。",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    comp = await bot.api.resolve_company(company)
    if not comp:
        await interaction.followup.send(f"找不到符合「{company}」的公司。")
        return

    cid = str(comp["_id"])
    cname = str(comp.get("companyName") or cid)
    bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
    eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
    try:
        await bot._run_db(
            bot.store.upsert_vip_alert,
            channel_id=interaction.channel_id,
            user_id=interaction.user.id,
            scope="company",
            company_id=cid,
            company_name=cname,
            quota_limit=eff_quota,
        )
    except SubQuotaExceededError as q_exc:
        await interaction.followup.send(
            bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
            ephemeral=True,
        )
        return
    if bound:
        mode_note = (
            f"已綁定 **{bound.acgn_user_name}**：同步追蹤個人實際升級／Lv.5 降級、整體 Lv.5 名單進出，"
            "以及當你排在第 7 名時的專屬全數 Lv.4 威脅提醒。"
        )
    else:
        mode_note = (
            "目前尚未 `/bind`：將監察該公司整體 Lv.5 名單進出異動；"
            "日後完成 `/bind` 即自動啟用個人 VIP 升級／Lv.5 降級與第 7 名專屬 Lv.4 威脅提醒。"
        )
    await interaction.followup.send(
        f"已為 {interaction.user.mention} 開啟 **{cname}** 的 **VIP 監察通知**（每 `{poll_min}` 分鐘檢查，首次靜默建立基線）。\n"
        f"• {mode_note}"
    )


@bot.tree.command(
    name="unsub_vip",
    description="取消你的 VIP 監察通知（留空將彈出互動多選選單）",
)
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.describe(target="選填：從下拉選單選取要取消的 VIP 訂閱；留空則彈出互動多選選單")
@app_commands.autocomplete(target=channel_vip_alert_autocomplete)
async def cmd_unsub_vip(interaction: discord.Interaction, target: str | None = None) -> None:
    if not target or not target.strip():
        options = await asyncio.to_thread(
            build_unsubscribe_options,
            bot.store,
            interaction.channel_id,
            interaction.user.id,
            category="vip",
        )
        if not options:
            await interaction.response.send_message("你在本頻道目前沒有任何 VIP 監察訂閱。", ephemeral=True)
            return
        view = UnsubscribeView(interaction.channel_id, interaction.user.id, options, category="vip")
        await interaction.response.send_message("請從下方選單勾選要取消的 VIP 監察通知：", view=view, ephemeral=True)
        return

    raw = target.strip()
    if raw in ("all_vip", "all_vip:"):
        removed = await bot._run_db(bot.store.remove_vip_alert, interaction.channel_id, interaction.user.id, "all_vip", "")
        if removed:
            await interaction.response.send_message("已取消你在本頻道的 **VIP 監察通知（全部 VIP 公司）**。")
        else:
            await interaction.response.send_message("你在本頻道尚未訂閱「全部 VIP 公司」VIP 監察。", ephemeral=True)
        return

    if raw in ("all_holdings", "all_holdings:"):
        removed = await bot._run_db(bot.store.remove_vip_alert, interaction.channel_id, interaction.user.id, "all_holdings", "")
        if removed:
            await interaction.response.send_message("已取消你在本頻道的 **VIP 監察通知（全部持股公司）**。")
        else:
            await interaction.response.send_message("你在本頻道尚未訂閱「全部持股公司」VIP 監察。", ephemeral=True)
        return

    await interaction.response.defer()
    if raw.startswith("company:"):
        cid = raw.split(":", 1)[1].strip()
        comp = await bot.api.get_company_detail(cid, use_cache=True) if cid else None
    else:
        comp = await bot.api.resolve_company(raw)
        cid = str(comp["_id"]) if comp else raw
    removed = await bot._run_db(bot.store.remove_vip_alert, interaction.channel_id, interaction.user.id, "company", cid)
    if removed:
        cname = str(comp.get("companyName")) if (comp and comp.get("companyName")) else cid
        await interaction.followup.send(f"已取消你的 **{cname}** VIP 監察通知。")
    else:
        await interaction.followup.send("你在本頻道未訂閱該公司的 VIP 監察通知。")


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
    target_uid = interaction.user.id
    target_label: str | None = None
    is_mod_action = False
    is_mod = _is_discord_moderator(interaction.user)

    if member is not None and member.id != interaction.user.id:
        if not is_mod:
            await interaction.response.send_message(
                "⛔ 僅限伺服器管理人員（具備管理員／管理伺服器／管理頻道／管理訊息權限）可取消其他成員的訂閱。",
                ephemeral=True,
            )
            return
        if _is_discord_moderator(member):
            await interaction.response.send_message(
                f"⛔ 無法取消其他管理人員（{member.mention}）的訂閱，僅可取消非管理人員的訂閱。",
                ephemeral=True,
            )
            return
        target_uid = member.id
        target_label = member.display_name
        is_mod_action = True

    # 管理人員未指定 member 時，額外於僅當事人可見的私密選單附上「非管理成員」管理下拉選單
    if is_mod and not is_mod_action:
        await interaction.response.defer(ephemeral=True)
        options = await asyncio.to_thread(build_unsubscribe_options, 
            bot.store, interaction.channel_id, target_uid, category="all"
        )
        mod_member_options = await build_mod_non_admin_member_options(
            bot.store, interaction.guild, interaction.channel_id, interaction.user.id
        )
        if not options and not mod_member_options:
            await interaction.followup.send("你在本頻道目前沒有任何訂閱項目。", ephemeral=True)
            return
        view = UnsubscribeView(
            interaction.channel_id,
            interaction.user.id,
            options,
            category="all",
            target_user_id=target_uid,
            target_label=target_label,
            mod_member_options=mod_member_options,
        )
        prompt = (
            "請從下方選單勾選要取消的訂閱項目（支援一次多選），或使用下方管理選單管理非管理成員："
            if (options and mod_member_options)
            else (
                "🛡️ 管理人員模式：你在本頻道目前無個人訂閱，可從下方選單管理其他非管理成員的訂閱："
                if mod_member_options
                else "請從下方選單勾選要取消的訂閱項目（支援一次多選）："
            )
        )
        await interaction.followup.send(prompt, view=view, ephemeral=True)
        return

    options = await asyncio.to_thread(build_unsubscribe_options, 
        bot.store, interaction.channel_id, target_uid, category="all"
    )
    if not options:
        if is_mod_action:
            await interaction.response.send_message(
                f"<@{target_uid}> 在本頻道目前沒有任何訂閱項目。", ephemeral=True
            )
        else:
            await interaction.response.send_message("你在本頻道目前沒有任何訂閱項目。", ephemeral=True)
        return

    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="all",
        target_user_id=target_uid,
        target_label=target_label,
    )
    prompt = (
        f"🛡️ 管理人員模式：請勾選要替 <@{target_uid}>（{target_label}）取消的訂閱項目（支援一次多選）："
        if is_mod_action
        else "請從下方選單勾選要取消的訂閱項目（支援一次多選）："
    )
    await interaction.response.send_message(
        prompt,
        view=view,
        ephemeral=True,
    )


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
    cat = topic.value if topic is not None else "overview"
    embed = build_help_embed(cat)
    view = HelpCategoryView(interaction.user.id, current_category=cat)
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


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
    chosen_scope = scope.value if scope is not None else ("mine" if interaction.guild_id is None else "channel")
    if chosen_scope == "mine" or interaction.guild_id is None:
        embed = await asyncio.to_thread(
            build_user_cross_channel_embed,
            bot.store,
            interaction.user.id,
        )
        opts = await asyncio.to_thread(
            build_cross_channel_unsubscribe_options,
            bot.store,
            interaction.user.id,
        )
        if opts:
            view = CrossChannelUnsubscribeView(interaction.user.id, opts)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    embed = await asyncio.to_thread(build_subscriptions_embed, bot.store, interaction.channel_id)
    options = await asyncio.to_thread(
        build_unsubscribe_options,
        bot.store,
        interaction.channel_id,
        interaction.user.id,
        category="all",
    )
    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="all",
        refresh_channel_embed=True,
        show_cross_channel_button=True,
    )
    await interaction.response.send_message(embed=embed, view=view)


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
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)

    dead_chs: set[int] = set()
    if prune_dead_channels:
        for ch_id in await bot._run_db(bot.store.list_all_subscribed_channel_ids):
            if bot.get_channel(ch_id) is not None:
                continue
            try:
                await bot.fetch_channel(ch_id)
            except (discord.NotFound, discord.Forbidden):
                dead_chs.add(ch_id)
            except Exception:
                # 暫時性網路錯誤不視為失效頻道
                pass

    try:
        if not dry_run:
            try:
                await bot.run_db_backup(prefix="manual", sync_gcs=False)
            except Exception as pre_opt_exc:
                log.warning("/db_optimize 執行前自動備份失敗: %s", pre_opt_exc)
        stats = await asyncio.to_thread(
            bot.store.optimize_database,
            dead_channel_ids=dead_chs,
            dry_run=dry_run,
        )
        if not dry_run and int(stats["deleted_dead_channel_subs"]) > 0:
            await bot.sync_realtime_watchers()
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("資料庫優化", exc), ephemeral=True)
        return

    before_kb = float(stats["size_before_kb"])
    after_kb = float(stats["size_after_kb"])
    saved_kb = max(0.0, before_kb - after_kb)
    saved_pct = (saved_kb / before_kb * 100.0) if before_kb > 0 else 0.0
    mode_tag = "🔍 [預覽模式 — 未寫入]" if dry_run else "✅ [資料庫優化完成]"

    embed = discord.Embed(
        title=f"🧹 {mode_tag}",
        color=discord.Color.blurple() if dry_run else discord.Color.green(),
    )
    embed.add_field(
        name="健康度與耗時",
        value=(
            f"• 完整性檢查（`quick_check`）：`{stats['integrity']}`\n"
            f"• 執行耗時：`{stats['elapsed_ms']} ms`"
        ),
        inline=False,
    )
    embed.add_field(
        name="檔案空間與壓縮",
        value=(
            f"• 檔案大小：`{before_kb:.1f} KB` → **`{after_kb:.1f} KB`**"
            + (f"（節省 `{saved_kb:.1f} KB` / `{saved_pct:.1f}%`）\n" if not dry_run else "（預覽未執行 VACUUM）\n")
            + f"• 空白頁（freelist）：`{stats['freelist_before']}` → `{stats['freelist_after']}`"
            + (f"｜已確保 `{stats['indexes_ensured']}` 組查詢索引" if not dry_run else "")
        ),
        inline=False,
    )
    action_word = "預計清理" if dry_run else "已清理"
    embed.add_field(
        name=f"{action_word}項目",
        value=(
            f"• 已觸發一次性目標價：`{stats['deleted_triggered_targets']}` 筆\n"
            f"• 過期舊版系統設定鍵：`{stats['deleted_deprecated_meta']}` 筆\n"
            f"• 過期未結算新創快取：`{stats['deleted_stale_foundations']}` 筆\n"
            f"• 修剪過長歷史 ID 快照：`{stats['trimmed_seen_rows']}` 筆\n"
            f"• 無效／孤兒個人名冊設定：`{stats['deleted_orphan_roster_prefs']}` 筆\n"
            f"• 過期通知送達紀錄：`{stats['deleted_old_deliveries']}` 筆\n"
            f"• 過期跨來源掛單關聯：`{stats['deleted_old_order_links']}` 筆\n"
            f"• 超過 180 天每日股價歷史：`{stats['deleted_old_daily_prices']}` 筆\n"
            + (
                f"• 失效頻道幽靈訂閱：`{stats['deleted_dead_channel_subs']}` 筆（`{stats['dead_channels_count']}` 個頻道）"
                if prune_dead_channels
                else "• 失效頻道幽靈訂閱：未啟用掃描（可設 `prune_dead_channels:True`）"
            )
        ),
        inline=False,
    )
    _set_timed_footer(embed)
    await interaction.followup.send(embed=embed, ephemeral=True)


def _read_file_bytes(file_path: str) -> bytes:
    with open(file_path, "rb") as fp:
        return fp.read()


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
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者使用。", ephemeral=True
        )
        return

    await interaction.response.defer(ephemeral=True)
    try:
        info = await bot.run_db_backup(prefix="manual")
        recent = await bot._run_db(bot.store.list_backups)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("建立資料庫熱備份", exc), ephemeral=True)
        return

    size_bytes = int(info["size_bytes"])
    size_kb = size_bytes / 1024.0
    gcs_txt = (
        "✅ 已同步至 GCS"
        if info.get("gcs_synced")
        else (f"⚠️ 同步失敗：`{info.get('gcs_error')}`" if info.get("gcs_enabled") else "未啟用（未設定 `GCS_BACKUP_BUCKET`）")
    )
    recent_lines = [
        f"• `{b['filename']}` ({float(b['size_bytes']) / 1024.0:.1f} KB)"
        for b in recent[:5]
    ]
    embed = discord.Embed(
        title="💾 SQLite 線上熱備份完成",
        color=discord.Color.green(),
    )
    embed.add_field(
        name="本次備份",
        value=(
            f"• 檔名：`{info['filename']}`\n"
            f"• 大小：`{size_kb:.1f} KB`｜已清理舊檔：`{info['pruned']}` 份\n"
            f"• SHA-256：`{str(info['sha256'])[:24]}…`\n"
            f"• 異地同步（GCS）：{gcs_txt}"
        ),
        inline=False,
    )
    embed.add_field(
        name=f"本地最新備份（共 {len(recent)} 份）",
        value="\n".join(recent_lines) if recent_lines else "（無）",
        inline=False,
    )
    _set_timed_footer(embed, "ACGN Stock Bot 資料庫備份")

    file_obj: discord.File | None = None
    if attach_file and size_bytes <= 8 * 1024 * 1024:
        try:
            raw_bytes = await asyncio.to_thread(_read_file_bytes, str(info["path"]))
            file_obj = discord.File(io.BytesIO(raw_bytes), filename=str(info["filename"]))
        except Exception as exc:
            embed.add_field(name="附件提示", value=f"⚠️ 讀取備份附件失敗：{exc}", inline=False)
    elif attach_file:
        embed.add_field(name="附件提示", value="ℹ️ 備份檔超過 8 MB，請直接從 VM `db_backups/` 或 GCS 下載。", inline=False)

    if file_obj is not None:
        await interaction.followup.send(embed=embed, file=file_obj, ephemeral=True)
    else:
        await interaction.followup.send(embed=embed, ephemeral=True)


async def blacklist_user_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """僅限 Bot 擁有者／管理員補全目前已列於黑名單的 User ID。"""
    if not await bot.is_bot_owner(interaction.user.id):
        return []
    q = current.strip().lower()
    entries = await bot._run_db(bot.store.list_blacklisted_users)
    choices: list[app_commands.Choice[str]] = []
    for entry in entries:
        uid_str = str(entry.user_id)
        reason_txt = entry.reason or "未填原因"
        if q and q not in uid_str and q not in reason_txt.lower():
            continue
        user_obj = bot.get_user(entry.user_id)
        name_part = f" ({user_obj.display_name})" if user_obj else ""
        label = f"{uid_str}{name_part}｜{reason_txt}"[:100]
        choices.append(app_commands.Choice(name=label, value=uid_str))
        if len(choices) >= 25:
            break
    return choices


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
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    act = action.value
    if act == "list":
        entries = await bot._run_db(bot.store.list_blacklisted_users)
        if not entries:
            await interaction.response.send_message(
                "📋 目前全域黑名單為空。",
                ephemeral=True,
            )
            return
        lines: list[str] = []
        for idx, entry in enumerate(entries[:25], start=1):
            reason_part = f"｜原因：`{entry.reason}`" if entry.reason else ""
            by_part = f"｜操作：<@{entry.added_by}>" if entry.added_by else ""
            ts_part = f"<t:{int(entry.created_at)}:d>"
            lines.append(f"`{idx}.` <@{entry.user_id}> (`{entry.user_id}`){reason_part}{by_part}（{ts_part}）")
        if len(entries) > 25:
            lines.append(f"…其餘 `{len(entries) - 25}` 位未列出（共 `{len(entries)}` 位）。")
        embed = discord.Embed(
            title=f"🚫 Bot 全域黑名單（共 {len(entries)} 位）",
            description="\n".join(lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    target_id = _parse_discord_user_id(user_id)
    if target_id is None:
        await interaction.response.send_message(
            "❌ 請提供有效的 Discord User ID（純數字 15～22 位，或直接 `@提及` 該使用者）。",
            ephemeral=True,
        )
        return

    if act == "add":
        if bot.user is not None and target_id == bot.user.id:
            await interaction.response.send_message(
                "⛔ 無法將 Bot 本身加入黑名單。",
                ephemeral=True,
            )
            return
        if await bot.is_bot_owner(target_id):
            await interaction.response.send_message(
                "⛔ 無法將 Bot 擁有者／管理員加入黑名單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        clean_reason = (reason or "").strip()[:200]
        is_new, removed_subs = await bot.add_user_to_blacklist_and_sync(
            target_id,
            reason=clean_reason,
            added_by=interaction.user.id,
            clear_subs=clear_subs,
        )

        user_label = f"<@{target_id}> (`{target_id}`)"
        u_obj = bot.get_user(target_id)
        if u_obj is not None:
            user_label = f"<@{target_id}>（{u_obj.display_name} / `{target_id}`）"

        status_title = "🚫 已加入 Bot 全域黑名單" if is_new else "🚫 已更新黑名單備註"
        desc_lines = [
            f"• 對象：{user_label}",
            f"• 生效範圍：跨所有伺服器、私訊與個人安裝（禁止指令、按鈕選單、下拉補全與 `@Bot` 預覽）",
            f"• 原因：`{clean_reason}`" if clean_reason else "• 原因：未填寫",
            (
                f"• 既有訂閱清理：已清除 `{removed_subs}` 筆跨伺服器訂閱"
                if clear_subs
                else "• 既有訂閱清理：未啟用（`clear_subs=False`）"
            ),
        ]
        embed = discord.Embed(
            title=status_title,
            description="\n".join(desc_lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.followup.send(embed=embed, ephemeral=True)
        return

    if act == "remove":
        removed = await bot._run_db(bot.store.remove_blacklisted_user, target_id)
        bot.blacklisted_user_ids.discard(target_id)
        if not removed:
            await interaction.response.send_message(
                f"ℹ️ <@{target_id}> (`{target_id}`) 目前不在黑名單中。",
                ephemeral=True,
            )
            return
        embed = discord.Embed(
            title="✅ 已移出 Bot 全域黑名單",
            description=f"已解除 <@{target_id}> (`{target_id}`) 的封鎖，該使用者現已可正常使用 Bot 功能。",
            color=discord.Color.green(),
        )
        _set_timed_footer(embed)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def bound_account_autocomplete(
    interaction: discord.Interaction,
    current: str,
) -> list[app_commands.Choice[str]]:
    """僅限 Bot 擁有者／管理員補全目前已綁定的 Discord ↔ ACGN 帳號紀錄。"""
    if not await bot.is_bot_owner(interaction.user.id):
        return []
    q = current.strip().lower()
    bindings = await bot._run_db(bot.store.list_bound_accounts)
    choices: list[app_commands.Choice[str]] = []
    for b in bindings:
        did_str = str(b.discord_user_id)
        u_obj = bot.get_user(b.discord_user_id)
        d_name = u_obj.display_name if u_obj else ""
        haystack = f"{b.acgn_user_name} {b.acgn_user_id} {d_name} {did_str}".lower()
        if q and q not in haystack:
            continue
        d_part = f"{d_name} ({did_str})" if d_name else did_str
        label = truncate_label(f"{b.acgn_user_name} ({b.acgn_user_id[:6]}) ↔ {d_part}", 100)
        choices.append(app_commands.Choice(name=label, value=did_str))
        if len(choices) >= 25:
            break
    return choices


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
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_discord_id = _parse_discord_user_id(discord_user_id)
    if target_discord_id is None:
        await interaction.response.send_message(
            "❌ 請提供有效的 Discord User ID（純數字 15～22 位，或直接 `@提及`）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)
    uid = _normalize_user_id_input(acgn_user)
    acgn_name = await _resolve_acgn_account_name(uid)
    if not acgn_name:
        await interaction.followup.send(
            f"❌ 找不到 ACGN 帳號 `{uid}`，請確認 ACGN User ID 或個人頁網址是否正確。",
            ephemeral=True,
        )
        return

    status, conflicts = await bot._run_db(bot.store.force_bind_account, 
        discord_user_id=target_discord_id,
        acgn_user_id=uid,
        acgn_user_name=acgn_name,
        overwrite=overwrite,
    )
    if status != "ok":
        conflict_lines = [
            f"• Discord：<@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ ACGN：**{b.acgn_user_name}** (`{b.acgn_user_id}`)"
            for b in conflicts
        ]
        await interaction.followup.send(
            "⛔ 偵測到既有綁定衝突（未啟用 `overwrite=True`）：\n"
            + "\n".join(conflict_lines)
            + "\n若確認要覆蓋，請將 `overwrite` 設為 `True` 後重新執行。",
            ephemeral=True,
        )
        return

    await bot._run_db(bot.refresh_bound_display_names_sync)

    async with bot.get_bind_user_lock(target_discord_id):
        bot._pending_binds.pop(target_discord_id, None)
    await bot._run_db(bot.store.upsert_user, user_id=uid, name=acgn_name)
    desc_lines = [
        f"• Discord：<@{target_discord_id}> (`{target_discord_id}`)",
        f"• ACGN：**{acgn_name}** (`{uid}`)",
    ]
    if conflicts:
        replaced_txt = "\n".join(
            f"  - <@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ **{b.acgn_user_name}** (`{b.acgn_user_id}`)"
            for b in conflicts
        )
        desc_lines.append(f"• 已覆蓋舊綁定（`{len(conflicts)}` 筆）：\n{replaced_txt}")
    embed = discord.Embed(
        title="🔗 已完成強制帳號綁定",
        description="\n".join(desc_lines),
        color=discord.Color.green(),
    )
    _set_timed_footer(embed)
    await interaction.followup.send(embed=embed, ephemeral=True)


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
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此指令僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    raw = target.strip()
    if not raw:
        await interaction.response.send_message(
            "❌ 請提供要強制解綁的 Discord User ID、@提及，或 ACGN User ID／個人頁網址。",
            ephemeral=True,
        )
        return

    removed_records = []
    discord_id = _parse_discord_user_id(raw)
    if discord_id is not None:
        existing = await bot._run_db(bot.store.get_bound_account, discord_id)
        if existing is not None and (await bot._run_db(bot.store.unbind_account, discord_id)):
            removed_records.append(existing)

    if not removed_records:
        acgn_id = _normalize_user_id_input(raw)
        if acgn_id:
            removed_records = await bot._run_db(bot.store.unbind_by_acgn_user_id, acgn_id)

    if not removed_records:
        await interaction.response.send_message(
            f"ℹ️ 找不到與 `{raw}` 相符的帳號綁定紀錄。",
            ephemeral=True,
        )
        return

    await bot._run_db(bot.refresh_bound_display_names_sync)

    lines = [
        f"• Discord：<@{b.discord_user_id}> (`{b.discord_user_id}`) ↔ ACGN：**{b.acgn_user_name}** (`{b.acgn_user_id}`)"
        for b in removed_records
    ]
    embed = discord.Embed(
        title=f"🔓 已強制解除帳號綁定（共 {len(removed_records)} 筆）",
        description="\n".join(lines),
        color=discord.Color.green(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(embed=embed, ephemeral=True)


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
    await interaction.response.defer()
    try:
        season_doc, report = await bot.api.get_latest_season_report(use_cache=True)
        if not season_doc or not any(report.values()):
            await interaction.followup.send("目前查無可顯示的商業季度報告資料。")
            return

        # 批次解析前 10 名涉及的公司名稱與玩家名稱
        cids = {
            r["companyId"]
            for key in ("price", "profit", "value", "capital")
            for r in report.get(key, [])[:10]
            if r.get("companyId")
        }
        uids = {
            r["userId"]
            for r in report.get("wealth", [])[:10]
            if r.get("userId")
        }

        c_infos, u_infos = await asyncio.gather(
            asyncio.gather(*(bot.api.get_company_info_http(cid) for cid in cids)),
            asyncio.gather(*(bot.api.get_user_info_http(uid) for uid in uids)),
        )
        company_names = {
            cid: (info or {}).get("companyName") or cid[:8]
            for cid, info in zip(cids, c_infos)
        }
        user_names = {}
        for uid, info in zip(uids, u_infos):
            uname = (info or {}).get("name")
            user_names[uid] = uname or uid[:8]
            if uname:
                await bot._run_db(bot.store.upsert_user, user_id=uid, name=uname)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢商業季度報告", exc), ephemeral=True)
        return

    initial_tab = board.value if board else "profit"
    embed = build_season_report_embed(
        season_doc,
        report,
        company_names,
        user_names,
        tab=initial_tab,
    )
    view = SeasonReportView(
        season_doc,
        report,
        company_names,
        user_names,
        active_tab=initial_tab,
    )
    await interaction.followup.send(embed=embed, view=view)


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
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        if round:
            rkey = round.strip()
            round_info = _resolve_museum_round(rounds, rkey)
            if not round_info:
                await interaction.followup.send(f"找不到歷史賽季 `{rkey}`，請從下拉選單選取。")
                return
        else:
            round_info = rounds[0]

        companies, user_map, wealth_data = await asyncio.gather(
            bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
            bot.api.get_museum_round_users(round_info["round"], use_cache=True),
            bot.api.get_museum_round_wealth_rank(round_info["round"], use_cache=True),
        )
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢歷史博物館", exc), ephemeral=True)
        return

    embeds = build_museum_top3_embeds(
        round_info,
        companies,
        sort_key="totalValue",
        user_map=user_map,
        wealth_data=wealth_data,
    )
    view = MuseumTop3View(
        round_info,
        companies,
        active_tab="totalValue",
        user_map=user_map,
        wealth_data=wealth_data,
    )
    await interaction.followup.send(embeds=embeds, view=view)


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
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        query = company.strip()
        url_parsed = extract_museum_company_link(query)
        r_param = (round or "").strip().lower()
        if url_parsed:
            url_rkey, url_cid = url_parsed
            target_rkey = r_param if (r_param and r_param != "all") else url_rkey
            query = url_cid
        else:
            target_rkey = r_param if (r_param and r_param != "all") else None

        # 單一賽季查詢模式
        if target_rkey:
            round_info = _resolve_museum_round(rounds, target_rkey)
            if not round_info:
                await interaction.followup.send(f"找不到歷史賽季 `{target_rkey}`，請從下拉選單選取。")
                return
            companies, user_map = await asyncio.gather(
                bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                bot.api.get_museum_round_users(round_info["round"], use_cache=True),
            )
            exact_by_id = next((c for c in companies if str(c.get("_id") or "") == query), None)
            if exact_by_id:
                cid = str(exact_by_id.get("_id") or "")
                embed = build_museum_company_embed(round_info, exact_by_id, user_map=user_map)
                view = MuseumStockView(
                    round_info,
                    [exact_by_id],
                    user_map=user_map,
                    selected_cid=cid,
                    active_tab="overview",
                )
                await interaction.followup.send(embed=embed, view=view)
                return

            matches = search_museum_companies_fuzzy(companies, query, limit=25)
            if not matches:
                await interaction.followup.send(
                    f"在歷史博物館 **{round_info['title']}**（`{round_info['round']}`）中找不到符合「{query}」的公司。"
                )
                return

            target = matches[0]
            embed = build_museum_company_embed(round_info, target, user_map=user_map)
            view = MuseumStockView(
                round_info,
                matches,
                user_map=user_map,
                selected_cid=str(target.get("_id") or ""),
                active_tab="overview",
            )
            await interaction.followup.send(embed=embed, view=view)
            return

        # 跨全部歷史賽季模糊搜尋模式
        matches = await search_museum_companies_across_rounds(rounds, query, limit=None)
        if not matches:
            await interaction.followup.send(
                f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到符合「{query}」的公司。"
            )
            return

        target = matches[0]
        first_round = target["_roundInfo"]
        user_map = await bot.api.get_museum_round_users(first_round["round"], use_cache=True)
        embed = build_museum_company_embed(first_round, target, user_map=user_map)
        view = MuseumStockView(
            first_round,
            matches,
            user_map=user_map,
            selected_cid=str(target.get("_id") or ""),
            active_tab="overview",
            selected_round=first_round["round"],
        )
        matched_rounds_cnt = len({m["_roundInfo"]["round"] for m in matches})
        content = (
            f"跨賽季共找到 `{len(matches)}` 筆相似公司（涵蓋 `{matched_rounds_cnt}` 個歷史賽季），已顯示最新／最接近結果："
            if len(matches) > 1
            else None
        )
        await interaction.followup.send(content=content, embed=embed, view=view)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢歷史博物館公司", exc), ephemeral=True)
        return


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
    raw_query = (player or "").strip()
    url_rkey: str | None = None
    bound_fallback_name: str | None = None
    is_bound_lookup = False
    from_link_uid = False
    if raw_query:
        parsed_links = extract_acgn_links(raw_query)
        for kind, val in parsed_links:
            if kind == "museum_player":
                url_rkey, raw_query = val.split(":", 1)
                from_link_uid = True
                break
            if kind == "player":
                raw_query = val
                from_link_uid = True
                break
    else:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請輸入歷史玩家名稱／User ID，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        raw_query = bound.acgn_user_id
        bound_fallback_name = bound.acgn_user_name
        is_bound_lookup = True

    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        r_param = (round or "").strip().lower()
        target_rkey = r_param if (r_param and r_param != "all") else url_rkey

        # 單一賽季查詢模式
        if target_rkey:
            round_info = _resolve_museum_round(rounds, target_rkey)
            if not round_info:
                await interaction.followup.send(f"找不到歷史賽季 `{target_rkey}`，請從下拉選單選取。")
                return
            async def _fetch_single_round_users(rk: str) -> dict[str, str]:
                if hasattr(bot.api, "get_museum_round_users_strict"):
                    return await bot.api.get_museum_round_users_strict(rk, use_cache=True)
                return await bot.api.get_museum_round_users(rk, use_cache=True)

            try:
                user_map = await _fetch_single_round_users(round_info["round"])
                if not isinstance(user_map, dict):
                    raise RuntimeError("invalid user_map")
            except Exception:
                await interaction.followup.send(
                    f"⚠️ 歷史博物館 **{round_info['title']}** 的玩家名冊讀取失敗，暫無法確認「`{raw_query}`」的紀錄，請稍後重試。"
                )
                return
            companies, (wealth_data, wealth_failed) = await asyncio.gather(
                bot.api.get_museum_round_companies(round_info["round"], use_cache=True),
                fetch_museum_wealth_rank_checked(bot.api, round_info["round"]),
            )
            wealth_rows = (wealth_data or {}).get("rows") or []
            is_proven_uid = is_bound_lookup or from_link_uid
            if raw_query in user_map:
                raw_matches = [(raw_query, user_map[raw_query])]
            elif is_proven_uid:
                raw_matches = []
            else:
                raw_matches = search_museum_players_fuzzy(user_map, raw_query, wealth_rows=wealth_rows, limit=25)
            if not raw_matches:
                if is_bound_lookup:
                    disp = bound_fallback_name or raw_query
                    await interaction.followup.send(
                        f"在歷史博物館 **{round_info['title']}** 中找不到你綁定的帳號「**{disp}**」（`{raw_query}`）的紀錄。"
                        "若想以名稱搜尋其他同名帳號，請手動輸入 `player` 參數查詢。"
                    )
                else:
                    await interaction.followup.send(
                        f"在歷史博物館 **{round_info['title']}** 中找不到符合「`{raw_query}`」的玩家。"
                    )
                return

            matches = [(round_info, uid, uname) for uid, uname in raw_matches]
            first_uid = matches[0][1]
            player_detail, detail_failed = await fetch_museum_player_detail_checked(
                bot.api, round_info["round"], first_uid
            )
            player_stocks = player_detail.get("stocks") or []
            player_wealth = player_detail.get("wealth") or {}
            embed, total_pages = build_museum_player_embed(
                round_info,
                first_uid,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                active_tab="overview",
                page=0,
                wealth_fetch_failed=wealth_failed,
                detail_fetch_failed=detail_failed,
            )
            view = MuseumPlayerView(
                round_info,
                matches,
                user_map=user_map,
                companies=companies,
                wealth_data=wealth_data,
                player_stocks=player_stocks,
                player_wealth=player_wealth,
                selected_uid=first_uid,
                selected_round=round_info["round"],
                active_tab="overview",
                page=0,
                total_pages=total_pages,
                wealth_fetch_failed=wealth_failed,
                detail_fetch_failed=detail_failed,
            )
            content = (
                f"共找到 `{len(matches)}` 位相近歷史玩家，已顯示最接近結果（可用下方選單切換）："
                if len(matches) > 1
                else None
            )
            await interaction.followup.send(content=content, embed=embed, view=view)
            return

        # 跨全部歷史賽季搜尋模式（已綁定帳號與玩家網址皆僅限精確 UID，並嚴格區分名冊讀取失敗與查無紀錄）
        is_proven_uid = is_bound_lookup or from_link_uid
        search_res = await search_museum_players_across_rounds_with_status(
            rounds,
            raw_query,
            limit=None,
            exact_id_only=is_proven_uid,
        )
        matches = search_res["matches"]
        failed_rounds = search_res["failed_rounds"]
        total_search_rounds = search_res["total_rounds"]
        succeeded_search_rounds = search_res["succeeded_rounds"]
        if not matches:
            if failed_rounds:
                preview = "、".join(failed_rounds[:5])
                if len(failed_rounds) > 5:
                    preview += f" 等 {len(failed_rounds)} 屆"
                if is_bound_lookup:
                    disp = bound_fallback_name or raw_query
                    await interaction.followup.send(
                        f"⚠️ 歷史博物館部分或全部賽季玩家名冊讀取失敗（成功 `{succeeded_search_rounds}/{total_search_rounds}` 屆；失敗：`{preview}`），"
                        f"暫無法確認你綁定的帳號「**{disp}**」（`{raw_query}`）是否存在紀錄，請稍後重試。"
                    )
                else:
                    await interaction.followup.send(
                        f"⚠️ 歷史博物館部分或全部賽季玩家名冊讀取失敗（成功 `{succeeded_search_rounds}/{total_search_rounds}` 屆；失敗：`{preview}`），"
                        f"暫無法確認是否包含「`{raw_query}`」，請稍後重試。"
                    )
            elif is_bound_lookup:
                disp = bound_fallback_name or raw_query
                await interaction.followup.send(
                    f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到你綁定的帳號「**{disp}**」（`{raw_query}`）的紀錄。"
                    "若想以名稱搜尋其他同名帳號，請手動輸入 `player` 參數查詢。"
                )
            else:
                await interaction.followup.send(
                    f"在歷史博物館全部 `{len(rounds)}` 個賽季中皆找不到符合「`{raw_query}`」的玩家。"
                )
            return

        first_round, first_uid, _ = matches[0]
        companies, user_map, (wealth_data, wealth_failed), (player_detail, detail_failed) = await asyncio.gather(
            bot.api.get_museum_round_companies(first_round["round"], use_cache=True),
            bot.api.get_museum_round_users(first_round["round"], use_cache=True),
            fetch_museum_wealth_rank_checked(bot.api, first_round["round"]),
            fetch_museum_player_detail_checked(bot.api, first_round["round"], first_uid),
        )
        player_stocks = player_detail.get("stocks") or []
        player_wealth = player_detail.get("wealth") or {}
        embed, total_pages = build_museum_player_embed(
            first_round,
            first_uid,
            user_map=user_map,
            companies=companies,
            wealth_data=wealth_data,
            player_stocks=player_stocks,
            player_wealth=player_wealth,
            active_tab="overview",
            page=0,
            wealth_fetch_failed=wealth_failed,
            detail_fetch_failed=detail_failed,
        )
        matched_rounds_cnt = len({rinfo["round"] for rinfo, _, _ in matches})
        view = MuseumPlayerView(
            first_round,
            matches,
            user_map=user_map,
            companies=companies,
            wealth_data=wealth_data,
            player_stocks=player_stocks,
            player_wealth=player_wealth,
            selected_uid=first_uid,
            selected_round=first_round["round"],
            active_tab="overview",
            page=0,
            total_pages=total_pages,
            wealth_fetch_failed=wealth_failed,
            detail_fetch_failed=detail_failed,
        )
        content_parts: list[str] = []
        if len(matches) > 1:
            content_parts.append(
                f"跨賽季共找到 `{len(matches)}` 筆相近歷史玩家（涵蓋 `{matched_rounds_cnt}` 個歷史賽季），已顯示最新／最接近結果："
            )
        if failed_rounds:
            preview = "、".join(failed_rounds[:5])
            if len(failed_rounds) > 5:
                preview += f" 等 {len(failed_rounds)} 屆"
            content_parts.append(
                f"⚠️ 注意：另有 `{len(failed_rounds)}/{total_search_rounds}` 屆玩家名冊讀取失敗（`{preview}`），搜尋結果可能不完整。"
            )
        content = "\n".join(content_parts) if content_parts else None
        await interaction.followup.send(content=content, embed=embed, view=view)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢歷史博物館玩家", exc), ephemeral=True)
        return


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
    raw_query = (company or "").strip()
    if not raw_query:
        await interaction.response.send_message("請輸入要查詢歷屆身價編年史的角色／公司名稱。", ephemeral=True)
        return

    url_link = extract_museum_company_link(raw_query)
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        canonical_name = raw_query
        if url_link:
            u_rkey, u_cid = url_link
            r_comps = await bot.api.get_museum_round_companies(u_rkey, use_cache=True)
            hit = next((c for c in (r_comps or []) if str(c.get("_id") or "") == u_cid), None)
            if hit and hit.get("companyName"):
                canonical_name = str(hit["companyName"]).strip()
        else:
            matches = await search_museum_companies_across_rounds(rounds, raw_query, limit=15)
            if matches:
                q_cf = raw_query.casefold()
                exact = next(
                    (c for c in matches if str(c.get("companyName") or "").strip().casefold() == q_cf),
                    None,
                )
                picked = exact or matches[0]
                if picked.get("companyName"):
                    canonical_name = str(picked["companyName"]).strip()

        embed, file, story_data = await build_museum_history_with_data(bot.api, rounds, canonical_name)
        await bot._ensure_storyteller_owners_synced(interaction.user.id)
        if getattr(bot, "storyteller", None) and bot.storyteller.can_use(interaction.user.id):
            story_view = MuseumStoryView(
                kind="history",
                subject=str(story_data.get("canonical_name") or canonical_name),
                payload=build_history_story_payload(story_data),
                storyteller=bot.storyteller,
            )
            await interaction.followup.send(embed=embed, file=file, view=story_view)
        else:
            await interaction.followup.send(embed=embed, file=file)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢角色歷屆身價編年史", exc), ephemeral=True)
        return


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
    raw_query = (player or "").strip()
    bound_fallback_name: str | None = None
    is_bound_lookup = False
    from_link_uid = False
    if raw_query:
        for kind, val in extract_acgn_links(raw_query):
            if kind == "museum_player":
                _, raw_query = val.split(":", 1)
                from_link_uid = True
                break
            if kind == "player":
                raw_query = val
                from_link_uid = True
                break
    else:
        bound = await bot._run_db(bot.store.get_bound_account, interaction.user.id)
        if not bound:
            await interaction.response.send_message(
                "請輸入歷史玩家名稱／User ID，或先使用 `/bind` 綁定自己的 ACGN 帳號。",
                ephemeral=True,
            )
            return
        raw_query = bound.acgn_user_id
        bound_fallback_name = bound.acgn_user_name
        is_bound_lookup = True

    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        target_uid = raw_query
        target_name = bound_fallback_name or ""
        # 僅將已綁定帳號或自玩家網址解析出的 ID 視為明確 UID，全程強制精確 UID 匹配
        is_proven_uid = is_bound_lookup or from_link_uid
        search_res = await search_museum_players_across_rounds_with_status(
            rounds,
            raw_query,
            limit=10,
            exact_id_only=is_proven_uid,
            dedupe_by_uid=True,
        )
        matches = search_res["matches"]
        search_failed_rounds = search_res["failed_rounds"]
        # 若為明確 UID 或跨賽季名冊搜尋有部分失敗，不可把非精確 UID 的單一候選自動視為目標身份
        resolved, candidates = resolve_museum_career_candidates(
            matches,
            raw_query,
            require_exact_uid=(is_proven_uid or bool(search_failed_rounds)),
        )
        needs_confirm = (
            resolved is None
            and (
                len(candidates) > 1
                or (len(candidates) == 1 and bool(search_failed_rounds) and not is_proven_uid)
            )
        )
        if needs_confirm:
            preview_lines = [
                f"• **{uname}**（`{uid}`）"
                for _, uid, uname in candidates[:10]
            ]
            partial_note = ""
            if search_failed_rounds:
                f_preview = "、".join(search_failed_rounds[:5])
                if len(search_failed_rounds) > 5:
                    f_preview += f" 等 {len(search_failed_rounds)} 屆"
                partial_note = (
                    f"\n\n⚠️ 另有 `{len(search_failed_rounds)}/{search_res['total_rounds']}` 屆名冊讀取失敗"
                    f"（`{f_preview}`），候選清單可能不完整（未讀取賽季中可能存在其他同名帳號）。"
                )
            if len(candidates) == 1:
                pick_title = "⚠️ 部分名冊讀取失敗，請確認目標玩家"
                pick_lead = (
                    f"關鍵字 `{raw_query}` 在成功讀取的賽季中僅命中以下 1 位帳號，"
                    "請從下方選單確認是否要查詢此 User ID："
                )
            else:
                pick_title = "🔎 找到多位符合的歷史玩家"
                pick_lead = f"關鍵字 `{raw_query}` 命中了多位不同帳號，請從下方選單確認要查詢的玩家："
            pick_embed = discord.Embed(
                title=pick_title,
                description=pick_lead + "\n\n" + "\n".join(preview_lines) + partial_note,
                color=discord.Color.orange() if len(candidates) == 1 else discord.Color.blurple(),
            )
            pick_view = MuseumCareerSelectView(
                owner_id=interaction.user.id,
                rounds=rounds,
                candidates=candidates,
            )
            await interaction.followup.send(embed=pick_embed, view=pick_view)
            return
        if resolved is None and not candidates and search_failed_rounds and not is_proven_uid:
            f_preview = "、".join(search_failed_rounds[:5])
            if len(search_failed_rounds) > 5:
                f_preview += f" 等 {len(search_failed_rounds)} 屆"
            await interaction.followup.send(
                f"⚠️ 歷史博物館部分或全部賽季玩家名冊讀取失敗（成功 `{search_res['succeeded_rounds']}/{search_res['total_rounds']}` 屆；失敗：`{f_preview}`），"
                f"且在成功讀取的賽季中未命中「`{raw_query}`」，暫無法確認是否有跨賽季參賽紀錄，請稍後重試或貼上玩家網址查詢。",
                ephemeral=True,
            )
            return
        if resolved is not None:
            target_uid, target_name = resolved
        elif not target_name:
            target_name = raw_query

        embed, file, career = await build_museum_career_with_data(
            bot.api,
            rounds,
            target_uid,
            player_name=target_name,
        )
        await bot._ensure_storyteller_owners_synced(interaction.user.id)
        story_view = (
            MuseumStoryView(
                kind="career",
                subject=str(career.get("display_name") or target_name),
                payload=build_career_story_payload(career),
                storyteller=bot.storyteller,
            )
            if (getattr(bot, "storyteller", None) and bot.storyteller.can_use(interaction.user.id))
            else None
        )
        if file is not None and story_view is not None:
            await interaction.followup.send(embed=embed, file=file, view=story_view)
        elif file is not None:
            await interaction.followup.send(embed=embed, file=file)
        elif story_view is not None:
            await interaction.followup.send(embed=embed, view=story_view)
        else:
            await interaction.followup.send(embed=embed)
    except ValueError as exc:
        msg = str(exc)
        if is_bound_lookup and "找不到" in msg:
            disp = bound_fallback_name or raw_query
            msg = (
                f"在歷史博物館中找不到你綁定的帳號「**{disp}**」（`{raw_query}`）的跨賽季參賽紀錄。"
                "若想以名稱搜尋其他同名帳號，請手動輸入 `player` 參數查詢。"
            )
        await interaction.followup.send(msg, ephemeral=True)
        return
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("查詢玩家歷屆生涯戰績牆", exc), ephemeral=True)
        return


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
    chosen_mode = mode.value if mode is not None else GACHA_MODE_ALL
    await interaction.response.defer()
    try:
        rounds = await bot.get_verified_museum_rounds()
        if not rounds:
            await interaction.followup.send("無法取得歷史博物館賽季清單。")
            return

        embed, meta = await draw_museum_gacha(bot.api, rounds, mode=chosen_mode)
        await bot._ensure_storyteller_owners_synced(interaction.user.id)
        view = MuseumGachaView(
            interaction.user.id,
            rounds,
            mode=chosen_mode,
            last_company_name=str(meta.get("company_name") or ""),
            last_meta=meta,
            storyteller=getattr(bot, "storyteller", None),
        )
        await interaction.followup.send(embed=embed, view=view)
    except Exception as exc:
        await interaction.followup.send(_format_safe_error("抽取歷史角色盲盒", exc), ephemeral=True)
        return


@bot.tree.context_menu(name="解析 ACGN 連結")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_parse_acgn_links(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    links = _extract_links_from_message(message)
    if not links:
        await interaction.response.send_message(
            "這則訊息中找不到可解析的 `acgn-stock.com` 或 `museum.acgn-stock.com` 連結（支援主站公司／玩家／新創，以及博物館歷史公司／玩家／賽季頁面）。",
            ephemeral=True,
        )
        return

    await interaction.response.defer()
    embeds, view, notes = await build_acgn_link_previews(
        links,
        requester_id=interaction.user.id,
        max_items=3,
    )
    note_text = "\n".join(f"ℹ️ {n}" for n in notes) if notes else None
    if not embeds:
        await interaction.followup.send(note_text or "無法解析訊息中的 ACGN 連結。", ephemeral=True)
        return

    kwargs: dict = {"embeds": embeds}
    if note_text:
        kwargs["content"] = note_text
    if view is not None:
        kwargs["view"] = view
    await interaction.followup.send(**kwargs)


class BlacklistReasonModal(discord.ui.Modal):
    """透過右鍵／長按「應用程式 → 管理 Bot 黑名單」彈出的封鎖原因輸入視窗。"""

    def __init__(
        self,
        target: discord.abc.User,
        *,
        is_update: bool = False,
        current_reason: str = "",
    ) -> None:
        super().__init__(
            title="✏️ 更新黑名單封鎖原因" if is_update else "🚫 加入 Bot 全域黑名單"
        )
        self.target = target
        self.is_update = is_update
        self.reason_input: discord.ui.TextInput = discord.ui.TextInput(
            label=f"封鎖對象：{target.display_name[:35]}（原因選填）",
            placeholder="輸入封鎖原因備註（最多 200 字，留空亦可）",
            default=current_reason[:200],
            required=False,
            max_length=200,
            style=discord.TextStyle.short,
        )
        self.add_item(self.reason_input)
        self.clear_subs_input: discord.ui.TextInput | None = None
        if not is_update:
            self.clear_subs_input = discord.ui.TextInput(
                label="是否一併清除該使用者跨伺服器既有訂閱？（是／否）",
                placeholder="輸入 是 或 否（預設為 是）",
                default="是",
                required=False,
                max_length=10,
                style=discord.TextStyle.short,
            )
            self.add_item(self.clear_subs_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return

        target_id = int(self.target.id)
        if (bot.user is not None and target_id == bot.user.id) or await bot.is_bot_owner(target_id):
            await interaction.response.send_message(
                "⛔ 無法將 Bot 或 Bot 擁有者／管理員加入黑名單。",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)
        clean_reason = str(self.reason_input.value or "").strip()[:200]
        clear_subs = (
            _parse_yes_no_flag(str(self.clear_subs_input.value or ""), default=True)
            if self.clear_subs_input is not None
            else False
        )
        is_new, removed_subs = await bot.add_user_to_blacklist_and_sync(
            target_id,
            reason=clean_reason,
            added_by=interaction.user.id,
            clear_subs=clear_subs,
        )

        user_label = f"<@{target_id}>（{self.target.display_name} / `{target_id}`）"
        status_title = "🚫 已加入 Bot 全域黑名單" if is_new else "🚫 已更新黑名單備註"
        desc_lines = [
            f"• 對象：{user_label}",
            "• 生效範圍：跨所有伺服器、私訊與個人安裝（禁止指令、按鈕選單、下拉補全與 `@Bot` 預覽）",
            f"• 原因：`{clean_reason}`" if clean_reason else "• 原因：未填寫",
        ]
        if not self.is_update:
            desc_lines.append(
                f"• 既有訂閱清理：已清除 `{removed_subs}` 筆跨伺服器訂閱"
                if clear_subs
                else "• 既有訂閱清理：未啟用（保留既有訂閱）"
            )
        embed = discord.Embed(
            title=status_title,
            description="\n".join(desc_lines),
            color=discord.Color.red(),
        )
        _set_timed_footer(embed)
        await interaction.followup.send(embed=embed, ephemeral=True)


class BlacklistManageView(discord.ui.View):
    """對象已在黑名單中時，提供一鍵移出或修改原因的私密管理面板。"""

    def __init__(self, target: discord.abc.User, current_reason: str = "") -> None:
        super().__init__(timeout=180)
        self.target = target
        self.current_reason = current_reason

    @discord.ui.button(label="✏️ 修改原因", style=discord.ButtonStyle.secondary, row=0)
    async def edit_reason_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(
            BlacklistReasonModal(
                self.target,
                is_update=True,
                current_reason=self.current_reason,
            )
        )

    @discord.ui.button(label="✅ 移出黑名單", style=discord.ButtonStyle.success, row=0)
    async def remove_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        target_id = int(self.target.id)
        removed = await bot._run_db(bot.store.remove_blacklisted_user, target_id)
        bot.blacklisted_user_ids.discard(target_id)
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True
        if removed:
            embed = discord.Embed(
                title="✅ 已移出 Bot 全域黑名單",
                description=f"已解除 <@{target_id}>（{self.target.display_name} / `{target_id}`）的封鎖，該使用者現已可正常使用 Bot 功能。",
                color=discord.Color.green(),
            )
        else:
            embed = discord.Embed(
                title="ℹ️ 目前不在黑名單中",
                description=f"<@{target_id}> (`{target_id}`) 先前已被移出黑名單。",
                color=discord.Color.blurple(),
            )
        _set_timed_footer(embed)
        await interaction.response.edit_message(embed=embed, view=self)

@bot.tree.context_menu(name="管理 Bot 黑名單")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_manage_blacklist(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_id = int(member.id)
    if bot.user is not None and target_id == bot.user.id:
        await interaction.response.send_message(
            "⛔ 無法將 Bot 本身加入黑名單。",
            ephemeral=True,
        )
        return
    if await bot.is_bot_owner(target_id):
        await interaction.response.send_message(
            "⛔ 無法將 Bot 擁有者／管理員加入黑名單。",
            ephemeral=True,
        )
        return

    existing = await bot._run_db(bot.store.get_blacklisted_user, target_id)
    if existing is None:
        await interaction.response.send_modal(BlacklistReasonModal(member))
        return

    reason_txt = f"`{existing.reason}`" if existing.reason else "未填寫"
    by_txt = f"<@{existing.added_by}>" if existing.added_by else "未知"
    embed = discord.Embed(
        title="🚫 此使用者已在 Bot 全域黑名單中",
        description=(
            f"• 對象：<@{target_id}>（{member.display_name} / `{target_id}`）\n"
            f"• 原因：{reason_txt}\n"
            f"• 操作者：{by_txt}（<t:{int(existing.created_at)}:f>）\n\n"
            "可點擊下方按鈕移出黑名單或修改封鎖原因。"
        ),
        color=discord.Color.red(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(
        embed=embed,
        view=BlacklistManageView(member, current_reason=existing.reason),
        ephemeral=True,
    )


class ForceUnbindConfirmView(discord.ui.View):
    """透過右鍵／長按「應用程式 → 強制解除 ACGN 綁定」彈出的二次確認面板。"""

    def __init__(
        self,
        target: discord.abc.User,
        acgn_user_id: str,
        acgn_user_name: str,
        expected_updated_at: float,
    ) -> None:
        super().__init__(timeout=120)
        self.target = target
        self.acgn_user_id = acgn_user_id
        self.acgn_user_name = acgn_user_name
        self.expected_updated_at = float(expected_updated_at)

    def _disable_all(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True

    @discord.ui.button(label="❌ 取消", style=discord.ButtonStyle.secondary, row=0)
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        self._disable_all()
        await interaction.response.edit_message(
            content="已取消強制解綁操作。",
            embed=None,
            view=self,
        )

    @discord.ui.button(label="🔓 確認強制解綁", style=discord.ButtonStyle.danger, row=0)
    async def confirm_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message(
                "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
                ephemeral=True,
            )
            return
        target_id = int(self.target.id)
        status, current_binding = await bot._run_db(
            bot.store.unbind_account_if_matches,
            target_id,
            self.acgn_user_id,
            self.expected_updated_at,
        )
        if status == "deleted":
            await bot._run_db(bot.refresh_bound_display_names_sync)
        self._disable_all()
        if status == "deleted":
            embed = discord.Embed(
                title="🔓 已強制解除帳號綁定",
                description=(
                    f"• Discord：<@{target_id}>（{self.target.display_name} / `{target_id}`）\n"
                    f"• ACGN：**{self.acgn_user_name}** (`{self.acgn_user_id}`)"
                ),
                color=discord.Color.green(),
            )
        elif status == "changed" and current_binding is not None:
            embed = discord.Embed(
                title="⚠️ 綁定資料已變更，未執行解除",
                description=(
                    f"<@{target_id}>（{self.target.display_name} / `{target_id}`）的綁定在此面板等待期間已更新，已自動取消本次操作以避免誤刪新綁定。\n\n"
                    f"• 面板原顯示：**{self.acgn_user_name}** (`{self.acgn_user_id}`)\n"
                    f"• 目前最新綁定：**{current_binding.acgn_user_name}** (`{current_binding.acgn_user_id}`)\n\n"
                    "若仍需解除最新綁定，請重新執行「強制解除 ACGN 綁定」。"
                ),
                color=discord.Color.orange(),
            )
        else:
            embed = discord.Embed(
                title="ℹ️ 目前已無綁定紀錄",
                description=f"<@{target_id}> (`{target_id}`) 先前已解除綁定。",
                color=discord.Color.blurple(),
            )
        _set_timed_footer(embed)
        await interaction.response.edit_message(embed=embed, view=self)

@bot.tree.context_menu(name="強制解除 ACGN 綁定")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def ctx_force_unbind(
    interaction: discord.Interaction,
    member: discord.User,
) -> None:
    if not await bot.is_bot_owner(interaction.user.id):
        await interaction.response.send_message(
            "⛔ 此功能僅限 Bot 擁有者／管理員使用。",
            ephemeral=True,
        )
        return

    target_id = int(member.id)
    existing = await bot._run_db(bot.store.get_bound_account, target_id)
    if existing is None:
        await interaction.response.send_message(
            f"ℹ️ <@{target_id}>（{member.display_name} / `{target_id}`）目前尚未綁定任何 ACGN 帳號。",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title="⚠️ 確認強制解除 ACGN 帳號綁定？",
        description=(
            f"• Discord：<@{target_id}>（{member.display_name} / `{target_id}`）\n"
            f"• 已綁定 ACGN：**{existing.acgn_user_name}** (`{existing.acgn_user_id}`)\n"
            f"• 綁定時間：<t:{int(existing.updated_at)}:f>\n\n"
            "解除後該 ACGN 帳號將可重新被綁定。"
        ),
        color=discord.Color.orange(),
    )
    _set_timed_footer(embed)
    await interaction.response.send_message(
        embed=embed,
        view=ForceUnbindConfirmView(member, existing.acgn_user_id, existing.acgn_user_name, existing.updated_at),
        ephemeral=True,
    )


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



def _extract_message_acgn_target(
    message: discord.Message,
    *,
    company_catalog: list[dict] | None = None,
) -> tuple[str, str] | None:
    """從 Discord 訊息（文字、連結、Embeds）偵測第一個 ACGN 公司或新創標的，回傳 ('company'|'foundation', id_or_name)。"""
    # 1) 先用現有訊息連結抽取器（含 content 與 embeds 內網址）
    for kind, ident in _extract_links_from_message(message):
        if kind in ("company", "foundation") and str(ident).strip():
            return (str(kind), str(ident).strip())

    # 2) 掃描 embeds 的 url / title / description / fields
    text_chunks: list[str] = []
    if getattr(message, "content", None):
        text_chunks.append(str(message.content))
    for emb in (getattr(message, "embeds", None) or ()):
        if getattr(emb, "url", None):
            for kind, ident in extract_acgn_links(str(emb.url)):
                if kind in ("company", "foundation") and str(ident).strip():
                    return (str(kind), str(ident).strip())
        for attr in ("title", "description"):
            val = getattr(emb, attr, None)
            if val:
                text_chunks.append(str(val))
                for kind, ident in extract_acgn_links(str(val)):
                    if kind in ("company", "foundation") and str(ident).strip():
                        return (str(kind), str(ident).strip())
        for fld in (getattr(emb, "fields", None) or ()):
            fval = fld.get("value") if isinstance(fld, dict) else getattr(fld, "value", None)
            if fval:
                text_chunks.append(str(fval))
                for kind, ident in extract_acgn_links(str(fval)):
                    if kind in ("company", "foundation") and str(ident).strip():
                        return (str(kind), str(ident).strip())

    # 3) Fallback：以公司選單快取名稱比對（最長名稱優先，至少 2 字）
    catalog = company_catalog if company_catalog is not None else getattr(bot, "company_catalog", [])
    combined = "\n".join(text_chunks)
    if combined and catalog:
        candidates = sorted(
            (
                (str(c.get("companyName") or "").strip(), str(c.get("_id") or "").strip())
                for c in catalog
                if str(c.get("companyName") or "").strip() and str(c.get("_id") or "").strip()
            ),
            key=lambda x: len(x[0]),
            reverse=True,
        )
        for cname, cid in candidates:
            if len(cname) >= 2 and cname in combined:
                return ("company", cid)
    return None


class QuickSubscribeCompanyView(discord.ui.View):
    """訊息右鍵「快速訂閱此訊息標的」的公司一鍵訂閱面板（僅呼叫者可操作）。"""

    def __init__(
        self,
        *,
        owner_id: int,
        channel_id: int,
        company_id: str,
        company_name: str,
        last_price: int | None = None,
        list_price: int | None = None,
    ) -> None:
        super().__init__(timeout=180)
        self.owner_id = int(owner_id)
        self.channel_id = int(channel_id)
        self.company_id = str(company_id)
        self.company_name = str(company_name)
        self.last_price = last_price
        self.list_price = list_price

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("⛔ 此快速訂閱面板僅限開啟者本人操作。", ephemeral=True)
            return False
        if bot.is_blacklisted(interaction.user.id) and not await bot.is_bot_owner(interaction.user.id):
            await interaction.response.send_message("⛔ 您目前位於黑名單中，無法設定推播訂閱。", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="📈 訂閱股價變動", style=discord.ButtonStyle.primary, row=0)
    async def btn_sub_price(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_price_alert,
                channel_id=self.channel_id,
                user_id=interaction.user.id,
                company_id=self.company_id,
                company_name=self.company_name,
                last_price=self.last_price,
                list_price=self.list_price,
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.response.send_message(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        await bot.sync_realtime_watchers()
        await interaction.response.send_message(
            f"✅ 已於本頻道為您開啟 **{self.company_name}** 的**股價變動即時通知**。",
            ephemeral=True,
        )

    @discord.ui.button(label="📋 訂閱新掛單", style=discord.ButtonStyle.secondary, row=0)
    async def btn_sub_orders(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_order_alert,
                channel_id=self.channel_id,
                user_id=interaction.user.id,
                company_id=self.company_id,
                company_name=self.company_name,
                watch_type="both",
                seen_order_ids=[],
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.response.send_message(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        await bot.sync_realtime_watchers()
        await interaction.response.send_message(
            f"✅ 已於本頻道為您開啟 **{self.company_name}** 的**新掛單追蹤（買／賣單）**。",
            ephemeral=True,
        )

    @discord.ui.button(label="🤝 訂閱即時成交", style=discord.ButtonStyle.secondary, row=0)
    async def btn_sub_trades(self, interaction: discord.Interaction, _button: discord.ui.Button) -> None:
        if not await self._guard(interaction):
            return
        eff_quota = await bot.get_effective_sub_quota(interaction.user.id)
        try:
            await bot._run_db(
                bot.store.upsert_trade_alert,
                channel_id=self.channel_id,
                user_id=interaction.user.id,
                company_id=self.company_id,
                company_name=self.company_name,
                min_total=0,
                quota_limit=eff_quota,
            )
        except SubQuotaExceededError as q_exc:
            await interaction.response.send_message(
                bot.format_sub_quota_error(q_exc.sub_type, q_exc.current, q_exc.limit),
                ephemeral=True,
            )
            return
        await bot._run_db(bot._record_log_watermark, self.company_id, "trade", created_ms=int(time.time() * 1000))
        await bot.sync_realtime_watchers()
        await interaction.response.send_message(
            f"✅ 已於本頻道為您開啟 **{self.company_name}** 的**即時成交追蹤**。",
            ephemeral=True,
        )


@bot.tree.context_menu(name="查詢 ACGN 玩家檔案")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_lookup_player_profile(
    interaction: discord.Interaction,
    user: discord.User,
) -> None:
    bound = await bot._run_db(bot.store.get_bound_account, user.id)
    if not bound:
        await interaction.response.send_message(
            f"ℹ️ {user.mention} 尚未綁定 ACGN 帳號，無法查詢玩家檔案。",
            ephemeral=True,
        )
        return
    await interaction.response.defer(ephemeral=True)
    try:
        embed, err = await build_holdings_embed(
            bot.api,
            bot.store,
            bound.acgn_user_id,
            limit=10,
            viewer_discord_id=interaction.user.id,
        )
    except Exception:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] 右鍵查詢玩家檔案失敗 (discord_uid=%s)", err_id, user.id)
        await interaction.followup.send(
            f"查詢玩家資料時發生錯誤，請稍後再試（錯誤代碼：`{err_id}`）。",
            ephemeral=True,
        )
        return
    if not embed:
        await interaction.followup.send(err or "無法取得該玩家資料。", ephemeral=True)
        return
    await interaction.followup.send(
        embed=embed,
        view=HoldingsActionView(bound.acgn_user_id, limit=10, ephemeral=True),
        ephemeral=True,
    )


@bot.tree.context_menu(name="管理此成員本頻道訂閱")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
async def ctx_manage_member_channel_subs(
    interaction: discord.Interaction,
    member: discord.Member,
) -> None:
    if interaction.guild_id is None or interaction.channel_id is None:
        await interaction.response.send_message("⛔ 此功能僅限伺服器頻道內使用。", ephemeral=True)
        return
    is_owner = await bot.is_bot_owner(interaction.user.id)
    is_mod = _is_discord_moderator(interaction.user)
    if not is_owner and not is_mod:
        await interaction.response.send_message(
            "⛔ 僅限伺服器管理員／頻道管理員或 Bot 擁有者可管理其他成員的頻道訂閱。",
            ephemeral=True,
        )
        return
    if not is_owner and member.id != interaction.user.id and _is_discord_moderator(member):
        await interaction.response.send_message(
            "⛔ 無法跨權管理同為管理人員的成員訂閱。",
            ephemeral=True,
        )
        return

    options = await asyncio.to_thread(
        build_unsubscribe_options,
        bot.store,
        interaction.channel_id,
        member.id,
        category="all",
    )
    if not options:
        await interaction.response.send_message(
            f"ℹ️ {member.mention} 目前在本頻道沒有任何有效訂閱。",
            ephemeral=True,
        )
        return
    embed = discord.Embed(
        title=f"🛡️ 管理成員本頻道訂閱 — {member.display_name}",
        color=discord.Color.orange(),
        description=f"{member.mention} 目前在本頻道共有 **`{len(options)}`** 筆訂閱，請於下方選取要代為取消的項目。",
    )
    _set_timed_footer(embed, "ACGN Stock Bot 頻道訂閱管理")
    view = UnsubscribeView(
        interaction.channel_id,
        interaction.user.id,
        options,
        category="all",
        target_user_id=member.id,
        target_label=member.display_name,
    )
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


@bot.tree.context_menu(name="查看此訊息股價圖表")
@app_commands.allowed_installs(guilds=True, users=True)
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_view_message_chart(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    target = _extract_message_acgn_target(message)
    if not target or target[0] != "company":
        await interaction.response.send_message(
            "ℹ️ 這則訊息中找不到可辨識的 ACGN 上市公司連結或名稱。",
            ephemeral=True,
        )
        return
    _, cid = target
    await interaction.response.defer(ephemeral=True)
    try:
        data = await bot.api.resolve_company(cid)
        if not data:
            await interaction.followup.send("找不到對應的公司資料，可能已下市或屬於上一賽季。", ephemeral=True)
            return
        embed, file = await build_company_chart_message(
            bot.api,
            data,
            chart_type="line",
            timeframe="24h",
            store=bot.store,
        )
        view = CompanyChartView(
            company_id=str(data["_id"]),
            requester_id=interaction.user.id,
            chart_type="line",
            timeframe="24h",
        )
        await interaction.followup.send(embed=embed, file=file, view=view, ephemeral=True)
    except Exception as exc:
        err_id = f"ERR-{secrets.token_hex(3).upper()}"
        log.exception("[%s] 右鍵查看股價圖表失敗 (cid=%s): %s", err_id, cid, exc)
        await interaction.followup.send(f"產生圖表失敗，請稍後再試（錯誤代碼：`{err_id}`）。", ephemeral=True)


@bot.tree.context_menu(name="快速訂閱此訊息標的")
@app_commands.allowed_installs(guilds=True, users=False)
@app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
@app_commands.checks.cooldown(1, 5.0)
async def ctx_quick_subscribe_message_target(
    interaction: discord.Interaction,
    message: discord.Message,
) -> None:
    if interaction.guild_id is None or interaction.channel_id is None:
        await interaction.response.send_message("⛔ 快速訂閱僅支援於伺服器頻道內使用。", ephemeral=True)
        return
    target = _extract_message_acgn_target(message)
    if not target:
        await interaction.response.send_message(
            "ℹ️ 這則訊息中找不到可辨識的 ACGN 公司或新創連結／名稱。",
            ephemeral=True,
        )
        return
    kind, ident = target
    await interaction.response.defer(ephemeral=True)
    if kind == "foundation":
        fdoc = None
        try:
            items = await bot.api.get_foundation_list(keyword="", offset=0, use_cache=True)
            for item in items:
                if str(item.get("_id") or "") == ident:
                    fdoc = item
                    break
        except Exception:
            fdoc = None
        cname = str((fdoc or {}).get("companyName") or ident)
        await open_foundation_invest_setup(
            interaction,
            fid=ident,
            cname=cname,
            foundation=fdoc,
            use_followup=True,
        )
        return

    comp = await bot.api.resolve_company(ident, use_cache=False)
    if not comp:
        await interaction.followup.send("找不到對應的公司資料，可能已下市或屬於上一賽季。", ephemeral=True)
        return
    cid = str(comp["_id"])
    cname = str(comp.get("companyName") or cid)
    embed = discord.Embed(
        title=f"⚡ 快速訂閱 — {cname}",
        color=discord.Color.blurple(),
        description=(
            f"請點選下方按鈕，即可在本頻道一鍵訂閱 **{cname}** 的即時推播通知：\n"
            f"• 最新成交價：`{fmt_num(comp.get('lastPrice'))}`｜參考價：`{fmt_num(comp.get('listPrice'))}`"
        ),
    )
    _set_timed_footer(embed, "ACGN Stock Bot 快速訂閱")
    view = QuickSubscribeCompanyView(
        owner_id=interaction.user.id,
        channel_id=interaction.channel_id,
        company_id=cid,
        company_name=cname,
        last_price=comp.get("lastPrice"),
        list_price=comp.get("listPrice"),
    )
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)


if __name__ == "__main__":
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        raise SystemExit("請先設定環境變數 DISCORD_BOT_TOKEN（或在 .env 中填入）。")
    bot.run(token)
