"""ACGNStockBot 內部 Mixin 共享之純型別主機契約（零執行期相依）。

僅供各領域 Mixin 於 ``if TYPE_CHECKING:`` 區塊內引用，嚴禁在執行期加入任何
``ACGNStockBot`` 繼承鏈（MRO）或反向匯入 ``bot.py``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Protocol, TypeVar

if TYPE_CHECKING:
    import asyncio
    import threading
    import discord

_T = TypeVar("_T")


class BotHost(Protocol):
    """ACGNStockBot 提供給各執行期 Mixin 存取的欄位與跨模組方法契約。"""

    # 核心相依與狀態屬性
    store: Any
    api: Any
    realtime: Any
    tree: Any
    started_at: float
    _discord_ready: bool
    _health_file: str
    _restart_marker_path: str
    _owner_ids: set[int] | None
    _db_backup_lock: asyncio.Lock | None
    _bg_tasks: set[asyncio.Task[Any]]
    _prev_alive_ts_raw: str | None
    _prev_boot_id: str | None
    _prev_git_sha: str | None
    _prev_shutdown_clean: str | None
    _prev_shutdown_reason: str | None
    _shutdown_signal_name: str
    _sigterm_triggered: bool
    museum_rounds: list[dict]
    _museum_rounds_from_preload: bool
    _museum_migration_lock: asyncio.Lock | None
    _museum_cache_lock: asyncio.Lock | None
    _museum_prefetch_task: asyncio.Task | None
    _museum_prefetch_state: str
    company_catalog: list[dict]
    _persisted_company_catalog: list[dict] | None
    _round_next_wake_ts: float | None
    _round_next_event_label: str
    _new_round_unsub_flush_lock: asyncio.Lock | None
    _last_ddp_disconnect_notice_ts: float
    _last_ddp_disconnect_retry_ts: float
    _ddp_disconnect_generation: int
    _ddp_disconnect_in_flight_gen: int | None
    _ddp_disconnect_grace_task: asyncio.Task | None
    _ddp_disconnect_grace_gen: int | None
    _ddp_disconnect_started_mono: float
    _ddp_disconnect_latest_reason: str
    _ddp_disconnect_latest_retry_sec: float
    _ddp_disconnect_in_flight_future: asyncio.Future[bool] | None
    _ddp_recovery_tasks: set[asyncio.Task]
    _ddp_disconnect_grace_config_version: int
    _ddp_disconnect_grace_latest_sec: int | None
    _last_ddp_partial_failure_notice_ts: float
    _ddp_partial_failure_generation: int
    _ddp_sync_pending_since_mono: float
    _ddp_sync_stalled_alerted: bool
    _last_ddp_sync_stalled_notice_ts: float
    _last_ddp_sync_stalled_log_ts: float
    _last_rate_limit_notice_ts: dict[str, float]
    storyteller: Any
    blacklisted_user_ids: set[int]
    fsc_member_ids: set[str]
    user_roles_map: dict[str, list[str]]
    bound_display_names: dict[str, str]
    _recent_order_fingerprints: list[dict[str, Any]]
    _company_price_locks: dict[str, asyncio.Lock]
    _delivery_lock_stripes: tuple[asyncio.Lock, ...]
    _user_delivery_lock_stripes: tuple[asyncio.Lock, ...]
    _market_window_tasks: dict[tuple[str, int], asyncio.Task]
    _last_notified_market_begin: dict[str, int]
    _last_delivery_prune_ts: float
    _watchers_sync_dirty: bool
    _foundation_snapshots_restore_pending: bool
    _foundation_end_tasks: dict[str, asyncio.Task]
    _in_flight_events: set[str]
    _foundation_invest_lock_stripes: tuple[asyncio.Lock, ...]
    _settled_foundation_ids: set[str]
    _foundation_snapshots_dirty: bool
    _foundation_snapshots_pending_upserts: dict[str, list[dict]]
    _foundation_snapshots_pending_removals: set[str]
    _foundation_sub_baselines: dict[str, dict[str, list[dict]]]

    # 背景排程 Loop 描述器
    daily_db_backup_loop: Any
    refresh_company_catalog_loop: Any
    refresh_rank_users_loop: Any
    scheduled_push_loop: Any
    ddp_sync_watchdog_loop: Any
    vip_watch_loop: Any

    # 共用核心方法
    async def _run_db(self, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T: ...
    def get_current_intervals(self) -> dict[str, int]: ...
    def apply_loop_intervals(self, cfg: dict[str, int]) -> dict[str, int]: ...
    async def is_bot_owner(self, user_id: int, *, force_refresh: bool = False) -> bool: ...
    def is_blacklisted(self, user_id: int) -> bool: ...
    def acquire_bind_inflight_ref(self, *, discord_user_id: int | None = None, acgn_user_id: str | None = None) -> None: ...
    def release_bind_inflight_ref(self, *, discord_user_id: int | None = None, acgn_user_ids: tuple[str, ...] | list[str] = ()) -> None: ...
    async def sync_realtime_watchers(self) -> None: ...
    async def get_effective_sub_quota(
        self, user_id: int, *, quota_override: int | None = None
    ) -> int: ...
    async def _refresh_company_catalog_once(self) -> int: ...
    def _upsert_company_in_catalog(self, company: dict) -> None: ...
    def _record_subscriber_start_watermarks(
        self,
        cid: str,
        kind: str,
        rules: dict[tuple[int, int], Any],
        start_ms: int,
        *,
        advance_company_if_empty: bool = False,
    ) -> None: ...
    def _load_json_meta(self, key: str) -> list[dict[str, Any]]: ...
    def _save_json_meta(self, key: str, items: list[dict[str, Any]]) -> bool: ...
    def _get_meta_json_lock(self) -> threading.Lock: ...
    async def _cleanup_dead_channels(
        self,
        channel_ids: list[int] | set[int] | tuple[int, ...],
        *,
        reason: str,
    ) -> int: ...
    def _get_db_backup_lock(self) -> asyncio.Lock: ...

    @staticmethod
    def _get_env_owner_ids() -> set[int]: ...

    def _get_ddp_disconnect_grace_sec(self) -> int: ...
    def _is_ddp_recovery_valid(self, expected_gen: int) -> bool: ...
    async def _retry_dirty_realtime_watchers_if_needed(self) -> bool: ...
    async def _retry_foundation_invest_snapshots_if_needed(self) -> bool: ...
    def _write_health_status(self, *, discord_ready: bool | None = None) -> None: ...
    async def _record_backup_health(
        self,
        *,
        ok: bool,
        detail: str = "",
        scope: str = "all",
        gcs_synced: bool = False,
    ) -> None: ...
    def get_system_notify_config(self) -> dict[str, Any] | None: ...
    def set_system_notify_config(
        self, channel_id: int | None, user_id: int | None = None
    ) -> None: ...
    async def _send_system_status_notice(
        self,
        embed: discord.Embed,
        timeout: float = 8.0,
        *,
        ddp_recovery_expected_gen: int | None = None,
    ) -> bool: ...
    async def _notify_owners_dm(self, embed: discord.Embed) -> None: ...
    async def run_db_backup(
        self,
        *,
        prefix: str = "daily",
        sync_gcs: bool = True,
        sync_gcs_in_background: bool = False,
    ) -> dict[str, Any]: ...
    async def get_verified_museum_rounds(
        self, *, timeout: float | None = None
    ) -> list[dict[str, Any]]: ...
    async def _check_and_run_museum_refresh(self, *, force: bool = False) -> bool: ...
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
    ) -> tuple[discord.Message | None, str]: ...
    def reschedule_ddp_disconnect_grace_timer(self, grace_sec: int) -> bool: ...
    def get_channel(self, id: int, /) -> Any: ...
    async def fetch_channel(self, channel_id: int, /) -> Any: ...
    def get_user(self, id: int, /) -> Any: ...
    async def fetch_user(self, user_id: int, /) -> Any: ...
    async def wait_until_ready(self) -> None: ...
    def is_ready(self) -> bool: ...
    def is_closed(self) -> bool: ...
