"""ACGNStockBot 內部 Mixin 共享之純型別主機契約（零執行期相依）。

僅供各領域 Mixin 於 ``if TYPE_CHECKING:`` 區塊內引用，嚴禁在執行期加入任何
``ACGNStockBot`` 繼承鏈（MRO）或反向匯入 ``bot.py``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Protocol, TypeVar

if TYPE_CHECKING:
    import asyncio
    import discord

_T = TypeVar("_T")


class BotHost(Protocol):
    """ACGNStockBot 提供給各執行期 Mixin 存取的欄位與跨模組方法契約。"""

    # 核心相依與狀態屬性
    store: Any
    api: Any
    realtime: Any
    tree: Any
    _start_ts: float
    _started_at: float
    _discord_ready: bool
    _health_file: str
    _restart_marker_path: str
    _owner_ids: set[int]
    _db_backup_lock: asyncio.Lock | None
    _bg_tasks: set[asyncio.Task[Any]]
    _prev_alive_ts_raw: str | None
    _prev_boot_id: str | None
    _prev_git_sha: str | None
    _prev_shutdown_clean: str | None
    _prev_shutdown_reason: str | None
    _shutdown_signal_name: str | None
    _sigterm_triggered: bool
    _museum_prefetch_state: str
    _round_next_wake_ts: float
    _watchers_sync_dirty: bool
    _foundation_snapshots_restore_pending: bool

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
    async def is_bot_owner(self, user_id: int) -> bool: ...
    async def is_blacklisted(self, user_id: int) -> bool: ...
    async def sync_realtime_watchers(self) -> None: ...
    def _load_json_meta(self, key: str, default: Any) -> Any: ...
    def _save_json_meta(self, key: str, value: Any) -> None: ...
    def _get_meta_json_lock(self, key: str) -> asyncio.Lock: ...
    def _get_db_backup_lock(self) -> asyncio.Lock: ...
    def _get_env_owner_ids(self) -> set[int]: ...
    def _is_ddp_recovery_valid(self, gen: int) -> bool: ...
    def get_system_notify_config(self) -> dict[str, Any] | None: ...
    def set_system_notify_config(
        self, channel_id: int | None, user_id: int = 0, *, enabled: bool = True
    ) -> None: ...
    async def _send_system_status_notice(
        self,
        embed: discord.Embed,
        *,
        content: str = "",
        mention_owner: bool = True,
    ) -> bool: ...
    async def _notify_owners_dm(self, embed: discord.Embed, *, content: str = "") -> int: ...
    async def run_db_backup(
        self,
        *,
        prefix: str = "daily",
        retention_days: int | None = None,
        notify_on_error: bool = True,
        notify_on_success: bool = False,
        sync_gcs: bool = True,
    ) -> dict[str, Any]: ...
    async def get_verified_museum_rounds(self, force_refresh: bool = False) -> list[dict[str, Any]]: ...
    async def _check_and_run_museum_refresh(
        self,
        *,
        trigger: str = "scheduler",
        force: bool = False,
    ) -> dict[str, Any]: ...
    async def _deliver_to_channel(
        self,
        channel_id: int,
        embed: discord.Embed,
        *,
        content: str = "",
        mention_user_ids: list[int] | None = None,
        retry_meta: dict[str, Any] | None = None,
    ) -> bool: ...
    def reschedule_ddp_disconnect_grace_timer(self, grace_sec: int) -> None: ...
    def get_channel(self, id: int, /) -> Any: ...
    async def fetch_channel(self, channel_id: int, /) -> Any: ...
    def get_user(self, id: int, /) -> Any: ...
    async def fetch_user(self, user_id: int, /) -> Any: ...
    async def wait_until_ready(self) -> None: ...
    def is_ready(self) -> bool: ...
    def is_closed(self) -> bool: ...
