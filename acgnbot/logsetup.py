from __future__ import annotations

import logging
from collections import deque
from datetime import datetime, timedelta, timezone

_LOG_TZ_UTC8 = timezone(timedelta(hours=8))


class _UTC8LogFormatter(logging.Formatter):
    """將日誌時間統一格式化為 UTC+8，避免雲端主機 UTC 與狀態面板時區不一致。"""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=_LOG_TZ_UTC8)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.strftime("%Y-%m-%d %H:%M:%S")


logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
for _root_handler in logging.getLogger().handlers:
    _root_handler.setFormatter(_UTC8LogFormatter("%(asctime)s [%(levelname)s] %(message)s"))


class _MemoryLogHandler(logging.Handler):
    """常駐於記憶體的環形日誌緩衝區，供 /status 面板即時檢視與下載（不寫磁碟）。"""

    def __init__(self, maxlen: int = 500) -> None:
        super().__init__()
        self.records: deque[tuple[int, str]] = deque(maxlen=maxlen)
        self.setFormatter(_UTC8LogFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%m/%d %H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.records.append((record.levelno, msg))
        except Exception:
            pass

    def get_lines(self, *, warnings_only: bool = False) -> list[str]:
        min_lvl = logging.WARNING if warnings_only else logging.NOTSET
        return [line for lvl, line in list(self.records) if lvl >= min_lvl]


MEMORY_LOG_HANDLER = _MemoryLogHandler(maxlen=500)
logging.getLogger().addHandler(MEMORY_LOG_HANDLER)
log = logging.getLogger("acgn-stock-bot")
