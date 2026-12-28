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

import gzip
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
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
    watch_cancel: bool = False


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
    display_name: str = ""


@dataclass
class BlacklistedUser:
    user_id: int
    reason: str
    added_by: int
    created_at: float


_storage_log = logging.getLogger("acgn-bot.storage")
_BACKUP_PREFIX_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_TRANSIENT_SQLITE_MARKERS = (
    "database is locked",
    "database is busy",
    "database table is locked",
    "no space left",
    "disk full",
    "disk i/o error",
    "readonly",
    "read-only",
    "permission denied",
    "unable to open database file",
)
_CORRUPTION_SQLITE_MARKERS = (
    "database disk image is malformed",
    "file is not a database",
    "file is encrypted",
    "malformed",
    "corrupt",
)


class SubQuotaExceededError(Exception):
    """使用者單類跨頻道訂閱超過上限時於原子寫入交易內拋出。"""

    def __init__(self, sub_type: str, current: int, limit: int) -> None:
        self.sub_type = str(sub_type)
        self.current = int(current)
        self.limit = int(limit)
        super().__init__(f"Subscription quota exceeded for {self.sub_type}: {self.current}/{self.limit}")


_BIDI_CONTROL_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]+")
_ZERO_WIDTH_FOR_URL_CHECK_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]+")
_DISALLOWED_DISPLAY_NAME_URL_RE = re.compile(
    r"(?i)"
    r"(?:\b[a-z][a-z0-9+.-]{1,15}://"
    r"|\b(?:mailto|tel):[^\s>]+"
    r"|(?:^|[\s(\[「（【<])www\.[a-z0-9-]+(?:\.[a-z0-9-]+)+"
    r"|(?:^|[\s(\[「（【<])discord\.(?:gg|com/invite)/"
    r"|<[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+>"
    r"|<\+?\d[\d\s().-]{5,}>)"
)


def contains_disallowed_display_name_url(text: str) -> bool:
    """檢查公開顯示名稱是否包含網址、邀請連結或尖括號 Email／電話自動連結。"""
    normalized = _ZERO_WIDTH_FOR_URL_CHECK_RE.sub("", str(text or ""))
    return bool(_DISALLOWED_DISPLAY_NAME_URL_RE.search(normalized))


class SubscriptionStore:
    def __init__(
        self,
        db_path: str | Path = "acgn_bot.db",
        *,
        backup_dir: str | Path | None = None,
        auto_restore_on_startup: bool = True,
        require_existing_db: bool = False,
    ) -> None:
        self.db_path = str(db_path)
        if backup_dir is not None and str(backup_dir).strip():
            self.backup_dir = Path(str(backup_dir).strip())
        elif self.db_path == ":memory:":
            self.backup_dir = Path("db_backups")
        else:
            self.backup_dir = Path(self.db_path).resolve().parent / "db_backups"
        self.require_existing_db = bool(require_existing_db)
        self.last_restore_info: dict[str, Any] | None = None
        self._in_memory_prune_hold: dict[str, Any] | None = None
        if self.db_path != ":memory:":
            if auto_restore_on_startup:
                self._maybe_auto_restore_on_startup()
            elif self.require_existing_db:
                self._assert_existing_db_present()
        self._init_db()
        self._mark_db_initialized()
        if self.db_path != ":memory:":
            self._cleanup_stale_backup_tmps()

    def _initialized_sentinel_paths(self) -> list[Path]:
        if self.db_path == ":memory:":
            return []
        db_file = Path(self.db_path)
        return [
            db_file.parent / f".{db_file.name}.initialized",
            self.backup_dir / ".db_initialized",
        ]

    def _has_initialized_sentinel(self) -> bool:
        return any(p.exists() for p in self._initialized_sentinel_paths())

    def _mark_db_initialized(self) -> None:
        if self.db_path == ":memory:":
            return
        db_file = Path(self.db_path)
        primary_sentinel = db_file.parent / f".{db_file.name}.initialized"
        targets = [primary_sentinel]
        if self.backup_dir.exists():
            targets.append(self.backup_dir / ".db_initialized")
        for sentinel in targets:
            if not sentinel.exists():
                try:
                    sentinel.write_text("1\n", encoding="utf-8")
                except OSError as exc:
                    _storage_log.warning("寫入資料庫初始化標記檔失敗 (%s): %s", sentinel, exc)

    def _assert_existing_db_present(self) -> None:
        db_file = Path(self.db_path)
        if not db_file.exists():
            _storage_log.critical("已啟用 require_existing_db，但 SQLite 主資料庫遺失：%s", db_file)
            raise RuntimeError(
                f"SQLite 主資料庫遺失（{db_file}），且已啟用 require_existing_db，已中止啟動以避免建立空資料庫。"
            )
        try:
            size = db_file.stat().st_size
        except OSError as exc:
            _storage_log.warning("啟動檢查資料庫檔案狀態失敗: %s", exc)
            return
        if size == 0:
            _storage_log.critical("已啟用 require_existing_db，但 SQLite 主資料庫為 0 bytes 空檔：%s", db_file)
            raise RuntimeError(
                f"SQLite 主資料庫為空檔（0 bytes：{db_file}），且已啟用 require_existing_db，已中止啟動以避免建立空資料庫。"
            )

    @staticmethod
    def _sha256_file(file_path: Path) -> str:
        h = hashlib.sha256()
        with open(file_path, "rb") as fp:
            while True:
                chunk = fp.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    def verify_backup_sha256(self, gz_path: str | Path) -> bool:
        """檢查備份檔是否具有對應 .sha256 側車檔且雜湊值相符。"""
        p = Path(gz_path)
        sha_file = p.parent / f"{p.name}.sha256"
        if not p.is_file() or not sha_file.is_file():
            return False
        try:
            parts = sha_file.read_text(encoding="utf-8").strip().split()
            if not parts:
                return False
            expected = parts[0].lower()
            actual = self._sha256_file(p).lower()
            return actual == expected
        except Exception:
            return False

    @staticmethod
    def _is_transient_sqlite_error(exc: BaseException) -> bool:
        msg = str(exc).lower()
        return any(m in msg for m in _TRANSIENT_SQLITE_MARKERS)

    @staticmethod
    def _is_definite_corruption_error(exc: BaseException) -> bool:
        msg = str(exc).lower()
        if any(m in msg for m in _TRANSIENT_SQLITE_MARKERS):
            return False
        return any(m in msg for m in _CORRUPTION_SQLITE_MARKERS)

    @classmethod
    def _verify_sqlite_file(cls, db_file: Path, *, quick: bool = False) -> tuple[str, str]:
        """檢查 SQLite 檔案狀態，回傳 (status, detail)，status 為 'ok' | 'corrupted' | 'transient'。"""
        pragma = "PRAGMA quick_check" if quick else "PRAGMA integrity_check"
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(str(db_file), timeout=10.0)
            rows = conn.execute(pragma).fetchall()
            if rows and len(rows) == 1 and str(rows[0][0]).strip().lower() == "ok":
                return ("ok", "ok")
            detail = "; ".join(str(r[0]) for r in rows[:5]) if rows else "empty check result"
            return ("corrupted", detail)
        except sqlite3.DatabaseError as exc:
            if cls._is_transient_sqlite_error(exc):
                return ("transient", str(exc))
            if cls._is_definite_corruption_error(exc):
                return ("corrupted", str(exc))
            return ("transient", str(exc))
        except OSError as exc:
            return ("transient", str(exc))
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def list_backups(self, *, backup_dir: str | Path | None = None) -> list[dict[str, Any]]:
        """列出可用本地 .db.gz 備份（由新到舊排序）。"""
        bdir = Path(backup_dir) if backup_dir is not None else self.backup_dir
        if not bdir.is_dir():
            return []
        items: list[dict[str, Any]] = []
        for p in bdir.iterdir():
            if not p.is_file() or not p.name.endswith(".db.gz"):
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            items.append(
                {
                    "filename": p.name,
                    "path": str(p),
                    "size_bytes": int(st.st_size),
                    "mtime": float(st.st_mtime),
                    "has_sha256": (p.parent / f"{p.name}.sha256").is_file(),
                }
            )
        items.sort(key=lambda x: (x["mtime"], x["filename"]), reverse=True)
        return items

    def _quarantine_db_files(self, db_file: Path, *, subdir_name: str) -> Path:
        """將主資料庫與伴隨的 -wal/-shm 檔案隔離至備份隔離區，避免殘留 WAL 污染還原後資料庫。"""
        qdir = self.backup_dir / "corrupted" / subdir_name
        qdir.mkdir(parents=True, exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            src = Path(f"{db_file}{suffix}")
            if src.exists():
                dst = qdir / src.name
                try:
                    shutil.move(str(src), str(dst))
                except OSError:
                    os.replace(str(src), str(dst))
        return qdir

    _MAX_BACKUP_EXTRACT_BYTES = 512 * 1024 * 1024  # 512 MiB 解壓安全上限

    def _cleanup_stale_backup_tmps(self, *, max_age_sec: float = 0.0) -> list[str]:
        """啟動時清理因 SIGKILL 或意外中斷殘留於備份目錄的隱藏 .tmp 暫存檔。"""
        if not self.backup_dir.is_dir():
            return []
        now = time.time()
        removed: list[str] = []
        for p in self.backup_dir.iterdir():
            if not p.is_file():
                continue
            if not (p.name.startswith(".") and p.name.endswith(".tmp")):
                continue
            try:
                if max_age_sec > 0.0 and (now - p.stat().st_mtime) < max_age_sec:
                    continue
                p.unlink()
                removed.append(p.name)
            except OSError:
                continue
        if removed:
            _storage_log.info("已清理 %d 個殘留的備份暫存檔: %s", len(removed), ", ".join(removed[:5]))
        return removed

    @classmethod
    def _verify_and_extract_backup(cls, gz_path: Path, tmp_out: Path) -> tuple[bool, str]:
        """驗證 .sha256（若存在）、受上限保護地解壓至 tmp_out 並執行完整 PRAGMA integrity_check。"""
        sha_file = gz_path.parent / f"{gz_path.name}.sha256"
        if sha_file.is_file():
            try:
                expected = sha_file.read_text(encoding="utf-8").strip().split()[0].lower()
            except Exception as exc:
                return (False, f"cannot read sha256: {exc}")
            actual = cls._sha256_file(gz_path).lower()
            if actual != expected:
                return (False, f"sha256 mismatch ({actual[:12]} != {expected[:12]})")
        else:
            _storage_log.warning("備份檔 %s 缺少對應的 .sha256 校驗檔，將改以 gzip 與 integrity_check 驗證。", gz_path.name)
        try:
            total_written = 0
            with gzip.open(gz_path, "rb") as gfp, open(tmp_out, "wb") as out_fp:
                while True:
                    chunk = gfp.read(65536)
                    if not chunk:
                        break
                    total_written += len(chunk)
                    if total_written > cls._MAX_BACKUP_EXTRACT_BYTES:
                        return (False, f"gzip extract exceeded size limit ({cls._MAX_BACKUP_EXTRACT_BYTES} bytes)")
                    out_fp.write(chunk)
        except Exception as exc:
            return (False, f"gzip extract failed: {exc}")
        status, detail = cls._verify_sqlite_file(tmp_out, quick=False)
        if status != "ok":
            return (False, f"integrity_check failed ({status}): {detail}")
        return (True, "ok")

    def _maybe_auto_restore_on_startup(self) -> None:
        """僅於啟動時偵測到明確損毀或空檔／遺失（且有合法備份）時自動還原；絕不於 locked/ENOSPC 等暫時錯誤觸發。"""
        db_file = Path(self.db_path)
        backups = self.list_backups()
        reason: str | None = None

        if not db_file.exists():
            if not backups:
                has_sentinel = self._has_initialized_sentinel()
                if self.require_existing_db or has_sentinel:
                    _storage_log.critical(
                        "偵測到已部署／已初始化之 SQLite 主資料庫遺失（%s）且備份目錄 %s 無可用備份，已中止啟動。",
                        db_file,
                        self.backup_dir,
                    )
                    raise RuntimeError(
                        f"SQLite 主資料庫遺失（{db_file}），且備份目錄 {self.backup_dir} 無任何可用備份"
                        f"（require_existing_db={self.require_existing_db}, initialized_sentinel={has_sentinel}），"
                        "已中止啟動以避免靜默建立空資料庫。"
                    )
                return  # 全新初始化，無備份可還原
            reason = "missing_db_with_backups"
        else:
            try:
                size = db_file.stat().st_size
            except OSError as exc:
                _storage_log.warning("啟動檢查資料庫檔案狀態失敗（視為暫時錯誤，不觸發自動還原）: %s", exc)
                return
            if size == 0:
                if not backups:
                    has_sentinel = self._has_initialized_sentinel()
                    if self.require_existing_db or has_sentinel:
                        _storage_log.critical(
                            "偵測到已部署／已初始化之 SQLite 主資料庫為 0 bytes 空檔（%s）且備份目錄 %s 無可用備份，已中止啟動。",
                            db_file,
                            self.backup_dir,
                        )
                        raise RuntimeError(
                            f"SQLite 主資料庫為空檔（0 bytes：{db_file}），且備份目錄 {self.backup_dir} 無任何可用備份"
                            f"（require_existing_db={self.require_existing_db}, initialized_sentinel={has_sentinel}），"
                            "已中止啟動以避免靜默建立空資料庫。"
                        )
                    return
                reason = "empty_zero_byte_db"
            else:
                status, detail = self._verify_sqlite_file(db_file, quick=True)
                if status == "ok":
                    return
                if status == "transient":
                    _storage_log.warning(
                        "啟動資料庫健康檢查遇暫時性錯誤，略過自動還原並交由後續連線處理: %s",
                        detail,
                    )
                    return
                reason = f"corrupted:{detail}"

        if not backups:
            raise RuntimeError(
                f"SQLite 資料庫已損毀（{reason}），但備份目錄 {self.backup_dir} 無任何可用備份，已中止啟動。"
            )

        ts_tag = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        last_err = "no candidate succeeded"
        for item in backups:
            cand = Path(item["path"])
            tmp_out = self.backup_dir / f".restore_verify_{ts_tag}_{os.getpid()}.tmp"
            staged_target = db_file.parent / f".restore_stage_{ts_tag}_{os.getpid()}.tmp"
            try:
                ok, err_detail = self._verify_and_extract_backup(cand, tmp_out)
                if not ok:
                    last_err = f"{cand.name}: {err_detail}"
                    _storage_log.warning("備份檔驗證失敗，改試次新備份 (%s): %s", cand.name, err_detail)
                    continue
                # 先複製至與目標 DB 同一目錄的暫存檔，避免跨檔案系統 os.replace 觸發 EXDEV，
                # 並確保在隔離舊檔前已確認目標目錄可寫入。
                db_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(str(tmp_out), str(staged_target))
                qdir = self._quarantine_db_files(db_file, subdir_name=f"{ts_tag}_{os.getpid()}")
                os.replace(str(staged_target), str(db_file))
                now_ts = time.time()
                backup_mtime = float(item.get("mtime") or now_ts)
                self.last_restore_info = {
                    "backup_name": cand.name,
                    "reason": reason,
                    "quarantine_dir": str(qdir),
                    "restored_at": now_ts,
                    "backup_age_sec": max(0.0, now_ts - backup_mtime),
                }
                _storage_log.warning(
                    "偵測到 SQLite 資料庫異常 (%s)，已自動從備份 %s 還原並隔離舊檔至 %s",
                    reason,
                    cand.name,
                    qdir,
                )
                return
            finally:
                for p_tmp in (tmp_out, staged_target):
                    if p_tmp.exists():
                        try:
                            p_tmp.unlink()
                        except OSError:
                            pass

        raise RuntimeError(
            f"SQLite 資料庫異常（{reason}），嘗試 {len(backups)} 份備份皆驗證失敗（最後錯誤：{last_err}），已中止啟動。"
        )

    def create_hot_backup(
        self,
        *,
        prefix: str = "daily",
        retention_days: int = 7,
        backup_dir: str | Path | None = None,
        protected_filenames: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """以 SQLite Online Backup API 建立 WAL 安全的熱備份（.db.gz + .sha256）並執行保留天數清理。"""
        safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", str(prefix or "daily").strip())[:32] or "daily"
        if not _BACKUP_PREFIX_RE.match(safe_prefix):
            safe_prefix = "daily"
        bdir = Path(backup_dir) if backup_dir is not None else self.backup_dir
        bdir.mkdir(parents=True, exist_ok=True)

        ts_tag = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        uniq_tag = uuid.uuid4().hex[:8]
        base_name = f"{safe_prefix}_{ts_tag}_{int(time.time() * 1000) % 1000:03d}_{uniq_tag}"
        tmp_db = bdir / f".{base_name}.db.tmp"
        tmp_gz = bdir / f".{base_name}.db.gz.tmp"
        tmp_sha = bdir / f".{base_name}.db.gz.sha256.tmp"
        final_gz = bdir / f"{base_name}.db.gz"
        final_sha = bdir / f"{base_name}.db.gz.sha256"

        t0 = time.monotonic()
        src_conn: sqlite3.Connection | None = None
        dst_conn: sqlite3.Connection | None = None
        core_records = 0
        core_table_counts: dict[str, int] = {}
        seasonal_inserts_since_reset: dict[str, int] = {}
        invalidated_reset_token = ""
        try:
            src_conn = sqlite3.connect(self.db_path, timeout=30.0)
            dst_conn = sqlite3.connect(str(tmp_db), timeout=30.0)
            # WAL 模式下以單次一致快照備份（pages=-1），避免分頁步進期間被持續寫入打斷重啟
            src_conn.backup(dst_conn, pages=-1)
            src_conn.close()
            src_conn = None

            check_rows = dst_conn.execute("PRAGMA integrity_check").fetchall()
            core_table_counts = self._count_core_records_by_table_conn(dst_conn)
            core_records = sum(core_table_counts.values())
            seasonal_inserts_since_reset = self._read_seasonal_insert_counts_conn(dst_conn)
            seasonal_legit_deletes_since_reset = self._read_seasonal_legit_delete_counts_conn(dst_conn)
            active_reset_token = self._read_round_reset_active_token_conn(dst_conn)
            invalidated_reset_token = self._read_round_reset_invalidated_token_conn(dst_conn)
            dst_conn.close()
            dst_conn = None
            if not (check_rows and len(check_rows) == 1 and str(check_rows[0][0]).strip().lower() == "ok"):
                raise RuntimeError(f"Hot backup integrity_check failed: {check_rows[:3]}")

            with (
                open(tmp_db, "rb") as in_fp,
                open(tmp_gz, "wb") as raw_gz_fp,
                gzip.GzipFile(
                    filename=f"{base_name}.db",
                    mode="wb",
                    compresslevel=6,
                    fileobj=raw_gz_fp,
                ) as gz_fp,
            ):
                shutil.copyfileobj(in_fp, gz_fp, length=65536)
                gz_fp.flush()
                raw_gz_fp.flush()
                try:
                    os.fsync(raw_gz_fp.fileno())
                except OSError:
                    pass
            digest = self._sha256_file(tmp_gz)
            tmp_sha.write_text(f"{digest}  {final_gz.name}\n", encoding="utf-8")

            os.replace(str(tmp_gz), str(final_gz))
            os.replace(str(tmp_sha), str(final_sha))
            size_bytes = int(final_gz.stat().st_size)
        finally:
            if src_conn is not None:
                try:
                    src_conn.close()
                except Exception:
                    pass
            if dst_conn is not None:
                try:
                    dst_conn.close()
                except Exception:
                    pass
            for p in (tmp_db, tmp_gz, tmp_sha):
                if p.exists():
                    try:
                        p.unlink()
                    except OSError:
                        pass

        duration_sec = round(max(0.0, time.monotonic() - t0), 3)
        if duration_sec >= 5.0:
            _storage_log.warning("SQLite 熱備份耗時較長：%s (%.2fs, %.1f KB)", final_gz.name, duration_sec, size_bytes / 1024.0)
        else:
            _storage_log.info("SQLite 熱備份已寫入：%s (%.2fs, %.1f KB, core_records=%d)", final_gz.name, duration_sec, size_bytes / 1024.0, core_records)

        try:
            sentinel = bdir / ".db_initialized"
            if not sentinel.exists():
                sentinel.write_text("1\n", encoding="utf-8")
        except OSError:
            pass

        existing_hold = self.is_backup_prune_held(backup_dir=bdir)
        prune_skipped_reason = self._check_backup_prune_anomaly(
            bdir,
            newest_path=final_gz,
            newest_size=size_bytes,
            core_records=core_records,
            core_table_counts=core_table_counts,
            seasonal_inserts_since_reset=seasonal_inserts_since_reset,
            seasonal_legit_deletes_since_reset=seasonal_legit_deletes_since_reset,
            active_reset_token=active_reset_token,
            invalidated_reset_token=invalidated_reset_token,
            active_hold=existing_hold,
        )
        prune_hold_persisted = True
        if prune_skipped_reason:
            hold_payload = self._build_backup_prune_hold_payload(
                bdir,
                reason=prune_skipped_reason,
                unhealthy_filename=final_gz.name,
                newest_size=size_bytes,
                core_records=core_records,
                existing_hold=existing_hold,
            )
            self._in_memory_prune_hold = dict(hold_payload)
            hold_file_ok = self._set_backup_prune_hold(
                bdir,
                reason=prune_skipped_reason,
                unhealthy_filename=final_gz.name,
                newest_size=size_bytes,
                core_records=core_records,
            )
            hold_db_ok = False
            if not hold_file_ok:
                hold_db_ok = self._set_db_backup_prune_hold(hold_payload)
            prune_hold_persisted = bool(hold_file_ok or hold_db_ok)
            if hold_file_ok:
                _storage_log.warning("偵測到異常備份（%s），已持久化暫停所有本機與遠端備份清理直到恢復健康備份。", prune_skipped_reason)
            elif hold_db_ok:
                _storage_log.warning("偵測到異常備份（%s），保護鎖檔寫入失敗，已改由 SQLite bot_meta 持久化暫停所有備份清理。", prune_skipped_reason)
            else:
                _storage_log.error("偵測到異常備份（%s），保護鎖檔與 SQLite 備援皆無法寫入，僅維持本程序記憶體保護鎖，請立即檢查磁碟與資料庫權限。", prune_skipped_reason)
            pruned_files: list[str] = []
        else:
            # 確認本次為健康備份：解除先前的異常暫停旗標（檔案、SQLite 備援與記憶體）、消費換季基準旗標並更新健康基準
            self.clear_backup_prune_hold(bdir)
            self._clear_db_backup_prune_hold()
            self._in_memory_prune_hold = None
            self.invalidate_backup_round_reset(bdir)
            self._write_backup_healthy_baseline(
                bdir,
                filename=final_gz.name,
                size_bytes=size_bytes,
                core_records=core_records,
                core_table_counts=core_table_counts,
            )
            pruned_files = self.prune_all_backups(
                bdir,
                retention_days=retention_days,
                extra_prefixes=(safe_prefix,),
                protected_filenames=protected_filenames,
            )
        return {
            "path": str(final_gz),
            "sha256_path": str(final_sha),
            "filename": final_gz.name,
            "sha256": digest,
            "size_bytes": size_bytes,
            "duration_sec": duration_sec,
            "core_records": core_records,
            "prune_skipped_reason": prune_skipped_reason,
            "prune_hold_persisted": prune_hold_persisted,
            "pruned": len(pruned_files),
            "pruned_files": pruned_files,
            "prefix": safe_prefix,
        }

    _PERSISTENT_CORE_TABLES = (
        "user_bindings",
        "foundation_alerts",
        "market_event_alerts",
    )
    _SEASONAL_CORE_TABLES = (
        "scheduled_subs",
        "price_alerts",
        "target_price_alerts",
        "order_alerts",
        "trade_alerts",
        "foundation_invest_alerts",
        "vip_alerts",
    )
    _CORE_RECORD_TABLES = _PERSISTENT_CORE_TABLES + _SEASONAL_CORE_TABLES
    _PRUNE_HOLD_FILENAME = ".backup_prune_hold.json"
    _HEALTHY_BASELINE_FILENAME = ".backup_healthy_baseline.json"
    _ROUND_RESET_MARKER_FILENAME = ".backup_round_reset.json"
    _PENDING_GCS_FALLBACK_FILENAME = ".pending_gcs_uploads_fallback.json"
    _PENDING_GCS_FALLBACK_CORRUPT_FILENAME = ".pending_gcs_uploads_fallback_corrupt.json"
    _META_SEASONAL_INSERT_PREFIX = "seasonal_insert_epoch_"
    _META_SEASONAL_LEGIT_DELETE_PREFIX = "seasonal_legit_delete_epoch_"
    _META_ROUND_RESET_ACTIVE_TOKEN = "backup_round_reset_active_token"
    _META_ROUND_RESET_INVALIDATED_TOKEN = "backup_round_reset_invalidated_token"
    _META_BACKUP_PRUNE_HOLD = "backup_prune_hold_fallback"

    @classmethod
    def get_backup_prune_hold(cls, bdir: str | Path) -> dict[str, Any] | None:
        """讀取持久化之備份異常暫停清理狀態（若檔案存在且有效則回傳 dict，否則回傳 None）。"""
        hold_path = Path(bdir) / cls._PRUNE_HOLD_FILENAME
        if not hold_path.is_file():
            return None
        try:
            raw = json.loads(hold_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("reason"), str) and raw["reason"].strip():
                return raw
            # 保護鎖檔存在但格式不符預期（例如合法 JSON 但缺少有效 reason）時採 fail-closed
            return {"reason": "invalid_prune_hold_metadata", "corrupted": True}
        except Exception:
            # 暫停檔損毀時採 fail-closed，仍視為處於暫停清理狀態
            return {"reason": "corrupted_prune_hold_file", "corrupted": True}

    def _get_db_backup_prune_hold(self) -> dict[str, Any] | None:
        try:
            raw_txt = self.get_meta(self._META_BACKUP_PRUNE_HOLD)
        except Exception as exc:
            _storage_log.warning("讀取 SQLite bot_meta 備份保護鎖失敗，採 fail-closed 暫停清理: %s", exc)
            return {
                "reason": "db_prune_hold_read_error",
                "read_error": True,
                "error": f"{type(exc).__name__}: {exc}",
            }
        if raw_txt is None or not str(raw_txt).strip():
            return None
        try:
            raw = json.loads(raw_txt)
            if isinstance(raw, dict) and isinstance(raw.get("reason"), str) and raw["reason"].strip():
                return raw
            return {"reason": "invalid_db_prune_hold_metadata", "corrupted": True}
        except Exception:
            return {"reason": "corrupted_db_prune_hold_metadata", "corrupted": True}

    def _set_db_backup_prune_hold(self, payload: dict[str, Any]) -> bool:
        try:
            self.set_meta(self._META_BACKUP_PRUNE_HOLD, json.dumps(payload, ensure_ascii=False))
            return True
        except Exception as exc:
            _storage_log.warning("寫入 SQLite bot_meta 備份保護鎖備援失敗: %s", exc)
            return False

    def _clear_db_backup_prune_hold(self) -> None:
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM bot_meta WHERE key = ?", (self._META_BACKUP_PRUNE_HOLD,))
        except Exception:
            pass

    def is_backup_prune_held(self, *, backup_dir: str | Path | None = None) -> dict[str, Any] | None:
        bdir = Path(backup_dir) if backup_dir is not None else self.backup_dir
        hold = self.get_backup_prune_hold(bdir)
        if hold is not None:
            return hold
        db_hold = self._get_db_backup_prune_hold()
        if db_hold is not None:
            return db_hold
        if self._in_memory_prune_hold is not None:
            return dict(self._in_memory_prune_hold)
        return None

    def is_recent_backup_healthy_for_prune(
        self,
        filename: str,
        *,
        backup_dir: str | Path | None = None,
    ) -> tuple[bool, str | None]:
        """排程跳過重複備份前，確認無生效保護鎖且該近期備份符合最新健康基準（fail-closed）。"""
        bdir = Path(backup_dir) if backup_dir is not None else self.backup_dir
        hold = self.is_backup_prune_held(backup_dir=bdir)
        if hold is not None:
            return (False, str(hold.get("reason") or "prune_hold_active"))
        baseline = self._read_backup_healthy_baseline(bdir)
        if baseline is None:
            return (False, f"missing_or_corrupt_healthy_baseline:{filename}")
        if str(baseline.get("filename") or "") != str(filename or ""):
            return (False, f"recent_backup_not_healthy_baseline:{filename}")
        return (True, None)

    @classmethod
    def clear_backup_prune_hold(cls, bdir: str | Path) -> bool:
        """解除備份異常暫停清理狀態。"""
        hold_path = Path(bdir) / cls._PRUNE_HOLD_FILENAME
        if not hold_path.exists():
            return False
        try:
            hold_path.unlink()
            return True
        except OSError:
            return False

    @classmethod
    def _read_backup_round_reset(cls, bdir: Path) -> dict[str, Any] | None:
        """讀取換季清理標記（若有有效換季清理尚未建立新基準則回傳 dict）。"""
        marker_path = bdir / cls._ROUND_RESET_MARKER_FILENAME
        if not marker_path.is_file():
            return None
        try:
            raw = json.loads(marker_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("ts"):
                return raw
        except Exception:
            pass
        return None

    @classmethod
    def _write_backup_round_reset(
        cls,
        bdir: Path,
        *,
        old_round_id: str = "",
        new_round_id: str = "",
        deleted_counts: dict[str, int] | None = None,
        reset_token: str = "",
    ) -> bool:
        """於換季正常清理賽季訂閱表後寫入單次有效標記並記錄各表預期刪除筆數與唯一權杖；回傳是否寫入成功。"""
        marker_path = bdir / cls._ROUND_RESET_MARKER_FILENAME
        tmp_path = bdir / f".{cls._ROUND_RESET_MARKER_FILENAME}.tmp"
        payload: dict[str, Any] = {
            "old_round_id": str(old_round_id or ""),
            "new_round_id": str(new_round_id or ""),
            "reset_token": str(reset_token or uuid.uuid4().hex),
            "ts": time.time(),
        }
        if deleted_counts is not None:
            payload["deleted_counts"] = {
                str(k): max(0, int(v)) for k, v in deleted_counts.items()
            }
        try:
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp_path), str(marker_path))
            return True
        except OSError as exc:
            _storage_log.warning("寫入換季備份基準標記失敗 (%s): %s", marker_path, exc)
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            return False

    @classmethod
    def _clear_backup_round_reset(cls, bdir: Path) -> bool:
        """刪除換季備份標記檔；僅明確 FileNotFoundError 或成功 unlink 時回傳 True，其餘 OSError 一律回傳 False。"""
        marker_path = bdir / cls._ROUND_RESET_MARKER_FILENAME
        try:
            marker_path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            _storage_log.warning("清除換季備份基準標記失敗 (%s): %s", marker_path, exc)
            return False

    def invalidate_backup_round_reset(self, bdir: str | Path | None = None) -> tuple[bool, bool]:
        """嘗試清除換季標記檔並撤銷 SQLite 有效權杖；若檔案系統無法刪除，則將該標記權杖寫入 SQLite 失效鍵以維持降級 fail-closed。"""
        target_dir = Path(bdir) if bdir is not None else self.backup_dir
        marker_info = self._read_backup_round_reset(target_dir)
        token = str((marker_info or {}).get("reset_token") or "__all__")
        file_cleared = self._clear_backup_round_reset(target_dir)
        if file_cleared:
            try:
                with self._connect() as conn:
                    conn.execute(
                        "DELETE FROM bot_meta WHERE key = ?",
                        (self._META_ROUND_RESET_ACTIVE_TOKEN,),
                    )
            except Exception:
                pass
            return (True, True)
        db_invalidated = False
        try:
            self.set_meta(self._META_ROUND_RESET_INVALIDATED_TOKEN, token)
            try:
                with self._connect() as conn:
                    conn.execute(
                        "DELETE FROM bot_meta WHERE key = ?",
                        (self._META_ROUND_RESET_ACTIVE_TOKEN,),
                    )
            except Exception:
                pass
            db_invalidated = True
        except Exception as exc:
            _storage_log.error("寫入 SQLite 換季標記失效鍵失敗（fail-closed 降級亦失敗）: %s", exc)
        return (False, db_invalidated)

    @classmethod
    def _read_seasonal_insert_counts_conn(cls, conn: sqlite3.Connection) -> dict[str, int]:
        """讀取同一 SQLite 快照內自上次換季清理後各賽季表的累計寫入筆數。"""
        counts: dict[str, int] = {tbl: 0 for tbl in cls._SEASONAL_CORE_TABLES}
        try:
            rows = conn.execute(
                "SELECT key, value FROM bot_meta WHERE key LIKE ?",
                (f"{cls._META_SEASONAL_INSERT_PREFIX}%",),
            ).fetchall()
            prefix_len = len(cls._META_SEASONAL_INSERT_PREFIX)
            for row in rows:
                tbl = str(row[0])[prefix_len:]
                if tbl in counts:
                    try:
                        counts[tbl] = max(0, int(row[1] or 0))
                    except (TypeError, ValueError):
                        counts[tbl] = 0
        except sqlite3.DatabaseError:
            pass
        return counts

    @classmethod
    def _record_seasonal_legit_delete_conn(
        cls, conn: sqlite3.Connection, table_name: str, count: int
    ) -> None:
        """記錄同一交易內經由合法業務路徑刪除之賽季表筆數，供換季快照比對排除誤判。"""
        n = int(count or 0)
        if n <= 0 or table_name not in cls._SEASONAL_CORE_TABLES:
            return
        key_name = f"{cls._META_SEASONAL_LEGIT_DELETE_PREFIX}{table_name}"
        conn.execute(
            """
            INSERT INTO bot_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + CAST(excluded.value AS INTEGER) AS TEXT)
            """,
            (key_name, str(n)),
        )

    @classmethod
    def _read_seasonal_legit_delete_counts_conn(cls, conn: sqlite3.Connection) -> dict[str, int]:
        """讀取同一 SQLite 快照內自上次換季清理後各賽季表的合法刪除筆數。"""
        counts: dict[str, int] = {tbl: 0 for tbl in cls._SEASONAL_CORE_TABLES}
        try:
            rows = conn.execute(
                "SELECT key, value FROM bot_meta WHERE key LIKE ?",
                (f"{cls._META_SEASONAL_LEGIT_DELETE_PREFIX}%",),
            ).fetchall()
            prefix_len = len(cls._META_SEASONAL_LEGIT_DELETE_PREFIX)
            for row in rows:
                tbl = str(row[0])[prefix_len:]
                if tbl in counts:
                    try:
                        counts[tbl] = max(0, int(row[1] or 0))
                    except (TypeError, ValueError):
                        counts[tbl] = 0
        except sqlite3.DatabaseError:
            pass
        return counts

    @classmethod
    def _read_round_reset_active_token_conn(cls, conn: sqlite3.Connection) -> str:
        try:
            row = conn.execute(
                "SELECT value FROM bot_meta WHERE key = ?",
                (cls._META_ROUND_RESET_ACTIVE_TOKEN,),
            ).fetchone()
            return str(row[0] or "").strip() if row else ""
        except sqlite3.DatabaseError:
            return ""

    @classmethod
    def _read_round_reset_invalidated_token_conn(cls, conn: sqlite3.Connection) -> str:
        try:
            row = conn.execute(
                "SELECT value FROM bot_meta WHERE key = ?",
                (cls._META_ROUND_RESET_INVALIDATED_TOKEN,),
            ).fetchone()
            return str(row[0] or "").strip() if row else ""
        except sqlite3.DatabaseError:
            return ""

    @classmethod
    def _read_backup_healthy_baseline(cls, bdir: Path) -> dict[str, Any] | None:
        base_path = bdir / cls._HEALTHY_BASELINE_FILENAME
        if not base_path.is_file():
            return None
        try:
            raw = json.loads(base_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            fname = raw.get("filename")
            sz = raw.get("size_bytes")
            core = raw.get("core_records")
            if (
                isinstance(fname, str)
                and fname.strip()
                and isinstance(sz, int)
                and not isinstance(sz, bool)
                and sz > 0
                and isinstance(core, int)
                and not isinstance(core, bool)
                and core >= 0
            ):
                return raw
        except Exception:
            pass
        return None

    @classmethod
    def _write_backup_healthy_baseline(
        cls,
        bdir: Path,
        *,
        filename: str,
        size_bytes: int,
        core_records: int,
        core_table_counts: dict[str, int] | None = None,
    ) -> None:
        base_path = bdir / cls._HEALTHY_BASELINE_FILENAME
        tmp_path = bdir / f".{cls._HEALTHY_BASELINE_FILENAME}.tmp"
        payload: dict[str, Any] = {
            "filename": filename,
            "size_bytes": int(size_bytes),
            "core_records": int(core_records),
            "updated_at": time.time(),
        }
        if core_table_counts is not None:
            payload["core_table_counts"] = {
                str(k): int(v) for k, v in core_table_counts.items()
            }
        try:
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp_path), str(base_path))
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass

    @classmethod
    def _build_backup_prune_hold_payload(
        cls,
        bdir: Path,
        *,
        reason: str,
        unhealthy_filename: str,
        newest_size: int,
        core_records: int,
        existing_hold: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        existing = existing_hold if existing_hold is not None else (cls.get_backup_prune_hold(bdir) or {})
        unhealthy_files = list(existing.get("unhealthy_files") or [])
        if unhealthy_filename and unhealthy_filename not in unhealthy_files:
            unhealthy_files.append(unhealthy_filename)
        return {
            "reason": str(reason),
            "triggered_at": float(existing.get("triggered_at") or time.time()),
            "updated_at": time.time(),
            "last_unhealthy_file": unhealthy_filename,
            "last_size_bytes": int(newest_size),
            "last_core_records": int(core_records),
            "unhealthy_files": unhealthy_files[-20:],
        }

    @classmethod
    def _set_backup_prune_hold(
        cls,
        bdir: Path,
        *,
        reason: str,
        unhealthy_filename: str,
        newest_size: int,
        core_records: int,
    ) -> bool:
        hold_path = bdir / cls._PRUNE_HOLD_FILENAME
        tmp_path = bdir / f".{cls._PRUNE_HOLD_FILENAME}.tmp"
        payload = cls._build_backup_prune_hold_payload(
            bdir,
            reason=reason,
            unhealthy_filename=unhealthy_filename,
            newest_size=newest_size,
            core_records=core_records,
        )
        try:
            tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp_path), str(hold_path))
            return True
        except OSError as exc:
            _storage_log.warning("寫入備份異常保護鎖檔失敗 (%s): %s", hold_path, exc)
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            return False

    @classmethod
    def _count_core_records_by_table_conn(cls, conn: sqlite3.Connection) -> dict[str, int]:
        """逐表統計關鍵使用者資料表（綁定與各類訂閱）筆數，用於清理前防空庫與部分流失異常檢查。"""
        existing_tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        counts: dict[str, int] = {}
        for tbl in cls._CORE_RECORD_TABLES:
            if tbl not in existing_tables:
                counts[tbl] = 0
                continue
            try:
                row = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()
                counts[tbl] = int(row[0] or 0) if row else 0
            except sqlite3.DatabaseError:
                counts[tbl] = 0
        return counts

    @classmethod
    def _count_core_records_conn(cls, conn: sqlite3.Connection) -> int:
        """統計關鍵使用者資料表（綁定與各類訂閱）總筆數，用於清理前防空庫異常檢查。"""
        return sum(cls._count_core_records_by_table_conn(conn).values())

    @classmethod
    def _check_backup_prune_anomaly(
        cls,
        bdir: Path,
        *,
        newest_path: Path,
        newest_size: int,
        core_records: int,
        core_table_counts: dict[str, int] | None = None,
        seasonal_inserts_since_reset: dict[str, int] | None = None,
        seasonal_legit_deletes_since_reset: dict[str, int] | None = None,
        active_reset_token: str = "",
        invalidated_reset_token: str = "",
        active_hold: dict[str, Any] | None = None,
    ) -> str | None:
        """與持久化健康基準（或前份健康備份）比對；若體積驟降、關鍵表歸零或筆數大幅流失，回傳異常原因。"""
        if not bdir.is_dir():
            return None
        baseline = cls._read_backup_healthy_baseline(bdir)
        hold_info = active_hold if active_hold is not None else cls.get_backup_prune_hold(bdir)
        unhealthy_set = set((hold_info or {}).get("unhealthy_files") or ())

        # 若保護鎖已生效但健康基準檔遺失或無效，禁止自動解除保護鎖（fail-closed）
        if hold_info is not None and (
            baseline is None or str(baseline.get("filename") or "") == newest_path.name
        ):
            return "保護鎖生效中但健康基準檔遺失或無效，禁止自動解除保護鎖（請人工確認或明確清除）"

        prev_size = 0
        prev_name = ""
        prev_core = 0
        prev_table_counts: dict[str, int] = {}
        if baseline and str(baseline.get("filename") or "") != newest_path.name:
            prev_size = int(baseline.get("size_bytes") or 0)
            prev_name = str(baseline.get("filename") or "healthy_baseline")
            prev_core = int(baseline.get("core_records") or 0)
            raw_tc = baseline.get("core_table_counts")
            if isinstance(raw_tc, dict):
                prev_table_counts = {
                    str(k): int(v)
                    for k, v in raw_tc.items()
                    if isinstance(v, int) and not isinstance(v, bool) and v >= 0
                }
        else:
            prev_candidates: list[tuple[float, int, Path]] = []
            for p in bdir.iterdir():
                if not p.is_file() or not p.name.endswith(".db.gz") or p == newest_path:
                    continue
                if p.name in unhealthy_set:
                    continue
                if not p.name.startswith(("daily_", "manual_", "pre_round_")):
                    continue
                try:
                    st = p.stat()
                    prev_candidates.append((st.st_mtime, int(st.st_size), p))
                except OSError:
                    continue
            if not prev_candidates:
                return None
            prev_candidates.sort(key=lambda x: (x[0], x[2].name), reverse=True)
            probed = False
            for _, cand_size, cand_path in prev_candidates[:5]:
                tmp_probe = bdir / f".baseline_probe_{os.getpid()}_{uuid.uuid4().hex[:8]}.tmp"
                try:
                    ok_p, _ = cls._verify_and_extract_backup(cand_path, tmp_probe)
                    if not ok_p:
                        continue
                    pconn = sqlite3.connect(str(tmp_probe), timeout=10.0)
                    try:
                        prev_table_counts = cls._count_core_records_by_table_conn(pconn)
                        prev_core = sum(prev_table_counts.values())
                    finally:
                        pconn.close()
                    prev_size = cand_size
                    prev_name = cand_path.name
                    probed = True
                    break
                except Exception:
                    continue
                finally:
                    try:
                        if tmp_probe.exists():
                            tmp_probe.unlink()
                    except OSError:
                        pass
            if not probed:
                return "缺少健康基準且無法驗證既有舊備份以建立可信基準，已暫停自動清理"

        # 若剛完成正常換季清理且先前未處於異常保護鎖：
        # 僅豁免換季清理已知刪除的賽季訂閱表差異，跨賽季核心資料表、未預期刪除差異與換季後新寫入之流失均須嚴格檢查
        round_reset = cls._read_backup_round_reset(bdir) if hold_info is None else None
        if round_reset is not None:
            rr_token = str(round_reset.get("reset_token") or "").strip()
            # 嚴格要求 SQLite 必須存在對應的 active_reset_token 且與磁碟標記完全一致，
            # 任何升級前殘留的舊版標記或未授權標記一律採 fail-closed 拒絕。
            if (
                not active_reset_token
                or not rr_token
                or rr_token != active_reset_token
                or (
                    invalidated_reset_token
                    and (
                        invalidated_reset_token == "__all__"
                        or invalidated_reset_token == rr_token
                    )
                )
            ):
                round_reset = None
        if round_reset is not None:
            if prev_table_counts and core_table_counts is not None:
                prev_persistent = sum(int(prev_table_counts.get(t, 0)) for t in cls._PERSISTENT_CORE_TABLES)
                curr_persistent = sum(int(core_table_counts.get(t, 0)) for t in cls._PERSISTENT_CORE_TABLES)
                if prev_persistent > 0 and curr_persistent == 0:
                    return f"跨賽季核心資料表筆數由 {prev_persistent} 異常歸零（前基準 {prev_name}）"
                if prev_persistent >= 10 and curr_persistent < int(prev_persistent * 0.5):
                    return f"跨賽季核心資料表總筆數驟降 ({curr_persistent} < 健康基準 {prev_name} {prev_persistent} 的 50%)"
                for tbl in cls._PERSISTENT_CORE_TABLES:
                    prev_cnt = int(prev_table_counts.get(tbl, 0))
                    curr_cnt = int(core_table_counts.get(tbl, 0))
                    if prev_cnt >= 5 and curr_cnt == 0:
                        return f"跨賽季核心資料表 {tbl} 筆數由 {prev_cnt} 異常歸零（前基準 {prev_name}）"
                    if prev_cnt >= 10 and curr_cnt < int(prev_cnt * 0.5):
                        return f"跨賽季核心資料表 {tbl} 筆數驟降 ({curr_cnt} < 健康基準 {prev_name} {prev_cnt} 的 50%)"
                deleted_map = round_reset.get("deleted_counts")
                if isinstance(deleted_map, dict):
                    for tbl in cls._SEASONAL_CORE_TABLES:
                        prev_cnt = int(prev_table_counts.get(tbl, 0))
                        del_cnt = max(0, int(deleted_map.get(tbl, 0) or 0))
                        expected_cnt = max(0, prev_cnt - del_cnt)
                        curr_cnt = int(core_table_counts.get(tbl, 0))
                        if expected_cnt >= 5 and curr_cnt == 0:
                            return f"換季後賽季表 {tbl} 非預期歸零（預期保留 {expected_cnt} 筆，前基準 {prev_name}）"
                        if expected_cnt >= 10 and curr_cnt < int(expected_cnt * 0.5):
                            return f"換季後賽季表 {tbl} 筆數低於預期 ({curr_cnt} < 預期 {expected_cnt} 的 50%)"
            if seasonal_inserts_since_reset and core_table_counts is not None:
                legit_del_map = seasonal_legit_deletes_since_reset or {}
                for tbl in cls._SEASONAL_CORE_TABLES:
                    inserted_cnt = max(0, int(seasonal_inserts_since_reset.get(tbl, 0) or 0))
                    legit_del_cnt = max(0, int(legit_del_map.get(tbl, 0) or 0))
                    expected_new = max(0, inserted_cnt - legit_del_cnt)
                    curr_cnt = int(core_table_counts.get(tbl, 0))
                    if expected_new >= 1 and curr_cnt == 0:
                        return (
                            f"換季後新賽季表 {tbl} 預期應有 {expected_new} 筆"
                            f"（累計寫入 {inserted_cnt}、合法刪除 {legit_del_cnt}）卻異常歸零（基準快照前流失）"
                        )
                    if expected_new >= 2 and curr_cnt < expected_new:
                        return (
                            f"換季後新賽季表 {tbl} 筆數短少 ({curr_cnt} < 預期 {expected_new}，"
                            f"累計寫入 {inserted_cnt}、合法刪除 {legit_del_cnt}，基準快照前流失)"
                        )
            return None

        # 規則 1a：先前健康基準有實際使用者資料（core_records > 0），但新備份全部歸零
        if prev_core > 0 and core_records == 0:
            return f"關鍵資料表筆數由 {prev_core} 異常歸零（前基準 {prev_name}）"
        # 規則 1b：總核心資料筆數大幅驟降（未歸零但流失超過 50%，例如 1000 筆驟降至 1 筆）
        if prev_core >= 10 and core_records < int(prev_core * 0.5):
            return f"關鍵資料表總筆數驟降 ({core_records} < 健康基準 {prev_name} {prev_core} 的 50%)"
        # 規則 1c：逐表比對核心資料表是否發生大幅流失或整表歸零
        if prev_table_counts and core_table_counts is not None:
            for tbl in cls._CORE_RECORD_TABLES:
                prev_cnt = int(prev_table_counts.get(tbl, 0))
                curr_cnt = int(core_table_counts.get(tbl, 0))
                if prev_cnt >= 5 and curr_cnt == 0:
                    return f"核心資料表 {tbl} 筆數由 {prev_cnt} 異常歸零（前基準 {prev_name}）"
                if prev_cnt >= 10 and curr_cnt < int(prev_cnt * 0.5):
                    return f"核心資料表 {tbl} 筆數驟降 ({curr_cnt} < 健康基準 {prev_name} {prev_cnt} 的 50%)"
        # 規則 2：先前健康基準 >= 4 KiB 時進行體積驟降防呆比對
        if prev_size >= 4096:
            if newest_size < int(prev_size * 0.4):
                return f"新備份體積驟降 ({newest_size} B < 健康基準 {prev_name} {prev_size} B 的 40%)"
            if core_records == 0 and newest_size < int(prev_size * 0.7):
                return f"關鍵資料表筆數為 0 且體積明顯縮水 ({newest_size} B vs 健康基準 {prev_name} {prev_size} B)"
        return None

    NON_DAILY_BACKUP_MAX_DAYS = 30
    _BACKUP_PRUNE_LOCK = threading.RLock()
    _REMOTE_BACKUP_NAME_RE = re.compile(
        r"^(daily|manual|pre_round)_(\d{8})_(\d{6})(?:_[0-9A-Za-z]+)*\.db\.gz(?:\.sha256)?$"
    )

    @classmethod
    def _prune_prefix_backups(
        cls,
        bdir: Path,
        *,
        prefix: str,
        retention_days: int,
        non_daily_max_days: int = NON_DAILY_BACKUP_MAX_DAYS,
        protected_filenames: Iterable[str] | None = None,
    ) -> list[str]:
        """清理單一前綴的過期備份並回傳已刪除的 .db.gz 檔名清單（protected_filenames 內的檔案免於刪除）。"""
        if not bdir.exists():
            return []
        protected = {str(x) for x in (protected_filenames or ()) if x}
        now = time.time()
        matched_with_key: list[tuple[Path, float, str]] = []
        for p in bdir.iterdir():
            try:
                if p.is_file() and p.name.startswith(f"{prefix}_") and p.name.endswith(".db.gz"):
                    matched_with_key.append((p, p.stat().st_mtime, p.name))
            except OSError:
                continue
        matched_with_key.sort(key=lambda item: (item[1], item[2]), reverse=True)
        matched = [item[0] for item in matched_with_key]
        pruned_files: list[str] = []
        if prefix == "daily":
            cutoff = now - max(1, int(retention_days)) * 86400.0
            for idx, p in enumerate(matched):
                if idx == 0 or p.name in protected:
                    continue  # 至少保留最新 1 份，且保護待補傳備份免受刪除
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink()
                        sha_p = p.parent / f"{p.name}.sha256"
                        if sha_p.exists():
                            sha_p.unlink()
                        pruned_files.append(p.name)
                except OSError:
                    pass
        else:
            # manual_ / pre_round_ 嚴格受限於最新 10 份且最長保存 30 天（不受較長的 daily retention_days 放寬）
            max_age_cutoff = now - max(1, int(non_daily_max_days)) * 86400.0
            for idx, p in enumerate(matched):
                if p.name in protected:
                    continue
                try:
                    expired = p.stat().st_mtime < max_age_cutoff
                    if idx >= 10 or expired:
                        p.unlink()
                        sha_p = p.parent / f"{p.name}.sha256"
                        if sha_p.exists():
                            sha_p.unlink()
                        pruned_files.append(p.name)
                except OSError:
                    pass
        return pruned_files

    @classmethod
    def _prune_old_backups(
        cls,
        bdir: Path,
        *,
        prefix: str,
        retention_days: int,
        non_daily_max_days: int = NON_DAILY_BACKUP_MAX_DAYS,
    ) -> int:
        """清理單一前綴的過期備份（向後相容介面）：daily_* 依天數保留（至少保留最新 1 份）；manual_/pre_round_ 保留最新 10 份且最長保留 30 天。"""
        return len(
            cls._prune_prefix_backups(
                bdir,
                prefix=prefix,
                retention_days=retention_days,
                non_daily_max_days=non_daily_max_days,
            )
        )

    @classmethod
    def prune_all_backups(
        cls,
        bdir: Path,
        *,
        retention_days: int = 7,
        extra_prefixes: Iterable[str] = (),
        non_daily_max_days: int = NON_DAILY_BACKUP_MAX_DAYS,
        protected_filenames: Iterable[str] | None = None,
    ) -> list[str]:
        """跨前綴清理所有過期備份（daily / manual / pre_round 及額外指定前綴），避免低頻前綴未觸發而逾期殘留。"""
        prefixes: list[str] = ["daily", "manual", "pre_round"]
        for extra in extra_prefixes:
            ep = str(extra or "").strip()
            if ep and ep not in prefixes:
                prefixes.append(ep)
        pruned_files: list[str] = []
        with cls._BACKUP_PRUNE_LOCK:
            hold = cls.get_backup_prune_hold(bdir)
            if hold is not None:
                _storage_log.warning(
                    "備份異常暫停清理狀態生效中（%s），已略過所有本機備份清理。",
                    hold.get("reason"),
                )
                return []
            for pref in prefixes:
                pruned_files.extend(
                    cls._prune_prefix_backups(
                        bdir,
                        prefix=pref,
                        retention_days=retention_days,
                        non_daily_max_days=non_daily_max_days,
                        protected_filenames=protected_filenames,
                    )
                )
            pruned_files.extend(cls._prune_pre_restore_dirs(bdir))
            pruned_files.extend(cls._prune_corrupted_dirs(bdir))
        return pruned_files

    @classmethod
    def _prune_pre_restore_dirs(
        cls,
        bdir: Path,
        *,
        max_days: int = 7,
        max_keep: int = 5,
    ) -> list[str]:
        """清理還原流程（db-restore.yml）遺留之 pre_restore_* 隔離目錄，最多保留最新 5 份且最長 7 天。"""
        if not bdir.exists():
            return []
        cutoff = time.time() - max(1, int(max_days)) * 86400
        dirs_with_mtime: list[tuple[Path, float]] = []
        for p in bdir.glob("pre_restore_*"):
            try:
                if p.is_dir():
                    dirs_with_mtime.append((p, p.stat().st_mtime))
            except OSError:
                continue
        dirs_with_mtime.sort(key=lambda item: item[1], reverse=True)
        pruned: list[str] = []
        for idx, (d, mtime) in enumerate(dirs_with_mtime):
            try:
                if idx >= max_keep or mtime < cutoff:
                    shutil.rmtree(d)
                    pruned.append(d.name)
            except OSError:
                pass
        return pruned

    @classmethod
    def _prune_corrupted_dirs(
        cls,
        bdir: Path,
        *,
        max_days: int = 7,
        max_keep: int = 5,
    ) -> list[str]:
        """清理啟動自動還原隔離之 corrupted/* 目錄，比照 pre_restore_* 最多保留最新 5 份且最長 7 天。"""
        corrupted_root = bdir / "corrupted"
        if not corrupted_root.is_dir():
            return []
        cutoff = time.time() - max(1, int(max_days)) * 86400
        dirs_with_mtime: list[tuple[Path, float]] = []
        for p in corrupted_root.iterdir():
            try:
                if p.is_dir():
                    dirs_with_mtime.append((p, p.stat().st_mtime))
            except OSError:
                continue
        dirs_with_mtime.sort(key=lambda item: item[1], reverse=True)
        pruned: list[str] = []
        for idx, (d, mtime) in enumerate(dirs_with_mtime):
            try:
                if idx >= max_keep or mtime < cutoff:
                    shutil.rmtree(d)
                    pruned.append(f"corrupted/{d.name}")
            except OSError:
                pass
        return pruned

    def prune_expired_backups(
        self,
        *,
        retention_days: int = 7,
        non_daily_max_days: int = NON_DAILY_BACKUP_MAX_DAYS,
        backup_dir: str | Path | None = None,
        protected_filenames: Iterable[str] | None = None,
    ) -> list[str]:
        """實例方法：立即清理本機備份目錄中所有過期的 daily/manual/pre_round 備份。"""
        bdir = Path(backup_dir) if backup_dir is not None else self.backup_dir
        hold = self.is_backup_prune_held(backup_dir=bdir)
        if hold is not None:
            _storage_log.warning(
                "備份異常暫停清理狀態生效中（%s），已略過所有本機備份清理。",
                hold.get("reason"),
            )
            return []
        return self.prune_all_backups(
            bdir,
            retention_days=retention_days,
            non_daily_max_days=non_daily_max_days,
            protected_filenames=protected_filenames,
        )

    @classmethod
    def select_expired_remote_backups(
        cls,
        uris: Iterable[str],
        *,
        now: float | None = None,
        retention_days: int = 7,
        non_daily_max_days: int = NON_DAILY_BACKUP_MAX_DAYS,
    ) -> list[str]:
        """依檔名內 UTC 時間戳篩選應清理的遠端（GCS）過期備份 URI（成對處理 .db.gz 與 .sha256）。"""
        now_ts = time.time() if now is None else float(now)
        groups: dict[str, dict[str, tuple[float, list[str]]]] = {
            "daily": {},
            "manual": {},
            "pre_round": {},
        }
        for raw_uri in uris:
            uri = str(raw_uri or "").strip()
            if not uri or uri.endswith("/"):
                continue
            # 去除 GCS Object Versioning 的 #GENERATION 後綴，回傳去重後的基本物件 URI 供 --all-versions 刪除所有版本
            base_uri = uri.split("#", 1)[0]
            fname = base_uri.rsplit("/", 1)[-1]
            m = cls._REMOTE_BACKUP_NAME_RE.match(fname)
            if not m:
                continue
            prefix, ymd, hms = m.group(1), m.group(2), m.group(3)
            try:
                ts = datetime.strptime(f"{ymd}_{hms}", "%Y%m%d_%H%M%S").replace(tzinfo=timezone.utc).timestamp()
            except ValueError:
                continue
            base_gz = fname[:-7] if fname.endswith(".sha256") else fname
            bucket_map = groups[prefix]
            if base_gz not in bucket_map:
                bucket_map[base_gz] = (ts, [base_uri])
            elif base_uri not in bucket_map[base_gz][1]:
                bucket_map[base_gz][1].append(base_uri)

        expired_uris: list[str] = []
        daily_cutoff = now_ts - max(1, int(retention_days)) * 86400.0
        non_daily_cutoff = now_ts - max(1, int(non_daily_max_days)) * 86400.0

        for prefix, bucket_map in groups.items():
            ranked = sorted(
                bucket_map.items(),
                key=lambda item: (item[1][0], item[0]),
                reverse=True,
            )
            for idx, (_base_gz, (ts, item_uris)) in enumerate(ranked):
                if prefix == "daily":
                    if idx == 0:
                        continue  # 至少保留最新 1 份
                    if ts < daily_cutoff:
                        expired_uris.extend(item_uris)
                else:
                    if idx >= 10 or ts < non_daily_cutoff:
                        expired_uris.extend(item_uris)
        return expired_uris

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

    @contextmanager
    def _connect_immediate(self) -> Iterator[sqlite3.Connection]:
        """開啟 SQLite 連線並立即取得寫入鎖（BEGIN IMMEDIATE），確保配額檢查與寫入具備原子性。"""
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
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
                    display_name TEXT NOT NULL DEFAULT '',
                    updated_at REAL NOT NULL DEFAULT 0
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS acgn_bind_generations (
                    acgn_user_id TEXT PRIMARY KEY,
                    generation INTEGER NOT NULL DEFAULT 0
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
                    watch_cancel INTEGER NOT NULL DEFAULT 0,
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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_guilds (
                    channel_id INTEGER PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    updated_at REAL NOT NULL DEFAULT 0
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

            if "watch_cancel" not in self._table_columns(conn, "order_alerts"):
                conn.execute(
                    "ALTER TABLE order_alerts ADD COLUMN watch_cancel INTEGER NOT NULL DEFAULT 0"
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

            # 遷移 user_bindings 新增 display_name 欄位（已綁定玩家自訂公開顯示名稱）
            binding_cols = self._table_columns(conn, "user_bindings")
            if "display_name" not in binding_cols:
                conn.execute("ALTER TABLE user_bindings ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")

            # 確保 user_bindings.acgn_user_id 無重複紀錄後再升級為 UNIQUE INDEX
            dedup_cur = conn.execute(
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
            if dedup_cur.rowcount and dedup_cur.rowcount > 0:
                _storage_log.warning(
                    "啟動檢查偵測到 %d 筆重複的 user_bindings.acgn_user_id 紀錄，已保留最新一筆並清理舊重複項。",
                    dedup_cur.rowcount,
                )
            idx_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name='idx_user_bindings_acgn_user_id'"
            ).fetchone()
            if idx_row and idx_row["sql"] and "UNIQUE" not in str(idx_row["sql"]).upper():
                conn.execute("DROP INDEX idx_user_bindings_acgn_user_id")

            self._ensure_indexes(conn)
            self._ensure_seasonal_insert_triggers(conn)

    def _ensure_seasonal_insert_triggers(self, conn: sqlite3.Connection) -> None:
        """為賽季訂閱表建立輕量級 AFTER INSERT 觸發器，原子追蹤換季後新賽季寫入筆數以消除快照前流失盲區。"""
        for tbl in self._SEASONAL_CORE_TABLES:
            key_name = f"{self._META_SEASONAL_INSERT_PREFIX}{tbl}"
            conn.execute(
                f"""
                CREATE TRIGGER IF NOT EXISTS trg_seasonal_insert_{tbl}
                AFTER INSERT ON {tbl}
                BEGIN
                    INSERT INTO bot_meta (key, value)
                    VALUES ('{key_name}', '1')
                    ON CONFLICT(key) DO UPDATE SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT);
                END
                """
            )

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

    def set_meta_many(self, items: dict[str, str]) -> None:
        """在單一 SQLite 交易內原子寫入多筆 bot_meta 鍵值。"""
        if not items:
            return
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO bot_meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                [(str(k), str(v)) for k, v in items.items()],
            )

    _GCS_QUEUE_LOCK = threading.RLock()
    _META_PENDING_GCS_UPLOADS = "pending_gcs_backup_uploads"
    _META_CORRUPT_GCS_UPLOADS = "pending_gcs_backup_uploads_corrupt"
    _META_MISSING_GCS_UPLOADS = "missing_gcs_backup_uploads"

    @staticmethod
    def _parse_pending_gcs_raw(raw: str | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """解析 GCS 待補傳佇列並隔離任何損壞 JSON 或缺少必要欄位的項目。"""
        if not raw:
            return ([], [])
        now_i = int(time.time())
        try:
            parsed = json.loads(raw)
        except Exception as exc:
            return (
                [],
                [{"reason": f"corrupt_json:{type(exc).__name__}", "raw": str(raw)[:2000], "detected_at": now_i}],
            )
        if not isinstance(parsed, list):
            return (
                [],
                [{"reason": "non_list_payload", "raw": str(raw)[:2000], "detected_at": now_i}],
            )
        valid: list[dict[str, Any]] = []
        corrupt: list[dict[str, Any]] = []
        for elem in parsed:
            if (
                isinstance(elem, dict)
                and isinstance(elem.get("filename"), str)
                and elem["filename"].strip()
                and isinstance(elem.get("gz_path"), str)
                and elem["gz_path"].strip()
                and isinstance(elem.get("sha256_path"), str)
                and elem["sha256_path"].strip()
            ):
                valid.append(elem)
            else:
                corrupt.append({"reason": "invalid_queue_entry", "entry": elem, "detected_at": now_i})
        return (valid, corrupt)

    @classmethod
    def _quarantine_corrupt_gcs_entries_conn(
        cls,
        conn: sqlite3.Connection,
        corrupt_entries: list[dict[str, Any]],
    ) -> None:
        if not corrupt_entries:
            return
        row = conn.execute(
            "SELECT value FROM bot_meta WHERE key = ?",
            (cls._META_CORRUPT_GCS_UPLOADS,),
        ).fetchone()
        existing: list[Any] = []
        if row and row[0]:
            try:
                loaded = json.loads(row[0])
                if isinstance(loaded, list):
                    existing = loaded
            except Exception:
                existing = [{"reason": "previous_corrupt_quarantine", "raw": str(row[0])[:1000]}]
        existing.extend(corrupt_entries)
        conn.execute(
            """
            INSERT INTO bot_meta (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (
                cls._META_CORRUPT_GCS_UPLOADS,
                json.dumps(existing[-100:], ensure_ascii=False, separators=(",", ":")),
            ),
        )

    def load_pending_gcs_uploads(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """在 SQLite 交易內讀取待補傳佇列；若發現損壞或殘缺項目則隔離至專屬鍵而非靜默丟棄。"""
        with self._GCS_QUEUE_LOCK:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT value FROM bot_meta WHERE key = ?",
                    (self._META_PENDING_GCS_UPLOADS,),
                ).fetchone()
                raw = str(row[0]) if row and row[0] is not None else None
                valid, corrupt = self._parse_pending_gcs_raw(raw)
                if corrupt:
                    self._quarantine_corrupt_gcs_entries_conn(conn, corrupt)
                    conn.execute(
                        """
                        INSERT INTO bot_meta (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value
                        """,
                        (
                            self._META_PENDING_GCS_UPLOADS,
                            json.dumps(valid, ensure_ascii=False, separators=(",", ":")),
                        ),
                    )
                return (valid, corrupt)

    def enqueue_pending_gcs_upload(
        self,
        *,
        filename: str,
        gz_path: str,
        sha256_path: str,
        prefix: str = "daily",
    ) -> tuple[int, list[dict[str, Any]]]:
        """在 SQLite BEGIN IMMEDIATE 交易內原子加入待補傳項目，避免並發讀改寫覆蓋。"""
        with self._GCS_QUEUE_LOCK:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT value FROM bot_meta WHERE key = ?",
                    (self._META_PENDING_GCS_UPLOADS,),
                ).fetchone()
                raw = str(row[0]) if row and row[0] is not None else None
                valid, corrupt = self._parse_pending_gcs_raw(raw)
                if corrupt:
                    self._quarantine_corrupt_gcs_entries_conn(conn, corrupt)
                valid = [it for it in valid if str(it.get("filename") or "") != filename]
                valid.append(
                    {
                        "filename": str(filename),
                        "gz_path": str(gz_path),
                        "sha256_path": str(sha256_path),
                        "prefix": str(prefix or "daily"),
                        "queued_at": int(time.time()),
                    }
                )
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (
                        self._META_PENDING_GCS_UPLOADS,
                        json.dumps(valid, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
                return (len(valid), corrupt)

    def remove_pending_gcs_upload(self, filename: str) -> tuple[bool, list[dict[str, Any]]]:
        """在 SQLite BEGIN IMMEDIATE 交易內原子移除單一已完成補傳項目，避免覆蓋並發新增項目。"""
        with self._GCS_QUEUE_LOCK:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT value FROM bot_meta WHERE key = ?",
                    (self._META_PENDING_GCS_UPLOADS,),
                ).fetchone()
                raw = str(row[0]) if row and row[0] is not None else None
                valid, corrupt = self._parse_pending_gcs_raw(raw)
                if corrupt:
                    self._quarantine_corrupt_gcs_entries_conn(conn, corrupt)
                new_valid = [it for it in valid if str(it.get("filename") or "") != filename]
                removed = len(new_valid) != len(valid)
                if removed or corrupt:
                    conn.execute(
                        """
                        INSERT INTO bot_meta (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value
                        """,
                        (
                            self._META_PENDING_GCS_UPLOADS,
                            json.dumps(new_valid, ensure_ascii=False, separators=(",", ":")),
                        ),
                    )
                return (removed, corrupt)

    def record_missing_gcs_upload(self, item: dict[str, Any]) -> None:
        """在單一 SQLite 交易內將本機遺失之待補傳項目移至遺失紀錄清單。"""
        fname = str(item.get("filename") or "")
        with self._GCS_QUEUE_LOCK:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT value FROM bot_meta WHERE key = ?",
                    (self._META_PENDING_GCS_UPLOADS,),
                ).fetchone()
                raw = str(row[0]) if row and row[0] is not None else None
                valid, corrupt = self._parse_pending_gcs_raw(raw)
                if corrupt:
                    self._quarantine_corrupt_gcs_entries_conn(conn, corrupt)
                new_valid = [it for it in valid if str(it.get("filename") or "") != fname]
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (
                        self._META_PENDING_GCS_UPLOADS,
                        json.dumps(new_valid, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
                mrow = conn.execute(
                    "SELECT value FROM bot_meta WHERE key = ?",
                    (self._META_MISSING_GCS_UPLOADS,),
                ).fetchone()
                missing_list: list[Any] = []
                if mrow and mrow[0]:
                    try:
                        loaded = json.loads(mrow[0])
                        if isinstance(loaded, list):
                            missing_list = loaded
                    except Exception:
                        missing_list = []
                entry = dict(item)
                entry["missing_detected_at"] = int(time.time())
                missing_list = [
                    m for m in missing_list
                    if isinstance(m, dict) and str(m.get("filename") or "") != fname
                ]
                missing_list.append(entry)
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (
                        self._META_MISSING_GCS_UPLOADS,
                        json.dumps(missing_list[-50:], ensure_ascii=False, separators=(",", ":")),
                    ),
                )
        self.remove_pending_gcs_fallback(fname)

    def _quarantine_pending_gcs_fallback_corrupt(self, corrupt_entries: list[dict[str, Any]]) -> bool:
        """將檔案系統備援佇列中的損壞或缺欄位紀錄原子隔離至獨立 quarantine 檔，避免覆寫遺失。"""
        if not corrupt_entries:
            return True
        q_path = self.backup_dir / self._PENDING_GCS_FALLBACK_CORRUPT_FILENAME
        tmp_path = self.backup_dir / f".{self._PENDING_GCS_FALLBACK_CORRUPT_FILENAME}.tmp"
        try:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            existing: list[Any] = []
            if q_path.is_file():
                try:
                    loaded = json.loads(q_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, list):
                        existing = loaded
                    else:
                        existing = [{"reason": "quarantine_non_list", "raw": str(loaded)[:500], "detected_at": int(time.time())}]
                except Exception:
                    existing = [{"reason": "quarantine_unparseable", "raw": q_path.read_text(encoding="utf-8", errors="replace")[:500], "detected_at": int(time.time())}]
            now_ts = int(time.time())
            for item in corrupt_entries:
                rec = dict(item)
                rec.setdefault("detected_at", now_ts)
                rec.setdefault("source", "filesystem_fallback")
                existing.append(rec)
            tmp_path.write_text(
                json.dumps(existing[-100:], ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            os.replace(str(tmp_path), str(q_path))
            return True
        except OSError as exc:
            _storage_log.warning("隔離檔案系統備援 GCS 佇列損壞資料失敗 (%s): %s", q_path, exc)
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            return False

    def load_pending_gcs_fallback(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """讀取備份目錄下的檔案系統備援 GCS 待補傳清單；若發現損壞或缺欄位項目則先原子隔離後再清理。"""
        fb_path = self.backup_dir / self._PENDING_GCS_FALLBACK_FILENAME
        tmp_path = self.backup_dir / f".{self._PENDING_GCS_FALLBACK_FILENAME}.tmp"
        with self._GCS_QUEUE_LOCK:
            if not fb_path.is_file():
                return ([], [])
            try:
                raw = fb_path.read_text(encoding="utf-8")
                valid, corrupt = self._parse_pending_gcs_raw(raw)
                if corrupt:
                    q_ok = self._quarantine_pending_gcs_fallback_corrupt(corrupt)
                    if q_ok:
                        if not valid:
                            fb_path.unlink(missing_ok=True)
                        else:
                            tmp_path.write_text(
                                json.dumps(valid, ensure_ascii=False, separators=(",", ":")),
                                encoding="utf-8",
                            )
                            os.replace(str(tmp_path), str(fb_path))
                return (valid, corrupt)
            except OSError as exc:
                _storage_log.warning("讀取檔案系統備援 GCS 佇列失敗 (%s): %s", fb_path, exc)
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
                return ([], [{"reason": f"fallback_read_error:{type(exc).__name__}", "raw": str(exc)[:300]}])

    def enqueue_pending_gcs_fallback(
        self,
        *,
        filename: str,
        gz_path: str,
        sha256_path: str,
        prefix: str = "daily",
    ) -> tuple[bool, list[dict[str, Any]]]:
        """將待補傳 GCS 項目原子寫入檔案系統備援清單；若舊檔損壞則先隔離再寫入，隔離失敗時拒絕覆寫。"""
        fb_path = self.backup_dir / self._PENDING_GCS_FALLBACK_FILENAME
        tmp_path = self.backup_dir / f".{self._PENDING_GCS_FALLBACK_FILENAME}.tmp"
        with self._GCS_QUEUE_LOCK:
            corrupt: list[dict[str, Any]] = []
            try:
                self.backup_dir.mkdir(parents=True, exist_ok=True)
                existing: list[dict[str, Any]] = []
                if fb_path.is_file():
                    valid, corrupt = self._parse_pending_gcs_raw(fb_path.read_text(encoding="utf-8"))
                    if corrupt:
                        if not self._quarantine_pending_gcs_fallback_corrupt(corrupt):
                            # 無法安全隔離損壞舊檔時採 fail-closed，拒絕直接覆寫以免遺失原始紀錄
                            return (False, corrupt)
                    existing = [it for it in valid if str(it.get("filename") or "") != filename]
                existing.append(
                    {
                        "filename": str(filename),
                        "gz_path": str(gz_path),
                        "sha256_path": str(sha256_path),
                        "prefix": str(prefix or "daily"),
                        "queued_at": int(time.time()),
                    }
                )
                tmp_path.write_text(
                    json.dumps(existing, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8",
                )
                os.replace(str(tmp_path), str(fb_path))
                return (True, corrupt)
            except OSError as exc:
                _storage_log.warning("寫入檔案系統備援 GCS 佇列失敗 (%s): %s", fb_path, exc)
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
                return (False, corrupt)

    def remove_pending_gcs_fallback(self, filename: str) -> tuple[bool, list[dict[str, Any]]]:
        """從檔案系統備援待補傳清單移除單一已完成項目；若舊檔損壞則先隔離，隔離失敗時拒絕覆寫。"""
        fb_path = self.backup_dir / self._PENDING_GCS_FALLBACK_FILENAME
        tmp_path = self.backup_dir / f".{self._PENDING_GCS_FALLBACK_FILENAME}.tmp"
        with self._GCS_QUEUE_LOCK:
            if not fb_path.is_file():
                return (False, [])
            corrupt: list[dict[str, Any]] = []
            try:
                valid, corrupt = self._parse_pending_gcs_raw(fb_path.read_text(encoding="utf-8"))
                if corrupt:
                    if not self._quarantine_pending_gcs_fallback_corrupt(corrupt):
                        return (False, corrupt)
                new_valid = [it for it in valid if str(it.get("filename") or "") != filename]
                removed = len(new_valid) != len(valid)
                if removed or corrupt:
                    if not new_valid:
                        fb_path.unlink(missing_ok=True)
                    else:
                        tmp_path.write_text(
                            json.dumps(new_valid, ensure_ascii=False, separators=(",", ":")),
                            encoding="utf-8",
                        )
                        os.replace(str(tmp_path), str(fb_path))
                return (removed, corrupt)
            except OSError as exc:
                _storage_log.warning("更新檔案系統備援 GCS 佇列失敗 (%s): %s", fb_path, exc)
                try:
                    if tmp_path.exists():
                        tmp_path.unlink()
                except OSError:
                    pass
                return (False, corrupt)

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
          單一公司 vip_alerts（scope='company'）、foundation_invest_alerts 與舊賽季快照／送達紀錄
        - 保留 user_bindings（帳號綁定）、全帳號 VIP 監察（vip_alerts 中 scope IN ('all_vip', 'all_holdings')）
          與 foundation_alerts／market_event_alerts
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
        has_backup_dir = self.backup_dir.is_dir()
        new_reset_token = uuid.uuid4().hex if has_backup_dir else ""
        with self._connect() as conn:
            for kind, table_name in cleared_tables:
                where_extra = " AND scope = 'company'" if table_name == "vip_alerts" else ""
                rows = conn.execute(
                    f"""
                    SELECT channel_id, user_id, COUNT(*) AS c
                    FROM {table_name}
                    WHERE user_id NOT IN (SELECT user_id FROM blacklisted_users){where_extra}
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
            del_vip = conn.execute("DELETE FROM vip_alerts WHERE scope = 'company'").rowcount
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

            # 同交易歸零新賽季寫入與合法刪除計數；不可於此提前刪除舊失效鍵，避免新標記寫入失敗時舊標記復活
            for tbl in self._SEASONAL_CORE_TABLES:
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value) VALUES (?, '0')
                    ON CONFLICT(key) DO UPDATE SET value = '0'
                    """,
                    (f"{self._META_SEASONAL_INSERT_PREFIX}{tbl}",),
                )
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value) VALUES (?, '0')
                    ON CONFLICT(key) DO UPDATE SET value = '0'
                    """,
                    (f"{self._META_SEASONAL_LEGIT_DELETE_PREFIX}{tbl}",),
                )
            if has_backup_dir and new_reset_token:
                # 先於同交易內提交新一代 active_reset_token（不提前刪除舊失效鍵）：
                # 若程式在寫入標記檔前中止，磁碟上無對應新 token 將自動 fail-closed；
                # 若標記檔成功原子替換，則 SQLite 與磁碟權杖立即一致，無兩階段視窗。
                conn.execute(
                    """
                    INSERT INTO bot_meta (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (self._META_ROUND_RESET_ACTIVE_TOKEN, new_reset_token),
                )
            kept_bindings = conn.execute("SELECT COUNT(*) AS c FROM user_bindings").fetchone()["c"]
            kept_users = conn.execute("SELECT COUNT(*) AS c FROM saved_users").fetchone()["c"]

        round_reset_marker_written = True
        if has_backup_dir:
            round_reset_marker_written = self._write_backup_round_reset(
                self.backup_dir,
                old_round_id=old_rid,
                new_round_id=new_rid,
                reset_token=new_reset_token,
                deleted_counts={
                    "scheduled_subs": int(del_sched),
                    "price_alerts": int(del_price),
                    "target_price_alerts": int(del_target),
                    "order_alerts": int(del_orders),
                    "trade_alerts": int(del_trades),
                    "vip_alerts": int(del_vip),
                    "foundation_invest_alerts": int(del_found_invest),
                },
            )
            try:
                with self._connect() as conn:
                    if round_reset_marker_written:
                        # 新標記檔已成功原子替換，此時才安全清除舊失效鍵（特別是 __all__）
                        conn.execute(
                            "DELETE FROM bot_meta WHERE key = ?",
                            (self._META_ROUND_RESET_INVALIDATED_TOKEN,),
                        )
                    else:
                        # 新標記寫入失敗時撤銷剛提交的有效權杖並保留既有失效鍵；若磁碟已有殘留舊標記亦鎖死其權杖
                        conn.execute(
                            "DELETE FROM bot_meta WHERE key = ?",
                            (self._META_ROUND_RESET_ACTIVE_TOKEN,),
                        )
                        stale_marker = self._read_backup_round_reset(self.backup_dir)
                        if stale_marker is not None:
                            stale_tok = str(stale_marker.get("reset_token") or "__all__")
                            existing_inv = self._read_round_reset_invalidated_token_conn(conn)
                            if not existing_inv or (existing_inv != "__all__" and existing_inv != stale_tok):
                                conn.execute(
                                    """
                                    INSERT INTO bot_meta (key, value) VALUES (?, ?)
                                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                                    """,
                                    (self._META_ROUND_RESET_INVALIDATED_TOKEN, stale_tok),
                                )
            except Exception as exc:
                _storage_log.warning("更新換季備份權杖狀態失敗: %s", exc)

        return {
            "round_reset_marker_written": round_reset_marker_written,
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
    @staticmethod
    def _get_acgn_bind_generation_conn(conn: sqlite3.Connection, acgn_user_id: str) -> int:
        aid = (acgn_user_id or "").strip()
        if not aid:
            return 0
        row = conn.execute(
            "SELECT generation FROM acgn_bind_generations WHERE acgn_user_id = ?",
            (aid,),
        ).fetchone()
        return int(row["generation"]) if row else 0

    @staticmethod
    def _bump_acgn_bind_generation_conn(conn: sqlite3.Connection, acgn_user_id: str) -> int:
        aid = (acgn_user_id or "").strip()
        if not aid:
            return 0
        conn.execute(
            """
            INSERT INTO acgn_bind_generations (acgn_user_id, generation)
            VALUES (?, 1)
            ON CONFLICT(acgn_user_id) DO UPDATE SET generation = generation + 1
            """,
            (aid,),
        )
        row = conn.execute(
            "SELECT generation FROM acgn_bind_generations WHERE acgn_user_id = ?",
            (aid,),
        ).fetchone()
        return int(row["generation"]) if row else 1

    def get_acgn_bind_generation(self, acgn_user_id: str) -> int:
        """讀取指定 ACGN 帳號在 SQLite 內的原子綁定狀態代次。"""
        aid = (acgn_user_id or "").strip()
        if not aid:
            return 0
        with self._connect() as conn:
            return self._get_acgn_bind_generation_conn(conn, aid)

    def bind_account(
        self,
        discord_user_id: int,
        acgn_user_id: str,
        acgn_user_name: str,
        *,
        sync_roster: bool = False,
        expected_acgn_generation: int | None = None,
    ) -> tuple[str, BoundAccount | None]:
        """
        1 對 1 綁定 Discord 帳號與 ACGN 帳號（禁止重複綁定，BEGIN IMMEDIATE 序列化）。
        回傳 (status, existing_binding)：
        - ("ok", None)                 : 綁定成功
        - ("already_bound_same", row)  : 此 Discord 帳號已綁定同一個 ACGN 帳號
        - ("already_bound_other", row) : 此 Discord 帳號已綁定其他 ACGN 帳號（須先 /unbind）
        - ("acgn_taken", row)          : 此 ACGN 帳號已被其他 Discord 帳號綁定
        - ("stale_generation", None)   : 目標 ACGN 帳號代次已於交易前變更（作廢）
        """
        uid = int(discord_user_id)
        now = time.time()
        with self._connect_immediate() as conn:
            if expected_acgn_generation is not None:
                current_gen = self._get_acgn_bind_generation_conn(conn, acgn_user_id)
                if current_gen != int(expected_acgn_generation):
                    return ("stale_generation", None)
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
                    if sync_roster:
                        self._upsert_user_conn(
                            conn,
                            user_id=acgn_user_id,
                            name=acgn_user_name or existing.acgn_user_name,
                            now=now,
                        )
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
                    if existing.acgn_user_id == acgn_user_id:
                        if sync_roster:
                            self._upsert_user_conn(
                                conn,
                                user_id=acgn_user_id,
                                name=acgn_user_name or existing.acgn_user_name,
                                now=now,
                            )
                        return ("already_bound_same", existing)
                    return ("already_bound_other", existing)
                conflict_other = conn.execute(
                    "SELECT discord_user_id, acgn_user_id, acgn_user_name, updated_at FROM user_bindings WHERE acgn_user_id = ? LIMIT 1",
                    (acgn_user_id,),
                ).fetchone()
                return ("acgn_taken", BoundAccount(**dict(conflict_other)) if conflict_other else None)
            self._bump_acgn_bind_generation_conn(conn, acgn_user_id)
            if sync_roster:
                self._upsert_user_conn(
                    conn,
                    user_id=acgn_user_id,
                    name=acgn_user_name,
                    now=now,
                )
        return ("ok", None)

    def unbind_account_returning(self, discord_user_id: int) -> BoundAccount | None:
        """於單一 BEGIN IMMEDIATE 寫入交易內解除指定 Discord 帳號綁定，並回傳實際刪除的舊紀錄。"""
        uid = int(discord_user_id)
        with self._connect_immediate() as conn:
            old_row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name,
                       COALESCE(display_name, '') AS display_name, updated_at
                FROM user_bindings
                WHERE discord_user_id = ?
                """,
                (uid,),
            ).fetchone()
            if not old_row:
                return None
            removed = BoundAccount(**dict(old_row))
            cur = conn.execute(
                "DELETE FROM user_bindings WHERE discord_user_id = ?",
                (uid,),
            )
            if cur.rowcount > 0:
                self._prune_vip_deliveries_on_unbind_conn(conn, uid)
                if removed.acgn_user_id:
                    self._bump_acgn_bind_generation_conn(conn, str(removed.acgn_user_id))
                    self._cleanup_vip_user_snapshot_if_unmonitored_conn(
                        conn, str(removed.acgn_user_id)
                    )
                return removed
            return None

    def unbind_account(self, discord_user_id: int) -> bool:
        return self.unbind_account_returning(discord_user_id) is not None

    def unbind_account_if_matches(
        self,
        discord_user_id: int,
        expected_acgn_user_id: str,
        expected_updated_at: float,
    ) -> tuple[str, BoundAccount | None]:
        """於單一 SQLite 寫入交易內執行 Compare-and-Delete，避免過期確認面板誤刪新綁定。"""
        uid = int(discord_user_id)
        exp_acgn = str(expected_acgn_user_id or "").strip()
        exp_ts = float(expected_updated_at)
        with self._connect_immediate() as conn:
            row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name,
                       COALESCE(display_name, '') AS display_name, updated_at
                FROM user_bindings
                WHERE discord_user_id = ?
                """,
                (uid,),
            ).fetchone()
            if not row:
                return ("not_found", None)
            current = BoundAccount(**dict(row))
            if current.acgn_user_id != exp_acgn or abs(float(current.updated_at) - exp_ts) > 1e-6:
                return ("changed", current)
            cur = conn.execute(
                """
                DELETE FROM user_bindings
                WHERE discord_user_id = ? AND acgn_user_id = ? AND updated_at = ?
                """,
                (uid, current.acgn_user_id, current.updated_at),
            )
            if cur.rowcount > 0:
                self._prune_vip_deliveries_on_unbind_conn(conn, uid)
                if current.acgn_user_id:
                    self._bump_acgn_bind_generation_conn(conn, str(current.acgn_user_id))
                    self._cleanup_vip_user_snapshot_if_unmonitored_conn(
                        conn, str(current.acgn_user_id)
                    )
                return ("deleted", None)
            return ("not_found", None)

    def get_bound_account(self, discord_user_id: int) -> BoundAccount | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name,
                       COALESCE(display_name, '') AS display_name, updated_at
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
                SELECT discord_user_id, acgn_user_id, acgn_user_name,
                       COALESCE(display_name, '') AS display_name, updated_at
                FROM user_bindings
                WHERE acgn_user_id = ?
                LIMIT 1
                """,
                (aid,),
            ).fetchone()
        if not row:
            return None
        return BoundAccount(**dict(row))

    def list_bound_discord_ids_by_acgn_id(self, acgn_user_id: str) -> list[int]:
        """依 ACGN User ID 查詢目前所有已綁定的 Discord User ID（遞增排序，供批次解綁鎖序使用）。"""
        aid = (acgn_user_id or "").strip()
        if not aid:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT discord_user_id
                FROM user_bindings
                WHERE acgn_user_id = ?
                ORDER BY discord_user_id ASC
                """,
                (aid,),
            ).fetchall()
        return [int(r["discord_user_id"]) for r in rows]

    def set_bound_display_name(
        self,
        discord_user_id: int,
        display_name: str,
    ) -> BoundAccount | None:
        """更新已綁定玩家的公開顯示名稱（留空代表清除並恢復官方名稱；禁止包含網址）。未綁定時回傳 None。"""
        uid = int(discord_user_id)
        raw_clean = _BIDI_CONTROL_RE.sub(
            "",
            re.sub(r"[\r\n\t\x00-\x1f]+", " ", str(display_name or "")),
        ).strip()
        if raw_clean and contains_disallowed_display_name_url(raw_clean):
            raise ValueError("公開顯示名稱不可包含網址或邀請連結。")
        clean = raw_clean[:40]
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE user_bindings
                SET display_name = ?, updated_at = ?
                WHERE discord_user_id = ?
                """,
                (clean, now, uid),
            )
            if cur.rowcount <= 0:
                return None
            row = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name,
                       COALESCE(display_name, '') AS display_name, updated_at
                FROM user_bindings
                WHERE discord_user_id = ?
                """,
                (uid,),
            ).fetchone()
        return BoundAccount(**dict(row)) if row else None

    def get_all_bound_display_names(self) -> dict[str, str]:
        """取得所有已綁定玩家自訂的公開顯示名稱對照表 {acgn_user_id: display_name}。"""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT acgn_user_id, TRIM(COALESCE(display_name, '')) AS display_name
                FROM user_bindings
                WHERE TRIM(COALESCE(display_name, '')) != ''
                """
            ).fetchall()
        return {
            str(r["acgn_user_id"]): str(r["display_name"])
            for r in rows
            if r["acgn_user_id"] and not contains_disallowed_display_name_url(str(r["display_name"]))
        }

    def force_bind_account(
        self,
        discord_user_id: int,
        acgn_user_id: str,
        acgn_user_name: str,
        overwrite: bool = False,
        *,
        sync_roster: bool = True,
    ) -> tuple[str, list[BoundAccount]]:
        """
        限 Bot 擁有者／管理員使用的強制綁定（免簡介驗證）。
        - overwrite=False：維持 1 對 1 唯一檢查，衝突時不覆蓋並回傳衝突紀錄；相同綁定回傳 already_bound_same 並於同交易補寫名冊。
        - overwrite=True ：若現有綁定即為同一對 (uid, aid)，保留既有 display_name 並回傳 already_bound_same；否則於單一交易內解除衝突綁定、建立新綁定並同步玩家名冊。
        """
        uid = int(discord_user_id)
        aid = acgn_user_id.strip()
        if not overwrite:
            status, conflict = self.bind_account(
                uid,
                aid,
                acgn_user_name,
                sync_roster=sync_roster,
            )
            return (status, [conflict] if conflict is not None else [])

        now = time.time()
        with self._connect_immediate() as conn:
            rows = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name,
                       COALESCE(display_name, '') AS display_name, updated_at
                FROM user_bindings
                WHERE discord_user_id = ? OR acgn_user_id = ?
                """,
                (uid, aid),
            ).fetchall()
            replaced = [BoundAccount(**dict(r)) for r in rows]
            if (
                len(replaced) == 1
                and replaced[0].discord_user_id == uid
                and replaced[0].acgn_user_id == aid
            ):
                conn.execute(
                    """
                    UPDATE user_bindings
                    SET acgn_user_name = ?, updated_at = ?
                    WHERE discord_user_id = ?
                    """,
                    (acgn_user_name, now, uid),
                )
                if sync_roster:
                    self._upsert_user_conn(
                        conn,
                        user_id=aid,
                        name=acgn_user_name,
                        now=now,
                    )
                return ("already_bound_same", replaced)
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
            self._bump_acgn_bind_generation_conn(conn, aid)
            for old_acc in replaced:
                if old_acc.acgn_user_id and old_acc.acgn_user_id != aid:
                    self._bump_acgn_bind_generation_conn(conn, old_acc.acgn_user_id)
                if old_acc.discord_user_id != uid or old_acc.acgn_user_id != aid:
                    self._prune_vip_deliveries_on_unbind_conn(conn, old_acc.discord_user_id)
                    self._cleanup_vip_user_snapshot_if_unmonitored_conn(
                        conn, old_acc.acgn_user_id
                    )
            if sync_roster:
                self._upsert_user_conn(
                    conn,
                    user_id=aid,
                    name=acgn_user_name,
                    now=now,
                )
        return ("ok", replaced)

    def unbind_by_acgn_user_id(self, acgn_user_id: str) -> list[BoundAccount]:
        """依 ACGN User ID 強制解除對應的所有 Discord 綁定紀錄（BEGIN IMMEDIATE），回傳實際移除清單。"""
        aid = (acgn_user_id or "").strip()
        if not aid:
            return []
        with self._connect_immediate() as conn:
            rows = conn.execute(
                """
                SELECT discord_user_id, acgn_user_id, acgn_user_name,
                       COALESCE(display_name, '') AS display_name, updated_at
                FROM user_bindings
                WHERE acgn_user_id = ?
                """,
                (aid,),
            ).fetchall()
            self._bump_acgn_bind_generation_conn(conn, aid)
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

    @staticmethod
    def _upsert_user_conn(
        conn: sqlite3.Connection,
        *,
        user_id: str,
        name: str,
        rank_pos: int | None = None,
        rank_wealth: int = 0,
        roles: list[str] | None = None,
        now: float | None = None,
    ) -> None:
        """在既有 SQLite 交易內寫入或更新全域公開玩家名冊。"""
        ts = time.time() if now is None else float(now)
        roles_json = json.dumps(list(roles), ensure_ascii=False) if roles is not None else None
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
                ts,
                roles_json,
                roles_json,
            ),
        )

    def upsert_user(
        self,
        user_id: str,
        name: str,
        rank_pos: int | None = None,
        rank_wealth: int = 0,
        roles: list[str] | None = None,
    ) -> None:
        """寫入或更新全域公開玩家名冊（不含個人釘選與別稱）。"""
        with self._connect() as conn:
            self._upsert_user_conn(
                conn,
                user_id=user_id,
                name=name,
                rank_pos=rank_pos,
                rank_wealth=rank_wealth,
                roles=roles,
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

    def get_user_roster_aliases(self, discord_user_id: int) -> dict[str, str]:
        """取得指定 Discord 使用者設定的個人名冊別稱對照表 {acgn_user_id: alias}。"""
        uid = int(discord_user_id)
        if uid <= 0:
            return {}
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT user_id, TRIM(COALESCE(alias, '')) AS alias
                FROM user_roster_prefs
                WHERE discord_user_id = ? AND TRIM(COALESCE(alias, '')) != ''
                """,
                (uid,),
            ).fetchall()
        return {str(r["user_id"]): str(r["alias"]) for r in rows if r["user_id"]}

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
        *,
        quota_limit: int = 0,
    ) -> None:
        now = time.time()
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "scheduled",
                    quota_limit,
                    channel_id=channel_id,
                    existing_key=company_id,
                )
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
            self._record_seasonal_legit_delete_conn(conn, "scheduled_subs", cur.rowcount)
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
        *,
        quota_limit: int = 0,
    ) -> None:
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "price",
                    quota_limit,
                    channel_id=channel_id,
                    existing_key=company_id,
                )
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
            self._record_seasonal_legit_delete_conn(conn, "price_alerts", cur.rowcount)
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
        *,
        quota_limit: int = 0,
    ) -> int:
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "target",
                    quota_limit,
                    channel_id=channel_id,
                )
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
            self._record_seasonal_legit_delete_conn(conn, "target_price_alerts", cur.rowcount)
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
            cur = conn.execute("DELETE FROM target_price_alerts WHERE id = ?", (int(alert_id),))
            self._record_seasonal_legit_delete_conn(conn, "target_price_alerts", cur.rowcount)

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
        *,
        watch_cancel: bool | None = None,
        quota_limit: int = 0,
    ) -> None:
        seen_json = json.dumps(list(seen_order_ids or []), ensure_ascii=False)
        watch_cancel_int = 1 if watch_cancel else 0
        watch_cancel_override = None if watch_cancel is None else watch_cancel_int
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "order",
                    quota_limit,
                    channel_id=channel_id,
                    existing_key=company_id,
                )
            conn.execute(
                """
                INSERT INTO order_alerts (channel_id, user_id, company_id, company_name, watch_type, seen_order_ids, watch_cancel)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, company_id) DO UPDATE SET
                    company_name = excluded.company_name,
                    watch_type = excluded.watch_type,
                    seen_order_ids = excluded.seen_order_ids,
                    watch_cancel = CASE WHEN ? IS NULL THEN order_alerts.watch_cancel ELSE excluded.watch_cancel END
                """,
                (
                    int(channel_id),
                    int(user_id),
                    company_id,
                    company_name,
                    watch_type,
                    seen_json,
                    watch_cancel_int,
                    watch_cancel_override,
                ),
            )
            if watch_cancel is None:
                wc_row = conn.execute(
                    "SELECT watch_cancel FROM order_alerts WHERE channel_id = ? AND user_id = ? AND company_id = ?",
                    (int(channel_id), int(user_id), company_id),
                ).fetchone()
                eff_watch_cancel = bool(wc_row["watch_cancel"]) if wc_row else False
            else:
                eff_watch_cancel = bool(watch_cancel)

            if not eff_watch_cancel:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(
                        f"cancel:{company_id}:",
                        f"catchup_overflow:cancel:{company_id}:",
                    ),
                )
            elif watch_type in ("buy", "sell"):
                def _keep_matching_cancel_side(ev_key: str, _ch_id: int) -> bool:
                    ep = ev_key.split(":")
                    if ev_key.startswith("cancel:"):
                        ev_side = ep[2] if len(ep) >= 4 and ep[2] in ("buy", "sell", "unknown") else ""
                        return ev_side == watch_type
                    if ev_key.startswith("catchup_overflow:cancel:"):
                        ev_side = ep[3] if len(ep) >= 6 and ep[3] in ("buy", "sell", "unknown") else ""
                        return ev_side == watch_type
                    return True

                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(
                        f"cancel:{company_id}:",
                        f"catchup_overflow:cancel:{company_id}:",
                    ),
                    keep_event_fn=_keep_matching_cancel_side,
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
            self._record_seasonal_legit_delete_conn(conn, "order_alerts", cur.rowcount)
            removed = cur.rowcount > 0
            if removed:
                self._prune_user_from_pending_deliveries_conn(
                    conn,
                    int(user_id),
                    channel_id=int(channel_id),
                    event_prefixes=(
                        f"order:{company_id}:",
                        f"catchup_overflow:order:{company_id}:",
                        f"cancel:{company_id}:",
                        f"catchup_overflow:cancel:{company_id}:",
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
            watch_cancel=bool(r["watch_cancel"]),
        )

    def list_all_order_alerts(self) -> list[OrderAlertSub]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, watch_type, seen_order_ids, watch_cancel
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
                    SELECT channel_id, user_id, company_id, company_name, watch_type, seen_order_ids, watch_cancel
                    FROM order_alerts
                    WHERE channel_id = ? AND (user_id = ? OR user_id = 0)
                    ORDER BY company_name
                    """,
                    (int(channel_id), int(user_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel_id, user_id, company_id, company_name, watch_type, seen_order_ids, watch_cancel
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
        *,
        quota_limit: int = 0,
    ) -> None:
        seen_json = json.dumps(list(seen_foundation_ids or []), ensure_ascii=False)
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "foundation",
                    quota_limit,
                    channel_id=channel_id,
                )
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
        quota_limit: int = 0,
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
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "foundation_invest",
                    quota_limit,
                    channel_id=channel_id,
                    existing_key=fid,
                )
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
            self._record_seasonal_legit_delete_conn(conn, "foundation_invest_alerts", cur.rowcount)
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
            self._record_seasonal_legit_delete_conn(conn, "foundation_invest_alerts", cur.rowcount)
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
        *,
        quota_limit: int = 0,
    ) -> None:
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "trade",
                    quota_limit,
                    channel_id=channel_id,
                    existing_key=company_id,
                )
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
            self._record_seasonal_legit_delete_conn(conn, "trade_alerts", cur.rowcount)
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
        *,
        quota_limit: int = 0,
    ) -> None:
        lead = max(0, min(60, int(lead_minutes)))
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "market_event",
                    quota_limit,
                    channel_id=channel_id,
                    existing_key=event_type,
                )
            conn.execute(
                """
                INSERT INTO market_event_alerts (channel_id, user_id, event_type, notify_mode, lead_minutes)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel_id, user_id, event_type) DO UPDATE SET
                    notify_mode = excluded.notify_mode,
                    lead_minutes = excluded.lead_minutes
                """,
                (int(channel_id), int(user_id), event_type, notify_mode, lead),
            )

    def upsert_market_event_alerts_batch(
        self,
        channel_id: int,
        user_id: int,
        event_types: Iterable[str],
        notify_mode: str = "both",
        lead_minutes: int = 0,
        *,
        quota_limit: int = 0,
    ) -> None:
        """於單一交易內原子檢查配額並批次寫入多筆系統市場事件訂閱。"""
        ev_list = list(dict.fromkeys(str(e).strip() for e in event_types if str(e).strip()))
        if not ev_list:
            return
        lead = max(0, min(60, int(lead_minutes)))
        cid = int(channel_id)
        uid = int(user_id)
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                new_needed = sum(
                    1
                    for ev in ev_list
                    if not self._has_user_subscription_conn(conn, "market_event", cid, uid, ev)
                )
                if new_needed > 0:
                    self._enforce_quota_conn(
                        conn,
                        uid,
                        "market_event",
                        quota_limit,
                        new_count=new_needed,
                    )
            for ev in ev_list:
                conn.execute(
                    """
                    INSERT INTO market_event_alerts (channel_id, user_id, event_type, notify_mode, lead_minutes)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(channel_id, user_id, event_type) DO UPDATE SET
                        notify_mode = excluded.notify_mode,
                        lead_minutes = excluded.lead_minutes
                    """,
                    (cid, uid, ev, notify_mode, lead),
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
        *,
        quota_limit: int = 0,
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
        conn_ctx = self._connect_immediate() if int(quota_limit) > 0 else self._connect()
        with conn_ctx as conn:
            if int(quota_limit) > 0:
                self._enforce_quota_conn(
                    conn,
                    user_id,
                    "vip",
                    quota_limit,
                    channel_id=channel_id,
                    existing_key=sc,
                    existing_extra_key=cid,
                )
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
            self._record_seasonal_legit_delete_conn(conn, "vip_alerts", cur.rowcount)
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
            elif event_key.startswith("cancel:") and len(parts) >= 2:
                cid = parts[1]
                side = parts[2] if len(parts) >= 4 and parts[2] in ("buy", "sell", "unknown") else ""
                if side in ("buy", "sell"):
                    rows = conn.execute(
                        "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ? AND watch_cancel = 1 AND watch_type IN ('both', ?)",
                        (ch_id, cid, side),
                    ).fetchall()
                elif side == "unknown":
                    rows = conn.execute(
                        "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ? AND watch_cancel = 1 AND watch_type = 'both'",
                        (ch_id, cid),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ? AND watch_cancel = 1",
                        (ch_id, cid),
                    ).fetchall()
                active_set = {int(r["user_id"]) for r in rows}
            elif event_key.startswith("catchup_overflow:cancel:") and len(parts) >= 3:
                cid = parts[2]
                side = parts[3] if len(parts) >= 6 and parts[3] in ("buy", "sell", "unknown") else ""
                if side in ("buy", "sell"):
                    rows = conn.execute(
                        "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ? AND watch_cancel = 1 AND watch_type IN ('both', ?)",
                        (ch_id, cid, side),
                    ).fetchall()
                elif side == "unknown":
                    rows = conn.execute(
                        "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ? AND watch_cancel = 1 AND watch_type = 'both'",
                        (ch_id, cid),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT user_id FROM order_alerts WHERE channel_id = ? AND company_id = ? AND watch_cancel = 1",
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
            "CREATE INDEX IF NOT EXISTS idx_channel_guilds_guild_id ON channel_guilds(guild_id)",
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
                cur_t = conn.execute("DELETE FROM target_price_alerts WHERE one_shot = 1 AND triggered = 1")
                self._record_seasonal_legit_delete_conn(conn, "target_price_alerts", cur_t.rowcount)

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
                        cur_dead = conn.execute(
                            f"DELETE FROM {tbl} WHERE channel_id IN ({ch_qmarks})",
                            dead_chs,
                        )
                        self._record_seasonal_legit_delete_conn(conn, tbl, cur_dead.rowcount)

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
                self._record_seasonal_legit_delete_conn(conn, tbl, cur.rowcount)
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

    def remove_channels_subscriptions(self, channel_ids: list[int] | set[int] | tuple[int, ...]) -> dict[str, int]:
        """清除指定頻道集合在所有 9 張訂閱表中的訂閱與 pending 待補發紀錄，並清理未監控的 VIP 快照。"""
        cids = sorted({int(c) for c in channel_ids if int(c) > 0})
        if not cids:
            return {"total_subs": 0, "pruned_pending": 0}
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
        total_subs = 0
        pruned_pending = 0
        affected_acgn_ids: set[str] = set()
        chunk_size = 400
        with self._connect() as conn:
            for start in range(0, len(cids), chunk_size):
                chunk = cids[start : start + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                vip_rows = conn.execute(
                    f"""
                    SELECT DISTINCT b.acgn_user_id
                    FROM vip_alerts v
                    INNER JOIN user_bindings b ON b.discord_user_id = v.user_id
                    WHERE v.channel_id IN ({placeholders})
                    """,
                    chunk,
                ).fetchall()
                for row in vip_rows:
                    aid = str(row["acgn_user_id"] or "").strip()
                    if aid:
                        affected_acgn_ids.add(aid)
                for tbl in sub_tables:
                    cur = conn.execute(
                        f"DELETE FROM {tbl} WHERE channel_id IN ({placeholders})",
                        chunk,
                    )
                    self._record_seasonal_legit_delete_conn(conn, tbl, cur.rowcount)
                    total_subs += int(cur.rowcount or 0)
                cur_pending = conn.execute(
                    f"DELETE FROM notification_deliveries WHERE status = 'pending' AND channel_id IN ({placeholders})",
                    chunk,
                )
                pruned_pending += int(cur_pending.rowcount or 0)
                conn.execute(
                    f"DELETE FROM channel_guilds WHERE channel_id IN ({placeholders})",
                    chunk,
                )
            for aid in sorted(affected_acgn_ids):
                self._cleanup_vip_user_snapshot_if_unmonitored_conn(conn, aid)
        return {"total_subs": total_subs, "pruned_pending": pruned_pending}

    def remove_channel_subscriptions(self, channel_id: int) -> dict[str, int]:
        """清除單一頻道在所有訂閱表中的訂閱與 pending 待補發紀錄。"""
        return self.remove_channels_subscriptions([int(channel_id)])

    def upsert_channel_guild(self, channel_id: int, guild_id: int) -> None:
        """持久化頻道／討論串與所屬伺服器的對應關係，避免封存討論串離開快取後無法於退群時清理。"""
        cid = int(channel_id)
        gid = int(guild_id)
        if cid <= 0 or gid <= 0:
            return
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO channel_guilds (channel_id, guild_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    guild_id = excluded.guild_id,
                    updated_at = excluded.updated_at
                """,
                (cid, gid, now),
            )

    def upsert_channel_guilds_batch(self, pairs: list[tuple[int, int]]) -> int:
        """批次持久化 (channel_id, guild_id) 對應關係，回傳寫入筆數。"""
        now = time.time()
        cleaned = [
            (int(cid), int(gid), now)
            for cid, gid in pairs
            if int(cid) > 0 and int(gid) > 0
        ]
        if not cleaned:
            return 0
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT INTO channel_guilds (channel_id, guild_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(channel_id) DO UPDATE SET
                    guild_id = excluded.guild_id,
                    updated_at = excluded.updated_at
                """,
                cleaned,
            )
        return len(cleaned)

    def get_channel_ids_by_guild(self, guild_id: int) -> list[int]:
        """取得指定伺服器所有曾持久化紀錄的頻道與討論串 ID（含已封存討論串）。"""
        gid = int(guild_id)
        if gid <= 0:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT channel_id FROM channel_guilds WHERE guild_id = ?",
                (gid,),
            ).fetchall()
        return [int(r["channel_id"]) for r in rows if int(r["channel_id"]) > 0]

    def list_mapped_channel_ids(self) -> set[int]:
        """取得目前已在 channel_guilds 建立伺服器對應的所有頻道／討論串 ID。"""
        with self._connect() as conn:
            rows = conn.execute("SELECT channel_id FROM channel_guilds").fetchall()
        return {int(r["channel_id"]) for r in rows if int(r["channel_id"]) > 0}

    @staticmethod
    def _parse_seen_ids(raw: Any) -> list[str]:
        if not raw:
            return []
        try:
            data = json.loads(str(raw))
            if isinstance(data, list):
                return [str(x) for x in data]
        except Exception:
            pass
        return []

    def get_user_all_subscriptions(self, user_id: int) -> dict[str, list[Any]]:
        """跨所有伺服器與頻道查詢指定使用者的全部 9 類有效訂閱。"""
        uid = int(user_id)
        with self._connect() as conn:
            sched_rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, interval_minutes, last_sent_ts
                FROM scheduled_subs
                WHERE user_id = ?
                ORDER BY channel_id ASC, company_name ASC
                """,
                (uid,),
            ).fetchall()
            price_rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, last_price, list_price
                FROM price_alerts
                WHERE user_id = ?
                ORDER BY channel_id ASC, company_name ASC
                """,
                (uid,),
            ).fetchall()
            target_rows = conn.execute(
                """
                SELECT id, channel_id, user_id, company_id, company_name, price_field, direction, target_price, one_shot, triggered
                FROM target_price_alerts
                WHERE user_id = ? AND (one_shot = 0 OR triggered = 0)
                ORDER BY channel_id ASC, company_name ASC, id ASC
                """,
                (uid,),
            ).fetchall()
            order_rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, watch_type, seen_order_ids, watch_cancel
                FROM order_alerts
                WHERE user_id = ?
                ORDER BY channel_id ASC, company_name ASC
                """,
                (uid,),
            ).fetchall()
            trade_rows = conn.execute(
                """
                SELECT channel_id, user_id, company_id, company_name, min_total
                FROM trade_alerts
                WHERE user_id = ?
                ORDER BY channel_id ASC, company_name ASC
                """,
                (uid,),
            ).fetchall()
            found_rows = conn.execute(
                """
                SELECT channel_id, user_id, seen_foundation_ids
                FROM foundation_alerts
                WHERE user_id = ?
                ORDER BY channel_id ASC
                """,
                (uid,),
            ).fetchall()
            finv_rows = conn.execute(
                """
                SELECT channel_id, user_id, foundation_id, company_name, auto_follow_types, created_at
                FROM foundation_invest_alerts
                WHERE user_id = ?
                ORDER BY channel_id ASC, created_at ASC
                """,
                (uid,),
            ).fetchall()
            mkt_rows = conn.execute(
                """
                SELECT channel_id, user_id, event_type, notify_mode, lead_minutes
                FROM market_event_alerts
                WHERE user_id = ?
                ORDER BY channel_id ASC, event_type ASC
                """,
                (uid,),
            ).fetchall()
            vip_rows = conn.execute(
                """
                SELECT channel_id, user_id, scope, company_id, company_name, created_at
                FROM vip_alerts
                WHERE user_id = ?
                ORDER BY channel_id ASC, scope ASC, company_name ASC
                """,
                (uid,),
            ).fetchall()

        return {
            "scheduled": [
                ScheduledSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    company_id=str(r["company_id"]),
                    company_name=str(r["company_name"]),
                    interval_minutes=int(r["interval_minutes"]),
                    last_sent_ts=float(r["last_sent_ts"]),
                )
                for r in sched_rows
            ],
            "price": [
                PriceAlertSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    company_id=str(r["company_id"]),
                    company_name=str(r["company_name"]),
                    last_price=r["last_price"],
                    list_price=r["list_price"],
                )
                for r in price_rows
            ],
            "target": [
                TargetPriceAlert(
                    id=int(r["id"]),
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    company_id=str(r["company_id"]),
                    company_name=str(r["company_name"]),
                    price_field=str(r["price_field"]),
                    direction=str(r["direction"]),
                    target_price=int(r["target_price"]),
                    one_shot=bool(r["one_shot"]),
                    triggered=bool(r["triggered"]),
                )
                for r in target_rows
            ],
            "order": [
                OrderAlertSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    company_id=str(r["company_id"]),
                    company_name=str(r["company_name"]),
                    watch_type=str(r["watch_type"]),
                    seen_order_ids=self._parse_seen_ids(r["seen_order_ids"]),
                    watch_cancel=bool(r["watch_cancel"]),
                )
                for r in order_rows
            ],
            "trade": [
                TradeAlertSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    company_id=str(r["company_id"]),
                    company_name=str(r["company_name"]),
                    min_total=int(r["min_total"]),
                )
                for r in trade_rows
            ],
            "foundation": [
                FoundationAlertSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    seen_foundation_ids=self._parse_seen_ids(r["seen_foundation_ids"]),
                )
                for r in found_rows
            ],
            "foundation_invest": [
                FoundationInvestAlertSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    foundation_id=str(r["foundation_id"]),
                    company_name=str(r["company_name"]),
                    auto_follow_types=normalize_foundation_auto_follow_types(
                        self._parse_seen_ids(r["auto_follow_types"])
                    ),
                    created_at=float(r["created_at"]),
                )
                for r in finv_rows
            ],
            "market_event": [
                MarketEventAlertSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    event_type=str(r["event_type"]),
                    notify_mode=str(r["notify_mode"]),
                    lead_minutes=int(r["lead_minutes"]),
                )
                for r in mkt_rows
            ],
            "vip": [
                VipAlertSub(
                    channel_id=int(r["channel_id"]),
                    user_id=int(r["user_id"]),
                    scope=str(r["scope"]),
                    company_id=str(r["company_id"]),
                    company_name=str(r["company_name"]),
                    created_at=float(r["created_at"]),
                )
                for r in vip_rows
            ],
        }

    SUB_TYPE_TABLE_MAP: dict[str, str] = {
        "scheduled": "scheduled_subs",
        "price": "price_alerts",
        "target": "target_price_alerts",
        "order": "order_alerts",
        "trade": "trade_alerts",
        "foundation": "foundation_alerts",
        "foundation_invest": "foundation_invest_alerts",
        "market_event": "market_event_alerts",
        "vip": "vip_alerts",
    }

    def count_user_subscriptions_by_type(self, user_id: int) -> dict[str, int]:
        """統計指定使用者跨所有頻道的各類有效訂閱筆數。"""
        uid = int(user_id)
        counts: dict[str, int] = {}
        with self._connect() as conn:
            for stype, tbl in self.SUB_TYPE_TABLE_MAP.items():
                if stype == "target":
                    row = conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM {tbl} WHERE user_id = ? AND (one_shot = 0 OR triggered = 0)",
                        (uid,),
                    ).fetchone()
                else:
                    row = conn.execute(
                        f"SELECT COUNT(*) AS cnt FROM {tbl} WHERE user_id = ?",
                        (uid,),
                    ).fetchone()
                counts[stype] = int(row["cnt"] or 0) if row is not None else 0
        return counts

    def _count_user_subscriptions_for_type_conn(
        self,
        conn: sqlite3.Connection,
        user_id: int,
        sub_type: str,
    ) -> int:
        if sub_type not in self.SUB_TYPE_TABLE_MAP:
            raise ValueError(f"Unknown sub_type: {sub_type!r}")
        tbl = self.SUB_TYPE_TABLE_MAP[sub_type]
        uid = int(user_id)
        if sub_type == "target":
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM {tbl} WHERE user_id = ? AND (one_shot = 0 OR triggered = 0)",
                (uid,),
            ).fetchone()
        else:
            row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM {tbl} WHERE user_id = ?",
                (uid,),
            ).fetchone()
        return int(row["cnt"] or 0) if row is not None else 0

    def _has_user_subscription_conn(
        self,
        conn: sqlite3.Connection,
        sub_type: str,
        channel_id: int,
        user_id: int,
        key: str = "",
        extra_key: str = "",
    ) -> bool:
        cid = int(channel_id)
        uid = int(user_id)
        if sub_type == "target":
            return False
        if sub_type in ("scheduled", "price", "order", "trade"):
            tbl = self.SUB_TYPE_TABLE_MAP[sub_type]
            row = conn.execute(
                f"SELECT 1 FROM {tbl} WHERE channel_id = ? AND user_id = ? AND company_id = ? LIMIT 1",
                (cid, uid, str(key)),
            ).fetchone()
        elif sub_type == "foundation":
            row = conn.execute(
                "SELECT 1 FROM foundation_alerts WHERE channel_id = ? AND user_id = ? LIMIT 1",
                (cid, uid),
            ).fetchone()
        elif sub_type == "foundation_invest":
            row = conn.execute(
                "SELECT 1 FROM foundation_invest_alerts WHERE channel_id = ? AND user_id = ? AND foundation_id = ? LIMIT 1",
                (cid, uid, str(key)),
            ).fetchone()
        elif sub_type == "market_event":
            row = conn.execute(
                "SELECT 1 FROM market_event_alerts WHERE channel_id = ? AND user_id = ? AND event_type = ? LIMIT 1",
                (cid, uid, str(key)),
            ).fetchone()
        elif sub_type == "vip":
            row = conn.execute(
                "SELECT 1 FROM vip_alerts WHERE channel_id = ? AND user_id = ? AND scope = ? AND company_id = ? LIMIT 1",
                (cid, uid, str(key), str(extra_key)),
            ).fetchone()
        else:
            return False
        return row is not None

    def _enforce_quota_conn(
        self,
        conn: sqlite3.Connection,
        user_id: int,
        sub_type: str,
        quota_limit: int,
        *,
        channel_id: int = 0,
        existing_key: str = "",
        existing_extra_key: str = "",
        new_count: int = 1,
    ) -> None:
        limit = max(0, int(quota_limit))
        if limit == 0:
            return
        if channel_id > 0 and int(new_count) == 1 and self._has_user_subscription_conn(
            conn, sub_type, channel_id, user_id, existing_key, existing_extra_key
        ):
            return
        current = self._count_user_subscriptions_for_type_conn(conn, user_id, sub_type)
        if current + max(0, int(new_count)) > limit:
            raise SubQuotaExceededError(sub_type, current, limit)

    def has_user_subscription(
        self,
        sub_type: str,
        channel_id: int,
        user_id: int,
        key: str = "",
        extra_key: str = "",
    ) -> bool:
        """檢查指定使用者於該頻道是否已存在相同鍵值之訂閱（用於更新既存訂閱時豁免配額檢查）。"""
        if sub_type == "target":
            return False
        with self._connect() as conn:
            return self._has_user_subscription_conn(conn, sub_type, channel_id, user_id, key, extra_key)

    def check_user_sub_quota(
        self,
        user_id: int,
        sub_type: str,
        quota_limit: int,
        *,
        channel_id: int = 0,
        existing_key: str = "",
        existing_extra_key: str = "",
        new_count: int = 1,
    ) -> tuple[bool, int, int]:
        """檢查使用者單類訂閱是否仍在配額內，回傳 (allowed, current_count, quota_limit)。"""
        if sub_type not in self.SUB_TYPE_TABLE_MAP:
            raise ValueError(f"Unknown sub_type: {sub_type!r}")
        limit = max(0, int(quota_limit))
        counts = self.count_user_subscriptions_by_type(user_id)
        current = int(counts.get(sub_type, 0))
        if limit == 0:
            return (True, current, 0)
        if channel_id > 0 and new_count == 1 and self.has_user_subscription(
            sub_type, channel_id, user_id, existing_key, existing_extra_key
        ):
            return (True, current, limit)
        return ((current + max(0, int(new_count))) <= limit, current, limit)
