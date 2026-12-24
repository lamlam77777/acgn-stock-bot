from __future__ import annotations

import asyncio
import io
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import discord
import matplotlib

matplotlib.use("Agg")

from matplotlib import dates as mdates
from matplotlib import font_manager
from matplotlib import pyplot as plt
from matplotlib.patches import Rectangle

from acgnbot.logsetup import log
from ddp_client import get_vip_thresholds

try:
    from zoneinfo import ZoneInfo

    _TW_TZ = ZoneInfo("Asia/Taipei")
except Exception:
    _TW_TZ = timezone(timedelta(hours=8))

# Discord 深色主題配色
_BG_OUTER = "#2B2D31"
_BG_PLOT = "#232428"
_GRID_COLOR = "#383A40"
_TEXT_PRIMARY = "#F2F3F5"
_TEXT_MUTED = "#B5BAC1"
_UP_COLOR = "#F23F43"      # 台股紅漲
_DOWN_COLOR = "#23A55A"    # 台股綠跌
_LINE_COLOR = "#5865F2"    # Discord Blurple
_MA5_COLOR = "#FEE75C"
_MA10_COLOR = "#00A8FC"
_REF_LINE_COLOR = "#949BA4"

CHART_TIMEFRAME_PRESETS: dict[str, dict[str, Any]] = {
    "1h": {"label": "1 小時", "hours": 1, "unit_time_sec": 60, "count": 60, "candle_label": "1分K"},
    "6h": {"label": "6 小時", "hours": 6, "unit_time_sec": 300, "count": 72, "candle_label": "5分K"},
    "24h": {"label": "24 小時", "hours": 24, "unit_time_sec": 3600, "count": 24, "candle_label": "1小時K"},
    "7d": {"label": "7 天", "hours": 168, "unit_time_sec": 14400, "count": 42, "candle_label": "4小時K"},
    "30d": {"label": "30 天", "hours": 720, "unit_time_sec": 86400, "count": 30, "candle_label": "日K"},
    "season": {"label": "全賽季", "hours": 24 * 120, "unit_time_sec": 86400, "count": 120, "candle_label": "全賽季日K"},
}

# Matplotlib 非執行緒安全，所有 rcParams／字型設定與繪圖操作一律經由此可重入鎖序列執行
_MPL_LOCK = threading.RLock()
_FONT_CONFIGURED = False
_HAS_CJK_FONT = False

_CJK_FONT_CANDIDATES = (
    "Noto Sans CJK TC",
    "Noto Serif CJK TC",
    "Noto Sans CJK JP",
    "Noto Serif CJK JP",
    "Noto Sans CJK",
    "Noto Serif CJK",
    "Microsoft JhengHei",
    "PingFang TC",
    "WenQuanYi Zen Hei",
    "SimHei",
)


def has_cjk_font() -> bool:
    """回傳目前環境是否已成功載入 CJK 中文字型（確保初始化後檢查）。"""
    _configure_cjk_font()
    return _HAS_CJK_FONT


def _configure_cjk_font() -> None:
    """自動偵測系統 CJK 字型或讀取 CHART_FONT_PATH，確保中文名稱正常顯示。"""
    global _FONT_CONFIGURED, _HAS_CJK_FONT
    with _MPL_LOCK:
        if _FONT_CONFIGURED:
            return
        # 收斂 Matplotlib findfont 字重回退（如僅裝 Noto Serif CJK TC Bold）之重複 WARNING
        logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
        chosen: list[str] = []
        custom_path = os.getenv("CHART_FONT_PATH", "").strip()
        if custom_path:
            p = Path(custom_path)
            if p.is_file():
                try:
                    font_manager.fontManager.addfont(str(p))
                    prop = font_manager.FontProperties(fname=str(p))
                    cname = prop.get_name()
                    if cname:
                        chosen.append(cname)
                except Exception as exc:
                    log.warning("載入 CHART_FONT_PATH (%s) 失敗: %s", custom_path, exc)
            else:
                log.warning("CHART_FONT_PATH 指定的字型檔不存在: %s", custom_path)

        available = {f.name for f in font_manager.fontManager.ttflist}
        for name in _CJK_FONT_CANDIDATES:
            if name in available and name not in chosen:
                chosen.append(name)

        _HAS_CJK_FONT = bool(chosen)
        if not _HAS_CJK_FONT:
            log.warning(
                "未偵測到 CJK 中文字型，圖表中文可能顯示為方框；建議安裝 fonts-noto-cjk 或設定 CHART_FONT_PATH。"
            )
            if "DejaVu Sans" in available:
                chosen.append("DejaVu Sans")

        if chosen:
            existing = list(plt.rcParams.get("font.sans-serif") or [])
            plt.rcParams["font.sans-serif"] = chosen + [f for f in existing if f not in chosen]
        plt.rcParams["axes.unicode_minus"] = False
        plt.rcParams["text.parse_math"] = False
        _FONT_CONFIGURED = True


def _fmt_price(val: float | int) -> str:
    v = float(val)
    if abs(v - round(v)) < 1e-6:
        return f"${int(round(v)):,}"
    return f"${v:,.2f}"


def _fmt_dt(ms: int, *, multi_day: bool) -> str:
    dt = datetime.fromtimestamp(ms / 1000.0, tz=_TW_TZ)
    return dt.strftime("%m/%d %H:%M" if multi_day else "%H:%M")


def _apply_dark_style(ax: Any) -> None:
    ax.set_facecolor(_BG_PLOT)
    ax.grid(True, color=_GRID_COLOR, linestyle="--", linewidth=0.7, alpha=0.8)
    ax.tick_params(colors=_TEXT_MUTED, labelsize=9)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("bottom", "left"):
        ax.spines[spine].set_color(_GRID_COLOR)


def render_price_line_chart(
    company_name: str,
    points: list[dict[str, Any]],
    *,
    last_price: int | float | None = None,
    list_price: int | float | None = None,
    timeframe_label: str = "24 小時",
    hours: int = 24,
) -> bytes:
    """將股價時間序列依真實時間軸渲染為 Discord 深色主題 PNG 走勢圖。"""
    valid = [
        (int(p["time_ms"]), float(p["price"]))
        for p in (points or [])
        if isinstance(p, dict) and p.get("time_ms") is not None and p.get("price") is not None
    ]
    if not valid:
        raise ValueError("查無區間股價資料")
    valid.sort(key=lambda x: x[0])

    times = [p[0] for p in valid]
    prices = [p[1] for p in valid]
    dts = [datetime.fromtimestamp(t / 1000.0, tz=_TW_TZ) for t in times]
    x_nums = [float(mdates.date2num(dt)) for dt in dts]

    first_p = prices[0]
    cur_p = float(last_price) if last_price is not None else prices[-1]
    hi_p = max(prices)
    lo_p = min(prices)
    pct = ((cur_p - first_p) / first_p * 100.0) if first_p > 0 else 0.0
    delta_sign = "+" if pct >= 0 else ""
    line_col = _UP_COLOR if cur_p > first_p else (_DOWN_COLOR if cur_p < first_p else _LINE_COLOR)
    multi_day = hours >= 48 or (times[-1] - times[0]) >= 36 * 3600_000

    with _MPL_LOCK:
        _configure_cjk_font()
        fig, ax = plt.subplots(figsize=(9.2, 4.8), dpi=140)
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax)

            if len(x_nums) == 1 or x_nums[-1] <= x_nums[0]:
                ax.plot(x_nums, prices, marker="o", color=line_col, linewidth=2.2, markersize=6, zorder=3)
                half_pad = 0.5 / 24.0
                ax.set_xlim(x_nums[0] - half_pad, x_nums[-1] + half_pad)
                ax.set_xticks([x_nums[0]])
                ax.set_xticklabels([_fmt_dt(times[0], multi_day=multi_day)])
            else:
                ax.plot(
                    x_nums,
                    prices,
                    color=line_col,
                    linewidth=2.2,
                    drawstyle="steps-post",
                    zorder=3,
                )
                y_floor = min(prices) - max(1.0, (hi_p - lo_p) * 0.08)
                ax.fill_between(
                    x_nums,
                    prices,
                    y_floor,
                    step="post",
                    color=line_col,
                    alpha=0.14,
                    zorder=2,
                )
                if len(x_nums) <= 25:
                    ax.scatter(
                        x_nums[:-1],
                        prices[:-1],
                        color=line_col,
                        s=16,
                        alpha=0.85,
                        zorder=4,
                    )
                ax.scatter([x_nums[-1]], [prices[-1]], color=line_col, s=36, zorder=5)
                x_pad = max((x_nums[-1] - x_nums[0]) * 0.03, 1.0 / 1440.0)
                ax.set_xlim(x_nums[0] - x_pad, x_nums[-1] + x_pad)
                ax.xaxis.set_major_locator(mdates.AutoDateLocator(tz=_TW_TZ, minticks=3, maxticks=8))
                ax.xaxis.set_major_formatter(
                    mdates.DateFormatter("%m/%d %H:%M" if multi_day else "%H:%M", tz=_TW_TZ)
                )

            if list_price is not None and float(list_price) > 0:
                lp = float(list_price)
                ax.axhline(lp, color=_REF_LINE_COLOR, linestyle=":", linewidth=1.2, alpha=0.85, label=f"掛牌價 {_fmt_price(lp)}")
                ax.legend(loc="upper left", frameon=False, labelcolor=_TEXT_MUTED, fontsize=8.5)

            pad = max(1.0, (hi_p - lo_p) * 0.12)
            ax.set_ylim(max(0.0, lo_p - pad), hi_p + pad)
            ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"${v:,.0f}"))

            ax.set_title(
                f"{company_name}｜股價走勢（{timeframe_label}）",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
                loc="left",
                pad=26,
            )
            ax.text(
                0.0,
                1.02,
                f"最新 {_fmt_price(cur_p)}（{delta_sign}{pct:.2f}%）  |  高 {_fmt_price(hi_p)}  |  低 {_fmt_price(lo_p)}  |  筆數 {len(valid)}",
                transform=ax.transAxes,
                color=_TEXT_MUTED,
                fontsize=9.2,
                va="bottom",
                ha="left",
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)


def render_candlestick_chart(
    company_name: str,
    bars: list[dict[str, Any]],
    *,
    candle_label: str = "1小時K",
    list_price: int | float | None = None,
    unit_time_sec: int | None = None,
) -> bytes:
    """將 OHLC K 線資料依等距交易區間渲染為 Discord 深色主題 PNG K 線圖（含 MA5 / MA10）。"""
    valid = [
        {
            "time_ms": int(b["time_ms"]),
            "open": float(b["open"]),
            "high": float(b["high"]),
            "low": float(b["low"]),
            "close": float(b["close"]),
            "is_estimated": bool(b.get("is_estimated")),
        }
        for b in (bars or [])
        if isinstance(b, dict)
        and b.get("time_ms") is not None
        and b.get("open") is not None
        and b.get("high") is not None
        and b.get("low") is not None
        and b.get("close") is not None
    ]
    if not valid:
        raise ValueError("查無區間 K 線資料")
    valid.sort(key=lambda x: x["time_ms"])

    times = [b["time_ms"] for b in valid]
    x_nums = list(range(len(valid)))
    opens = [b["open"] for b in valid]
    highs = [b["high"] for b in valid]
    lows = [b["low"] for b in valid]
    closes = [b["close"] for b in valid]

    width = 0.62 if len(x_nums) >= 6 else 0.45

    hi_p = max(highs)
    lo_p = min(lows)
    last_bar = valid[-1]
    pct = ((last_bar["close"] - opens[0]) / opens[0] * 100.0) if opens[0] > 0 else 0.0
    delta_sign = "+" if pct >= 0 else ""
    is_daily = unit_time_sec is not None and int(unit_time_sec) >= 86400
    multi_day = (times[-1] - times[0]) >= 36 * 3600_000 or (unit_time_sec is not None and int(unit_time_sec) >= 14400)

    def _fmt_bar_tick(ms: int) -> str:
        dt = datetime.fromtimestamp(ms / 1000.0, tz=_TW_TZ)
        if is_daily:
            return dt.strftime("%m/%d")
        return dt.strftime("%m/%d %H:%M" if multi_day else "%H:%M")

    with _MPL_LOCK:
        _configure_cjk_font()
        fig, ax = plt.subplots(figsize=(9.4, 5.0), dpi=140)
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax)

            min_body = max(0.25, (hi_p - lo_p) * 0.008)
            has_estimated = any(bool(b.get("is_estimated")) for b in valid)
            for x, b in zip(x_nums, valid):
                is_up = b["close"] >= b["open"]
                is_est = bool(b.get("is_estimated"))
                col = _UP_COLOR if is_up else _DOWN_COLOR
                ax.vlines(
                    x,
                    b["low"],
                    b["high"],
                    color=col,
                    linewidth=1.1 if is_est else 1.2,
                    linestyle="--" if is_est else "-",
                    alpha=0.72 if is_est else 1.0,
                    zorder=2,
                )
                body_lo = min(b["open"], b["close"])
                body_h = abs(b["close"] - b["open"])
                if body_h < min_body:
                    body_h = min_body
                rect = Rectangle(
                    (x - width / 2.0, body_lo),
                    width,
                    body_h,
                    facecolor=col,
                    edgecolor=col,
                    alpha=0.38 if is_est else 1.0,
                    linestyle="--" if is_est else "-",
                    linewidth=0.9 if is_est else 0.8,
                    zorder=3,
                )
                ax.add_patch(rect)

            has_legend = False
            if len(closes) >= 5:
                ma5 = [sum(closes[i - 4 : i + 1]) / 5.0 for i in range(4, len(closes))]
                ax.plot(x_nums[4:], ma5, color=_MA5_COLOR, linewidth=1.3, label="MA5", zorder=4)
                has_legend = True
            if len(closes) >= 10:
                ma10 = [sum(closes[i - 9 : i + 1]) / 10.0 for i in range(9, len(closes))]
                ax.plot(x_nums[9:], ma10, color=_MA10_COLOR, linewidth=1.3, label="MA10", zorder=4)
                has_legend = True
            if list_price is not None and float(list_price) > 0:
                lp = float(list_price)
                ax.axhline(lp, color=_REF_LINE_COLOR, linestyle=":", linewidth=1.1, alpha=0.8, label=f"掛牌價 {_fmt_price(lp)}")
                has_legend = True
            if has_legend:
                ax.legend(loc="upper left", ncol=3, frameon=False, labelcolor=_TEXT_MUTED, fontsize=8.5)

            x_margin = max(0.75, (len(x_nums) - 1) * 0.03)
            ax.set_xlim(-x_margin, (len(x_nums) - 1) + x_margin)
            pad = max(1.0, (hi_p - lo_p) * 0.12)
            ax.set_ylim(max(0.0, lo_p - pad), hi_p + pad)

            if len(x_nums) <= 7:
                tick_idx = x_nums
            else:
                tick_idx = sorted({round(i * (len(x_nums) - 1) / 6.0) for i in range(7)})
            ax.set_xticks(tick_idx)
            ax.set_xticklabels([_fmt_bar_tick(times[i]) for i in tick_idx])
            ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"${v:,.0f}"))

            ax.set_title(
                f"{company_name}｜K 線圖（{candle_label}）",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
                loc="left",
                pad=26,
            )
            ax.text(
                0.0,
                1.02,
                (
                    f"開 {_fmt_price(last_bar['open'])}  高 {_fmt_price(last_bar['high'])}  "
                    f"低 {_fmt_price(last_bar['low'])}  收 {_fmt_price(last_bar['close'])}（{delta_sign}{pct:.2f}%）"
                ),
                transform=ax.transAxes,
                color=_TEXT_MUTED,
                fontsize=9.2,
                va="bottom",
                ha="left",
            )
            right_note = (
                "虛線半透明=本機採樣估算（未驗證當日成交） ｜ 等距排列"
                if has_estimated
                else "僅顯示有成交區間（等距排列）"
            )
            ax.text(
                1.0,
                1.02,
                right_note,
                transform=ax.transAxes,
                color=_TEXT_MUTED,
                fontsize=8.0 if has_estimated else 8.2,
                va="bottom",
                ha="right",
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)


async def _resolve_current_round_begin_ms(api: Any) -> int | None:
    """嘗試取得當前賽季起始毫秒時間戳，失敗時回傳 None。"""
    if not hasattr(api, "get_current_round"):
        return None
    try:
        cur_round = await api.get_current_round(use_cache=True)
        b_raw = (cur_round or {}).get("beginDate")
        if isinstance(b_raw, dict) and "$date" in b_raw:
            return int(b_raw["$date"])
        if isinstance(b_raw, (int, float)) and b_raw > 0:
            return int(b_raw * 1000) if b_raw < 10_000_000_000 else int(b_raw)
    except Exception:
        return None
    return None


def _tw_day_start_ms(ts_ms: int) -> int:
    """將 epoch 毫秒對齊至台北時間（UTC+8）當日 00:00:00。"""
    offset_ms = 8 * 3600 * 1000
    day_ms = 86_400_000
    return ((int(ts_ms) + offset_ms) // day_ms) * day_ms - offset_ms


def _extract_last_trade_ms(company: dict[str, Any]) -> int | None:
    """嘗試自公司資料擷取最後成交時間（毫秒）；若 API 未提供則回傳 None。"""
    for key in ("lastTradeTime", "lastDealTime", "lastPriceUpdatedAt", "lastDealAt", "tradedAt"):
        raw = company.get(key)
        if raw is None:
            continue
        if isinstance(raw, dict) and "$date" in raw:
            raw = raw["$date"]
        try:
            val = int(float(raw))
        except (TypeError, ValueError):
            continue
        if 0 < val < 10_000_000_000:
            val *= 1000
        if val > 0:
            return val
    return None


def should_record_company_price_snapshot(
    company: dict[str, Any],
    *,
    prev_last_price: float | None = None,
    now_ms: int | None = None,
) -> bool:
    """採 fail-closed 判斷是否應將公司 lastPrice 寫入今日（UTC+8）本機快照。

    1. 無有效正數 lastPrice 一律不寫入。
    2. 若公司資料附帶最後成交時間欄位，僅在該成交時間屬於今日（UTC+8）時寫入；早於今日則略過。
    3. 若 API 未提供成交時間欄位，必須相較前次已知 lastPrice 有實質價格變動才寫入，
       避免無成交日或冷啟動將未知時間的沿用 lastPrice 誤記為當日採樣 K 線。
    """
    raw_price = company.get("lastPrice")
    if raw_price is None:
        return False
    try:
        price = float(raw_price)
    except (TypeError, ValueError):
        return False
    if price <= 0:
        return False

    trade_ms = _extract_last_trade_ms(company)
    if trade_ms is not None:
        ref_ms = int(now_ms) if now_ms is not None else int(datetime.now(timezone.utc).timestamp() * 1000)
        return _tw_day_start_ms(trade_ms) == _tw_day_start_ms(ref_ms)

    if prev_last_price is not None and prev_last_price > 0 and price != prev_last_price:
        return True
    return False


async def build_company_chart_message(
    api: Any,
    company: dict[str, Any],
    *,
    chart_type: str = "line",
    timeframe: str = "24h",
    use_cache: bool = True,
    store: Any | None = None,
) -> tuple[discord.Embed, discord.File]:
    """抓取指定公司的走勢／K 線資料並於背景執行緒渲染 PNG，回傳 (Embed, File)。"""
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    preset = CHART_TIMEFRAME_PRESETS.get(timeframe, CHART_TIMEFRAME_PRESETS["24h"])
    last_price = company.get("lastPrice")
    list_price = company.get("listPrice")

    begin_ms: int | None = None
    effective_label = str(preset["label"])
    effective_candle_label = str(preset["candle_label"])
    if timeframe == "season":
        begin_ms = await _resolve_current_round_begin_ms(api)
        if begin_ms is None:
            fallback_days = max(1, int(preset["hours"]) // 24)
            effective_label = f"最近 {fallback_days} 天"
            effective_candle_label = f"最近 {fallback_days} 天日K"

    use_local_history = timeframe in ("30d", "season")
    effective_begin_ms = (
        begin_ms
        if begin_ms is not None
        else int((datetime.now(timezone.utc) - timedelta(hours=int(preset["hours"]))).timestamp() * 1000)
    )
    merged_local_count = 0
    merged_estimated_count = 0
    local_only = False

    if (
        use_local_history
        and cid
        and last_price is not None
        and store is not None
        and hasattr(store, "record_company_prices_batch")
        and should_record_company_price_snapshot(company)
    ):
        try:
            lp_val = float(last_price)
            if lp_val > 0:
                await asyncio.to_thread(store.record_company_prices_batch, [(cid, lp_val)])
        except Exception:
            pass

    if chart_type == "candlestick":
        if begin_ms is not None:
            bars = await api.get_company_candlesticks(
                cid,
                unit_time_sec=int(preset["unit_time_sec"]),
                begin_ms=begin_ms,
                count=int(preset["count"]),
                use_cache=use_cache,
            )
            bars = [b for b in (bars or []) if int(b.get("time_ms") or 0) >= begin_ms]
        else:
            bars = await api.get_company_candlesticks(
                cid,
                unit_time_sec=int(preset["unit_time_sec"]),
                count=int(preset["count"]),
                use_cache=use_cache,
            )
            bars = list(bars or [])

        if use_local_history and store is not None:
            if bars and int(preset["unit_time_sec"]) == 86400 and hasattr(store, "record_company_daily_bars"):
                try:
                    await asyncio.to_thread(store.record_company_daily_bars, cid, bars)
                except Exception as exc:
                    log.debug("回填本機日 K 紀錄失敗 (%s): %s", cid, exc)
            if hasattr(store, "get_company_daily_prices"):
                try:
                    local_rows = await asyncio.to_thread(
                        store.get_company_daily_prices,
                        cid,
                        begin_ms=effective_begin_ms,
                    )
                except Exception as exc:
                    log.debug("讀取本機每日股價失敗 (%s): %s", cid, exc)
                    local_rows = []
                if local_rows:
                    if bars:
                        earliest_ms = min(int(b["time_ms"]) for b in bars if b.get("time_ms") is not None)
                        earliest_day_ms = _tw_day_start_ms(earliest_ms)
                        older_bars = [
                            {
                                "time_ms": int(r["day_ms"]),
                                "open": float(r["open"]),
                                "high": float(r["high"]),
                                "low": float(r["low"]),
                                "close": float(r["close"]),
                                "is_estimated": str(r.get("source") or "snapshot") != "official",
                            }
                            for r in local_rows
                            if int(r["day_ms"]) < earliest_day_ms
                        ]
                        if older_bars:
                            bars = older_bars + bars
                            merged_local_count = len(older_bars)
                            merged_estimated_count = sum(1 for b in older_bars if b["is_estimated"])
                    else:
                        bars = [
                            {
                                "time_ms": int(r["day_ms"]),
                                "open": float(r["open"]),
                                "high": float(r["high"]),
                                "low": float(r["low"]),
                                "close": float(r["close"]),
                                "is_estimated": str(r.get("source") or "snapshot") != "official",
                            }
                            for r in local_rows
                        ]
                        merged_local_count = len(bars)
                        merged_estimated_count = sum(1 for b in bars if b["is_estimated"])
                        local_only = True

        if not bars:
            raise ValueError(f"**{cname}** 在 {effective_candle_label} 區間暫無 K 線資料。")
        png_bytes = await asyncio.to_thread(
            render_candlestick_chart,
            cname,
            bars,
            candle_label=effective_candle_label,
            list_price=list_price,
            unit_time_sec=int(preset["unit_time_sec"]),
        )
        mode_title = f"K 線圖（{effective_candle_label}）"
        filename = f"chart_{cid}_candle_{timeframe}.png"
    else:
        if begin_ms is not None:
            points = await api.get_company_price_history(
                cid,
                begin_ms=begin_ms,
                hours=int(preset["hours"]),
                use_cache=use_cache,
            )
        else:
            points = await api.get_company_price_history(
                cid,
                hours=int(preset["hours"]),
                use_cache=use_cache,
            )
        points = list(points or [])

        if use_local_history and store is not None and hasattr(store, "get_company_daily_prices"):
            try:
                local_rows = await asyncio.to_thread(
                    store.get_company_daily_prices,
                    cid,
                    begin_ms=effective_begin_ms,
                )
            except Exception as exc:
                log.debug("讀取本機每日股價失敗 (%s): %s", cid, exc)
                local_rows = []
            if local_rows:
                if points:
                    earliest_ms = min(int(p["time_ms"]) for p in points if p.get("time_ms") is not None)
                    older_pts = [
                        {"time_ms": int(r["time_ms"]), "price": float(r["close"])}
                        for r in local_rows
                        if int(r["time_ms"]) < earliest_ms
                    ]
                    if older_pts:
                        older_rows = [r for r in local_rows if int(r["time_ms"]) < earliest_ms]
                        points = older_pts + points
                        merged_local_count = len(older_pts)
                        merged_estimated_count = sum(
                            1 for r in older_rows if str(r.get("source") or "snapshot") != "official"
                        )
                else:
                    points = [
                        {"time_ms": int(r["time_ms"]), "price": float(r["close"])}
                        for r in local_rows
                    ]
                    merged_local_count = len(points)
                    merged_estimated_count = sum(
                        1 for r in local_rows if str(r.get("source") or "snapshot") != "official"
                    )
                    local_only = True

        if not points:
            raise ValueError(f"**{cname}** 在 {effective_label} 暫無成交股價紀錄。")
        png_bytes = await asyncio.to_thread(
            render_price_line_chart,
            cname,
            points,
            last_price=last_price,
            list_price=list_price,
            timeframe_label=effective_label,
            hours=int(preset["hours"]),
        )
        mode_title = f"股價走勢圖（{effective_label}）"
        filename = f"chart_{cid}_line_{timeframe}.png"

    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"📈 {cname} — {mode_title}",
        url=f"https://acgn-stock.com/company/detail/{cid}",
        color=discord.Color.blurple(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    footer_parts = [f"最後價格 {_fmt_price(last_price or 0)}", f"掛牌參考價 {_fmt_price(list_price or 0)}"]
    if use_local_history:
        est_suffix = (
            f"（含 {merged_estimated_count} 天採樣估算，未必代表當日有成交，非官方完整 OHLC）"
            if merged_estimated_count > 0
            else ""
        )
        if local_only:
            footer_parts.append(f"本機每日紀錄（{merged_local_count} 天）{est_suffix}")
        elif merged_local_count > 0:
            footer_parts.append(f"含本機每日紀錄 +{merged_local_count} 天{est_suffix}")
        else:
            footer_parts.append("官方僅保留約 7–14 天明細，Bot 每 15 分鐘自動累積全公司紀錄")
    embed.set_footer(text=" ｜ ".join(footer_parts))
    return embed, file


_MEDAL_BAR_COLORS = ("#F1C40F", "#C0C5CE", "#CD7F32")

_SEASON_CHART_META: dict[str, tuple[str, str]] = {
    "profit": ("公司營利排行 Top 10", "#F1C40F"),
    "price": ("熱門交易排行 Top 10", "#5865F2"),
    "value": ("公司市值排行 Top 10", "#1ABC9C"),
    "capital": ("公司資本額排行 Top 10", "#9B59B6"),
    "wealth": ("玩家財富排行 Top 10", "#E67E22"),
}


def _fmt_compact_money(val: float | int) -> str:
    """將大額金額轉為圖表易讀格式（例如 $1.25B / $48.5M / $12.3K）。"""
    v = float(val)
    sign = "-" if v < 0 else ""
    av = abs(v)
    if av >= 1_000_000_000:
        return f"{sign}${av / 1_000_000_000:.2f}B"
    if av >= 1_000_000:
        return f"{sign}${av / 1_000_000:.2f}M"
    if av >= 10_000:
        return f"{sign}${av / 1_000:.1f}K"
    return f"{sign}${int(round(av)):,}"


def _truncate_chart_label(text: str, max_len: int = 14) -> str:
    s = str(text or "").strip()
    if len(s) <= max_len:
        return s
    return s[: max(1, max_len - 1)] + "…"


def render_season_report_bar_chart(
    board_title: str,
    entries: list[tuple[str, float]],
    *,
    subtitle: str = "",
    bar_color: str = _LINE_COLOR,
    value_labels: list[str] | None = None,
    is_percent: bool = False,
) -> bytes:
    """將商業季報 Top 10 資料渲染為 Discord 深色主題橫向長條圖 PNG。"""
    raw_pairs = list(entries or [])[:10]
    clean: list[tuple[str, float, str | None]] = []
    for idx, (name, val) in enumerate(raw_pairs):
        if val is None:
            continue
        v_lbl = (
            str(value_labels[idx])
            if value_labels is not None and idx < len(value_labels)
            else None
        )
        clean.append((str(name or "未知"), float(val), v_lbl))
    if not clean:
        raise ValueError("本排行榜暫無可繪製的資料。")

    labels = [f"#{i + 1} {_truncate_chart_label(name, 14)}" for i, (name, _, _) in enumerate(clean)]
    values = [val for _, val, _ in clean]
    custom_val_labels = [lbl for _, _, lbl in clean]
    colors = [
        _MEDAL_BAR_COLORS[i] if i < len(_MEDAL_BAR_COLORS) else bar_color
        for i in range(len(clean))
    ]

    min_v = min(values)
    max_v = max(values)
    fig_h = max(4.2, 1.3 + 0.44 * len(clean))
    with _MPL_LOCK:
        _configure_cjk_font()
        fig, ax = plt.subplots(figsize=(9.6, fig_h), dpi=140)
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax)
            ax.grid(True, axis="x", color=_GRID_COLOR, linestyle="--", linewidth=0.7, alpha=0.8)
            ax.grid(False, axis="y")

            ys = list(range(len(clean)))
            bars = ax.barh(ys, values, color=colors, height=0.62, edgecolor="none", zorder=3)
            ax.invert_yaxis()
            ax.set_yticks(ys)
            ax.set_yticklabels(labels, color=_TEXT_PRIMARY, fontsize=9.5)

            has_custom_labels = any(lbl is not None for lbl in custom_val_labels)
            right_pad = 0.34 if has_custom_labels else 0.24
            if min_v < 0.0 < max_v:
                span = max(max_v - min_v, 1.0)
                ax.set_xlim(min_v - span * 0.24, max_v + span * right_pad)
                ax.axvline(0.0, color=_TEXT_MUTED, linewidth=1.0, alpha=0.75, zorder=2)
            elif max_v <= 0.0:
                span = max(abs(min_v), 1.0)
                ax.set_xlim(min_v - span * 0.28, span * 0.08)
                ax.axvline(0.0, color=_TEXT_MUTED, linewidth=1.0, alpha=0.75, zorder=2)
            else:
                span = max(max_v, 1.0)
                ax.set_xlim(0.0, span * (1.0 + right_pad))
            if is_percent:
                ax.xaxis.set_major_formatter(
                    plt.FuncFormatter(lambda v, _: f"{v:.1f}%" if span < 5.0 else f"{v:.0f}%")
                )
            else:
                ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: _fmt_compact_money(v)))

            offset = span * 0.015
            for bar, val, custom_lbl in zip(bars, values, custom_val_labels):
                if val < 0.0:
                    tx = val - offset
                    ha = "right"
                else:
                    tx = val + offset
                    ha = "left"
                txt = (
                    custom_lbl
                    if custom_lbl is not None
                    else (f"{val:.1f}%" if is_percent else _fmt_compact_money(val))
                )
                ax.text(
                    tx,
                    bar.get_y() + bar.get_height() / 2.0,
                    txt,
                    va="center",
                    ha=ha,
                    color=_TEXT_PRIMARY,
                    fontsize=9.0,
                    fontweight="bold",
                )

            ax.set_title(
                f"商業季度報告｜{board_title}",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
                loc="left",
                pad=26 if subtitle else 14,
            )
            if subtitle:
                ax.text(
                    0.0,
                    1.02,
                    subtitle,
                    transform=ax.transAxes,
                    color=_TEXT_MUTED,
                    fontsize=9.0,
                    va="bottom",
                    ha="left",
                )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)


async def build_season_report_chart_message(
    season_doc: dict[str, Any],
    report: dict[str, list[dict[str, Any]]],
    company_names: dict[str, str],
    user_names: dict[str, str],
    *,
    tab: str = "profit",
) -> tuple[discord.Embed, discord.File]:
    """組裝商業季報 Top 10 橫向長條圖的 Discord (Embed, File)。"""
    sid = str(season_doc.get("_id") or "")
    tab_key = tab if tab in _SEASON_CHART_META else "profit"
    board_title, bar_color = _SEASON_CHART_META[tab_key]
    rows = (report.get(tab_key) or [])[:10]
    if not rows:
        raise ValueError(f"本季度「{board_title}」尚無資料可繪製。")

    entries: list[tuple[str, float]] = []
    value_labels: list[str] | None = None
    is_percent = False
    top_profit_for_sub: float | None = None
    if tab_key == "wealth":
        for r in rows:
            uid = str(r.get("userId") or "")
            name = user_names.get(uid) or uid[:8] or "未知玩家"
            total = int(r.get("money") or 0) + int(r.get("stocksValue") or 0)
            entries.append((name, float(total)))
    elif tab_key == "profit":
        # 官方公司營利排行係依「益本比（priceToEarn）」由高到低排序；有提供時以益本比作長條長度並附註總營利
        has_p2e = any(r.get("priceToEarn") is not None for r in rows)
        if has_p2e:
            is_percent = True
            value_labels = []
            board_title = "公司營利排行 Top 10（依益本比）"
            for r in rows:
                cid = str(r.get("companyId") or "")
                name = company_names.get(cid) or cid[:8]
                p2e_pct = float(r.get("priceToEarn") or 0) * 100.0
                prof = float(r.get("profit") or 0)
                if top_profit_for_sub is None:
                    top_profit_for_sub = prof
                entries.append((name, p2e_pct))
                value_labels.append(f"{p2e_pct:.1f}%（{_fmt_compact_money(prof)}）")
        else:
            for r in rows:
                cid = str(r.get("companyId") or "")
                name = company_names.get(cid) or cid[:8]
                entries.append((name, float(r.get("profit") or 0)))
    elif tab_key == "price":
        for r in rows:
            cid = str(r.get("companyId") or "")
            name = company_names.get(cid) or cid[:8]
            total_m = int(r.get("totalDealMoney") or 0) + int(r.get("productProfit") or 0)
            entries.append((name, float(total_m)))
    elif tab_key == "value":
        for r in rows:
            cid = str(r.get("companyId") or "")
            name = company_names.get(cid) or cid[:8]
            last_p = int(r.get("lastPrice") or 0)
            rel = int(r.get("totalRelease") or 0)
            total_v = int(r.get("totalValue") or 0) or (last_p * rel)
            entries.append((name, float(total_v)))
    elif tab_key == "capital":
        for r in rows:
            cid = str(r.get("companyId") or "")
            name = company_names.get(cid) or cid[:8]
            entries.append((name, float(r.get("capital") or 0)))

    top_name, top_val = entries[0]
    if is_percent:
        prof_note = f"｜營利 {_fmt_compact_money(top_profit_for_sub)}" if top_profit_for_sub is not None else ""
        subtitle = f"第 1 名：{top_name}（益本比 {top_val:.1f}%{prof_note}）  |  顯示前 {len(entries)} 名"
    else:
        subtitle = f"第 1 名：{top_name}（{_fmt_compact_money(top_val)}）  |  顯示前 {len(entries)} 名"
    png_bytes = await asyncio.to_thread(
        render_season_report_bar_chart,
        board_title,
        entries,
        subtitle=subtitle,
        bar_color=bar_color,
        value_labels=value_labels,
        is_percent=is_percent,
    )
    filename = f"season_report_{sid or 'latest'}_{tab_key}_top10.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"📊 商業季度報告 — {board_title}",
        url=f"https://acgn-stock.com/seasonalReport/{sid}" if sid else "https://acgn-stock.com",
        color=discord.Color.blurple(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=f"Season ID: {sid or 'latest'}｜點擊下方按鈕即時切換五榜圖表")
    return embed, file


async def collect_museum_company_history(
    api: Any,
    rounds: list[dict[str, Any]],
    company_name: str,
) -> list[dict[str, Any]]:
    """跨歷史賽季彙整同名角色的結算股價與總市值紀錄（由舊到新排序）。"""
    target_norm = str(company_name or "").strip().casefold()
    if not target_norm or not rounds:
        return []

    sem = asyncio.Semaphore(4)

    async def _fetch_round(rinfo: dict[str, Any]) -> dict[str, Any] | None:
        rkey = str(rinfo.get("round") or "")
        if not rkey:
            return None
        async with sem:
            try:
                comps = await api.get_museum_round_companies(rkey, use_cache=True)
            except Exception:
                return None
        matched = [
            c
            for c in (comps or [])
            if isinstance(c, dict)
            and str(c.get("companyName") or "").strip().casefold() == target_norm
        ]
        if not matched:
            return None
        # 若同賽季出現多筆同名公司，優先取未查封且市值最高者
        matched.sort(
            key=lambda c: (not bool(c.get("isSeal")), float(c.get("totalValue") or 0)),
            reverse=True,
        )
        best = matched[0]
        price_raw = best.get("lastPrice") if best.get("lastPrice") is not None else best.get("listPrice")
        price = float(price_raw or 0)
        rel = float(best.get("totalRelease") or 0)
        total_val = float(best.get("totalValue") or 0) or (price * rel)
        num = int(rinfo.get("num") or 0)
        return {
            "round": rkey,
            "num": num,
            "label": f"R{num}" if num > 0 else rkey,
            "title": str(rinfo.get("title") or rkey),
            "price": price,
            "total_value": total_val,
            "is_seal": bool(best.get("isSeal")),
        }

    results = await asyncio.gather(*(_fetch_round(r) for r in rounds))
    history = [item for item in results if item is not None]
    history.sort(key=lambda x: (int(x["num"]), str(x["round"])))
    return history


def render_museum_company_trend_chart(
    company_name: str,
    history: list[dict[str, Any]],
) -> bytes:
    """將角色跨賽季股價與總市值資料渲染為雙面板 Discord 深色主題 PNG 曲線圖。"""
    valid = [h for h in (history or []) if isinstance(h, dict)]
    if not valid:
        raise ValueError(f"歷史博物館中找不到「{company_name}」的跨賽季股價資料。")

    with _MPL_LOCK:
        _configure_cjk_font()
        xs = list(range(len(valid)))
        labels = [str(h.get("label") or h.get("round") or f"#{i + 1}") for i, h in enumerate(valid)]
        prices = [float(h.get("price") or 0) for h in valid]
        values = [float(h.get("total_value") or 0) for h in valid]

        best_p_idx = max(range(len(prices)), key=lambda i: prices[i])
        best_v_idx = max(range(len(values)), key=lambda i: values[i])

        fig, (ax_p, ax_v) = plt.subplots(
            2,
            1,
            figsize=(9.6, 6.0),
            dpi=140,
            sharex=True,
            gridspec_kw={"height_ratios": [1.05, 1.0]},
        )
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax_p)
            _apply_dark_style(ax_v)

            # 上圖：結算股價曲線
            ax_p.plot(xs, prices, color=_UP_COLOR, marker="o", linewidth=2.2, markersize=5.5, zorder=3)
            if len(xs) > 1:
                ax_p.fill_between(xs, prices, min(prices) * 0.9, color=_UP_COLOR, alpha=0.14, zorder=2)
            p_hi = max(prices) if prices else 1.0
            p_lo = min(prices) if prices else 0.0
            p_pad = max(1.0, (p_hi - p_lo) * 0.22)
            ax_p.set_ylim(max(0.0, p_lo - p_pad * 0.5), p_hi + p_pad)
            ax_p.set_ylabel("結算股價", color=_TEXT_MUTED, fontsize=9.5)
            ax_p.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: _fmt_compact_money(v)))
            if len(xs) <= 14:
                for x, p in zip(xs, prices):
                    ax_p.annotate(
                        _fmt_compact_money(p),
                        (x, p),
                        textcoords="offset points",
                        xytext=(0, 7),
                        ha="center",
                        color=_TEXT_PRIMARY,
                        fontsize=8.2,
                    )

            # 下圖：結算總市值長條 + 趨勢線
            ax_v.bar(xs, values, width=0.52, color=_MA10_COLOR, alpha=0.45, zorder=2)
            ax_v.plot(xs, values, color=_MA10_COLOR, marker="s", linewidth=1.8, markersize=4.5, zorder=3)
            v_hi = max(values) if values else 1.0
            ax_v.set_ylim(0.0, max(1.0, v_hi * 1.24))
            ax_v.set_ylabel("結算總市值", color=_TEXT_MUTED, fontsize=9.5)
            ax_v.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: _fmt_compact_money(v)))
            if len(xs) <= 14:
                for x, v in zip(xs, values):
                    ax_v.annotate(
                        _fmt_compact_money(v),
                        (x, v),
                        textcoords="offset points",
                        xytext=(0, 6),
                        ha="center",
                        color=_TEXT_MUTED,
                        fontsize=8.0,
                    )

            ax_v.set_xticks(xs)
            ax_v.set_xticklabels(labels, rotation=0 if len(xs) <= 12 else 30, ha="center")

            fig.suptitle(
                f"{company_name}｜跨賽季股價與總市值趨勢",
                x=0.075,
                y=0.965,
                ha="left",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
            )
            fig.text(
                0.075,
                0.915,
                (
                    f"登場 {len(valid)} 屆  |  最高股價 {_fmt_compact_money(prices[best_p_idx])} ({labels[best_p_idx]})  |  "
                    f"最高市值 {_fmt_compact_money(values[best_v_idx])} ({labels[best_v_idx]})"
                ),
                color=_TEXT_MUTED,
                fontsize=9.0,
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.90))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)

async def build_museum_company_trend_message(
    api: Any,
    rounds: list[dict[str, Any]],
    company_name: str,
) -> tuple[discord.Embed, discord.File]:
    """抓取角色跨賽季股價／市值並渲染 PNG，回傳 Discord (Embed, File)。"""
    history = await collect_museum_company_history(api, rounds, company_name)
    if not history:
        raise ValueError(f"歷史博物館中找不到「{company_name}」的跨賽季紀錄。")

    png_bytes = await asyncio.to_thread(
        render_museum_company_trend_chart,
        company_name,
        history,
    )
    filename = "museum_company_trend.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"🏛️ {company_name} — 跨賽季股價／市值曲線",
        url="https://museum.acgn-stock.com/",
        color=discord.Color.blue(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=f"橫跨 {len(history)} 屆歷史賽季（{history[0]['label']} ～ {history[-1]['label']}）")
    return embed, file


async def collect_museum_player_history(
    api: Any,
    rounds: list[dict[str, Any]],
    user_id: str,
    player_name: str = "",
) -> list[dict[str, Any]]:
    """跨歷史賽季彙整玩家最終季報總財富與大富翁排名紀錄（未進前 100 名時自動補查 accountInfo 估算結算資產）。"""
    uid_target = str(user_id or "").strip()
    name_norm = str(player_name or "").strip().casefold()
    if (not uid_target and not name_norm) or not rounds:
        return []

    sem = asyncio.Semaphore(4)

    async def _fetch_round(rinfo: dict[str, Any]) -> dict[str, Any] | None:
        rkey = str(rinfo.get("round") or "")
        if not rkey:
            return None
        num = int(rinfo.get("num") or 0)
        label = f"R{num}" if num > 0 else rkey
        title = str(rinfo.get("title") or rkey)

        async with sem:
            try:
                wealth_data = await api.get_museum_round_wealth_rank(rkey, use_cache=True)
            except Exception:
                wealth_data = None

        rows = (wealth_data or {}).get("rows") or []
        hit_idx: int | None = None
        hit_row: dict[str, Any] | None = None
        for idx, row in enumerate(rows, start=1):
            if not isinstance(row, dict):
                continue
            if uid_target and str(row.get("userId") or "") == uid_target:
                hit_idx = idx
                hit_row = row
                break
        if hit_row is None and not uid_target and name_norm:
            for idx, row in enumerate(rows, start=1):
                if not isinstance(row, dict):
                    continue
                if str(row.get("name") or "").strip().casefold() == name_norm:
                    hit_idx = idx
                    hit_row = row
                    break

        if hit_row is not None and hit_idx is not None:
            total_w = float(
                hit_row.get("totalWealth")
                if hit_row.get("totalWealth") is not None
                else (float(hit_row.get("money") or 0) + float(hit_row.get("stocksValue") or 0))
            )
            return {
                "round": rkey,
                "num": num,
                "label": label,
                "title": title,
                "total_wealth": total_w,
                "rank": hit_idx,
                "total_ranked": len(rows),
            }

        # 未進入該屆大富翁前 100 名：先查名冊確認是否參賽，有參賽才補查 accountInfo 計算估算總資產
        if not (hasattr(api, "get_museum_round_users") and hasattr(api, "get_museum_player_detail")):
            return None

        async with sem:
            try:
                user_map = await api.get_museum_round_users(rkey, use_cache=True)
            except Exception:
                return None

        if not isinstance(user_map, dict) or not user_map:
            return None

        matched_uid = ""
        if uid_target:
            if uid_target in user_map:
                matched_uid = uid_target
        elif name_norm:
            for u_k, u_v in user_map.items():
                if str(u_v or "").strip().casefold() == name_norm:
                    matched_uid = str(u_k)
                    break
        if not matched_uid:
            return None

        async with sem:
            try:
                detail = await api.get_museum_player_detail(rkey, matched_uid, use_cache=True)
            except Exception:
                return None

        pw = (detail or {}).get("wealth") if isinstance(detail, dict) else None
        stocks = (detail or {}).get("stocks") if isinstance(detail, dict) else None
        pw_dict = pw if isinstance(pw, dict) else {}
        stock_list = stocks if isinstance(stocks, list) else []

        has_money = pw_dict.get("money") is not None
        has_last_w = pw_dict.get("lastSeasonTotalWealth") is not None
        if not has_money and not has_last_w and not stock_list:
            return None

        total_stock_val = 0.0
        if stock_list and hasattr(api, "get_museum_round_companies"):
            async with sem:
                try:
                    comps = await api.get_museum_round_companies(rkey, use_cache=True)
                except Exception:
                    comps = []
            price_map: dict[str, float] = {}
            for c in comps or []:
                if not isinstance(c, dict) or c.get("isSeal"):
                    continue
                cid = str(c.get("_id") or "")
                if not cid:
                    continue
                p_raw = c.get("lastPrice") if c.get("lastPrice") is not None else c.get("listPrice")
                price_map[cid] = float(p_raw or 0)
            for s in stock_list:
                if not isinstance(s, dict) or s.get("isSeal"):
                    continue
                cid = str(s.get("companyId") or "")
                qty = int(s.get("stocks") or 0)
                if qty > 0 and cid in price_map:
                    total_stock_val += qty * price_map[cid]

        if has_money:
            total_w = float(pw_dict["money"]) + total_stock_val
        elif has_last_w:
            total_w = float(pw_dict["lastSeasonTotalWealth"])
        else:
            total_w = total_stock_val

        return {
            "round": rkey,
            "num": num,
            "label": label,
            "title": title,
            "total_wealth": max(0.0, total_w),
            "rank": None,
            "total_ranked": len(rows),
        }

    results = await asyncio.gather(*(_fetch_round(r) for r in rounds))
    history = [item for item in results if item is not None]
    history.sort(key=lambda x: (int(x["num"]), str(x["round"])))
    return history


def render_museum_player_trend_chart(
    player_name: str,
    history: list[dict[str, Any]],
) -> bytes:
    """將玩家跨賽季總財富與大富翁排名渲染為雙面板 Discord 深色主題 PNG（支援未入榜賽季補查）。"""
    valid = [h for h in (history or []) if isinstance(h, dict)]
    if not valid:
        raise ValueError(f"歷史博物館中找不到「{player_name}」的跨賽季財富紀錄。")

    with _MPL_LOCK:
        _configure_cjk_font()
        xs = list(range(len(valid)))
        labels = [str(h.get("label") or h.get("round") or f"#{i + 1}") for i, h in enumerate(valid)]
        wealths = [float(h.get("total_wealth") or 0) for h in valid]
        raw_ranks: list[int | None] = [
            int(h["rank"]) if h.get("rank") is not None else None for h in valid
        ]
        ranked_pts = [(x, r) for x, r in zip(xs, raw_ranks) if r is not None]

        best_w_idx = max(range(len(wealths)), key=lambda i: wealths[i])

        fig, (ax_w, ax_r) = plt.subplots(
            2,
            1,
            figsize=(9.6, 6.0),
            dpi=140,
            sharex=True,
            gridspec_kw={"height_ratios": [1.05, 1.0]},
        )
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax_w)
            _apply_dark_style(ax_r)

            # 上圖：跨賽季結算總財富（入榜實心圓點、未入榜補查空心圓點）
            ax_w.plot(xs, wealths, color=_MA5_COLOR, linewidth=2.2, zorder=3)
            ranked_w_x = [x for x, r in zip(xs, raw_ranks) if r is not None]
            ranked_w_y = [w for w, r in zip(wealths, raw_ranks) if r is not None]
            unranked_w_x = [x for x, r in zip(xs, raw_ranks) if r is None]
            unranked_w_y = [w for w, r in zip(wealths, raw_ranks) if r is None]
            if ranked_w_x:
                ax_w.scatter(ranked_w_x, ranked_w_y, color=_MA5_COLOR, s=30, zorder=4)
            if unranked_w_x:
                ax_w.scatter(
                    unranked_w_x,
                    unranked_w_y,
                    facecolors=_BG_PLOT,
                    edgecolors=_MA5_COLOR,
                    linewidths=1.6,
                    s=30,
                    zorder=4,
                    label="未入前100補查",
                )
                ax_w.legend(loc="upper right", frameon=False, labelcolor=_TEXT_MUTED, fontsize=8.3)
            if len(xs) > 1:
                ax_w.fill_between(xs, wealths, 0.0, color=_MA5_COLOR, alpha=0.14, zorder=2)
            w_hi = max(wealths) if wealths else 1.0
            ax_w.set_ylim(0.0, max(1.0, w_hi * 1.24))
            ax_w.set_ylabel("總財富", color=_TEXT_MUTED, fontsize=9.5)
            ax_w.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: _fmt_compact_money(v)))
            if len(xs) <= 14:
                for x, w in zip(xs, wealths):
                    ax_w.annotate(
                        _fmt_compact_money(w),
                        (x, w),
                        textcoords="offset points",
                        xytext=(0, 7),
                        ha="center",
                        color=_TEXT_PRIMARY,
                        fontsize=8.2,
                    )

            # 下圖：大富翁排名（第 1 名在最上方；未入榜賽季留空斷線）
            ax_r.set_ylabel("大富翁排名", color=_TEXT_MUTED, fontsize=9.5)
            if ranked_pts:
                rank_series = [float(r) if r is not None else float("nan") for r in raw_ranks]
                ax_r.plot(xs, rank_series, color=_MA10_COLOR, marker="D", linewidth=2.2, markersize=5.5, zorder=3)
                only_ranks = [r for _, r in ranked_pts]
                r_max = max(only_ranks)
                r_min = min(only_ranks)
                r_pad = max(1.0, (r_max - r_min) * 0.22)
                r_top_pad = max(1.0, (r_max - r_min) * 0.12)
                ax_r.set_ylim(r_max + r_pad, r_min - r_top_pad)
                ax_r.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"#{int(round(v))}" if v >= 1 else ""))
                if len(xs) <= 14:
                    for x, r in ranked_pts:
                        ax_r.annotate(
                            f"#{r}",
                            (x, r),
                            textcoords="offset points",
                            xytext=(0, 7),
                            ha="center",
                            color=_TEXT_PRIMARY,
                            fontsize=8.4,
                            fontweight="bold",
                        )
            else:
                ax_r.set_ylim(100, 1)
                ax_r.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"#{int(round(v))}" if v >= 1 else ""))
                ax_r.text(
                    0.5,
                    0.5,
                    "尚無大富翁前 100 名入榜紀錄",
                    transform=ax_r.transAxes,
                    ha="center",
                    va="center",
                    color=_TEXT_MUTED,
                    fontsize=10.0,
                )

            ax_r.set_xticks(xs)
            rot = 0 if len(xs) <= 12 else (30 if len(xs) <= 22 else 45)
            tick_fs = 9.0 if len(xs) <= 20 else 7.8
            ax_r.set_xticklabels(labels, rotation=rot, ha="center", fontsize=tick_fs)

            fig.suptitle(
                f"{player_name}｜跨賽季財富與大富翁排名走勢",
                x=0.075,
                y=0.965,
                ha="left",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
            )
            ranked_cnt = len(ranked_pts)
            unranked_cnt = len(valid) - ranked_cnt
            count_txt = (
                f"參賽 {len(valid)} 屆（入榜 {ranked_cnt} 屆）"
                if unranked_cnt > 0
                else f"入榜 {ranked_cnt} 屆"
            )
            sub_parts = [
                count_txt,
                f"最高總財富 {_fmt_compact_money(wealths[best_w_idx])} ({labels[best_w_idx]})",
            ]
            if ranked_pts:
                best_x, best_r = min(ranked_pts, key=lambda p: p[1])
                sub_parts.append(f"最佳名次 #{best_r} ({labels[best_x]})")
            fig.text(
                0.075,
                0.915,
                "  |  ".join(sub_parts),
                color=_TEXT_MUTED,
                fontsize=9.0,
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.90))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)


async def build_museum_player_trend_message(
    api: Any,
    rounds: list[dict[str, Any]],
    user_id: str,
    player_name: str = "",
) -> tuple[discord.Embed, discord.File]:
    """抓取玩家跨賽季財富／排名並渲染 PNG，回傳 Discord (Embed, File)。"""
    display_name = str(player_name or user_id or "未知玩家").strip()
    history = await collect_museum_player_history(api, rounds, user_id, player_name=player_name)
    if not history:
        raise ValueError(f"歷史博物館中找不到「{display_name}」的跨賽季財富紀錄。")

    png_bytes = await asyncio.to_thread(
        render_museum_player_trend_chart,
        display_name,
        history,
    )
    filename = "museum_player_trend.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"👑 {display_name} — 跨賽季財富／排名走勢",
        url="https://museum.acgn-stock.com/",
        color=discord.Color.gold(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    ranked_cnt = sum(1 for h in history if h.get("rank") is not None)
    unranked_cnt = len(history) - ranked_cnt
    if unranked_cnt > 0:
        footer = (
            f"共 {len(history)} 屆歷史賽季（大富翁入榜 {ranked_cnt} 屆、未入榜補查 {unranked_cnt} 屆｜"
            f"{history[0]['label']} ～ {history[-1]['label']}）"
        )
    else:
        footer = f"共入榜 {len(history)} 屆歷史賽季（{history[0]['label']} ～ {history[-1]['label']}）"
    embed.set_footer(text=footer)
    return embed, file


_DONUT_PALETTE = (
    "#5865F2",
    "#F1C40F",
    "#00A8FC",
    "#F23F43",
    "#23A55A",
    "#9B59B6",
    "#E67E22",
    "#1ABC9C",
    "#EB459E",
    "#949BA4",
)


def render_orderbook_depth_chart(
    company_name: str,
    buy_orders: list[dict[str, Any]],
    sell_orders: list[dict[str, Any]],
    *,
    last_price: int | float | None = None,
) -> bytes:
    """將公司即時委買／委賣掛單渲染為累積買賣盤深度階梯圖 PNG。"""
    buy_by_price: dict[float, int] = {}
    for o in (buy_orders or []):
        if not isinstance(o, dict):
            continue
        p = o.get("unitPrice")
        rem = max(0, int(o.get("amount") or 0) - int(o.get("done") or 0))
        if p is not None and rem > 0:
            pf = float(p)
            buy_by_price[pf] = buy_by_price.get(pf, 0) + rem

    sell_by_price: dict[float, int] = {}
    for o in (sell_orders or []):
        if not isinstance(o, dict):
            continue
        p = o.get("unitPrice")
        rem = max(0, int(o.get("amount") or 0) - int(o.get("done") or 0))
        if p is not None and rem > 0:
            pf = float(p)
            sell_by_price[pf] = sell_by_price.get(pf, 0) + rem

    if not buy_by_price and not sell_by_price:
        raise ValueError(f"**{company_name}** 目前盤面無任何有效買單或賣單。")

    with _MPL_LOCK:
        _configure_cjk_font()

        # 買單由最高買價往低價累積（畫圖時由低到高排列）
        buy_desc = sorted(buy_by_price.items(), key=lambda x: x[0], reverse=True)
        buy_cum_desc: list[tuple[float, int]] = []
        acc = 0
        for p, qty in buy_desc:
            acc += qty
            buy_cum_desc.append((p, acc))
        buy_pts = list(reversed(buy_cum_desc))
        total_buy = acc

        # 賣單由最低賣價往高價累積
        sell_asc = sorted(sell_by_price.items(), key=lambda x: x[0])
        sell_pts: list[tuple[float, int]] = []
        acc = 0
        for p, qty in sell_asc:
            acc += qty
            sell_pts.append((p, acc))
        total_sell = acc

        fig, ax = plt.subplots(figsize=(9.4, 4.9), dpi=140)
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax)

            if buy_pts:
                bx = [p for p, _ in buy_pts]
                by = [q for _, q in buy_pts]
                if len(bx) == 1:
                    ax.bar(bx, by, width=max(1.0, bx[0] * 0.02), color=_DOWN_COLOR, alpha=0.55, label=f"買盤累積（{total_buy:,} 股）", zorder=3)
                else:
                    ax.step(bx, by, where="pre", color=_DOWN_COLOR, linewidth=2.2, label=f"買盤累積（{total_buy:,} 股）", zorder=3)
                    ax.fill_between(bx, by, 0, step="pre", color=_DOWN_COLOR, alpha=0.22, zorder=2)

            if sell_pts:
                sx = [p for p, _ in sell_pts]
                sy = [q for _, q in sell_pts]
                if len(sx) == 1:
                    ax.bar(sx, sy, width=max(1.0, sx[0] * 0.02), color=_UP_COLOR, alpha=0.55, label=f"賣盤累積（{total_sell:,} 股）", zorder=3)
                else:
                    ax.step(sx, sy, where="post", color=_UP_COLOR, linewidth=2.2, label=f"賣盤累積（{total_sell:,} 股）", zorder=3)
                    ax.fill_between(sx, sy, 0, step="post", color=_UP_COLOR, alpha=0.22, zorder=2)

            if last_price is not None and float(last_price) > 0:
                lp = float(last_price)
                ax.axvline(lp, color=_MA5_COLOR, linestyle="--", linewidth=1.4, alpha=0.9, label=f"最後價 {_fmt_price(lp)}", zorder=4)

            max_y = max(total_buy, total_sell, 1)
            ax.set_ylim(0, max_y * 1.18)
            ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"${v:,.0f}"))
            ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"{int(round(v)):,}"))
            ax.set_xlabel("掛單價位", color=_TEXT_MUTED, fontsize=9.2)
            ax.set_ylabel("累積股數", color=_TEXT_MUTED, fontsize=9.2)
            ax.legend(loc="upper center", ncol=3, frameon=False, labelcolor=_TEXT_PRIMARY, fontsize=8.8)

            best_bid = f"{_fmt_price(buy_desc[0][0])}" if buy_desc else "無"
            best_ask = f"{_fmt_price(sell_asc[0][0])}" if sell_asc else "無"
            ax.set_title(
                f"{company_name}｜即時買賣盤深度圖",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
                loc="left",
                pad=26,
            )
            ax.text(
                0.0,
                1.02,
                f"最高買價 {best_bid}  |  最低賣價 {best_ask}  |  買單總量 {total_buy:,} 股  |  賣單總量 {total_sell:,} 股",
                transform=ax.transAxes,
                color=_TEXT_MUTED,
                fontsize=9.0,
                va="bottom",
                ha="left",
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)

async def build_orderbook_depth_message(
    api: Any,
    company: dict[str, Any],
) -> tuple[discord.Embed, discord.File]:
    """抓取公司即時買賣單並繪製買賣盤深度圖，回傳 (Embed, File)。"""
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    buy_orders, sell_orders = await asyncio.gather(
        api.get_company_orders(cid, "buy", offset=0),
        api.get_company_orders(cid, "sell", offset=0),
    )
    png_bytes = await asyncio.to_thread(
        render_orderbook_depth_chart,
        cname,
        buy_orders,
        sell_orders,
        last_price=company.get("lastPrice"),
    )
    filename = f"depth_{cid}.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"📊 {cname} — 即時買賣盤深度圖",
        url=f"https://acgn-stock.com/company/detail/{cid}",
        color=discord.Color.teal(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=f"最後價格 {_fmt_price(company.get('lastPrice') or 0)} ｜ 掛牌參考價 {_fmt_price(company.get('listPrice') or 0)}")
    return embed, file


def _render_donut_chart(
    title: str,
    subtitle: str,
    slices: list[tuple[str, float, str | None]],
    center_label: str,
    center_value: str,
    *,
    value_fmt: str = "money",
) -> bytes:
    """共用 Discord 深色主題甜甜圈圖繪製器（右側附精確百分比與數值圖例）。"""
    valid = [(str(name), float(val), col) for name, val, col in slices if float(val) > 0]
    if not valid:
        raise ValueError("查無可繪製的配置資料。")

    with _MPL_LOCK:
        _configure_cjk_font()
        total = sum(v for _, v, _ in valid)
        vals = [v for _, v, _ in valid]
        colors = [
            col if col else _DONUT_PALETTE[i % len(_DONUT_PALETTE)]
            for i, (_, _, col) in enumerate(valid)
        ]

        fig, (ax_pie, ax_leg) = plt.subplots(
            1,
            2,
            figsize=(9.6, 5.0),
            dpi=140,
            gridspec_kw={"width_ratios": [1.15, 1.0]},
        )
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            ax_pie.set_facecolor(_BG_OUTER)
            ax_leg.set_facecolor(_BG_OUTER)
            ax_leg.axis("off")

            wedges, _ = ax_pie.pie(
                vals,
                colors=colors,
                startangle=90,
                counterclock=False,
                wedgeprops={"width": 0.42, "edgecolor": _BG_OUTER, "linewidth": 2.0},
            )
            ax_pie.text(0, 0.09, center_label, ha="center", va="center", color=_TEXT_MUTED, fontsize=9.5)
            ax_pie.text(0, -0.10, center_value, ha="center", va="center", color=_TEXT_PRIMARY, fontsize=12.5, fontweight="bold")

            legend_labels = []
            for name, val, _ in valid:
                pct = (val / total * 100.0) if total > 0 else 0.0
                val_txt = _fmt_compact_money(val) if value_fmt == "money" else f"{int(round(val)):,} 股"
                legend_labels.append(f"{_truncate_chart_label(name, 13)}  {pct:5.1f}%  ({val_txt})")

            ax_leg.legend(
                wedges,
                legend_labels,
                loc="center left",
                frameon=False,
                labelcolor=_TEXT_PRIMARY,
                fontsize=9.2,
                handlelength=1.2,
                labelspacing=0.72,
            )

            fig.suptitle(
                title,
                x=0.055,
                y=0.96,
                ha="left",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
            )
            if subtitle:
                fig.text(0.055, 0.90, subtitle, color=_TEXT_MUTED, fontsize=9.0)

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.89))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)

_PENDING_SELL_INFLIGHT: dict[tuple[int, str, int], asyncio.Task[tuple[int, str]]] = {}


async def _fetch_pending_sell_shares(
    api: Any,
    company_id: str,
    *,
    max_pages: int = 3,
    cache_ttl: float = 30.0,
    negative_cache_ttl: float = 8.0,
) -> tuple[int, str]:
    """分頁抓取公司未成交賣單並合計掛賣中股數，回傳 (pending_sell_shares, status)。

    status 取值：
    - ``"complete"``：單頁即完整取得（``len(page0) < 10`` 或無掛賣單）且所有紀錄均具穩定 ``_id``，屬單次訂閱原子快照。
    - ``"partial"``：跨頁讀取（offset 無伺服器快照保證）、存在缺少 ``_id`` 的紀錄、後續分頁失敗、重複頁或達 ``max_pages`` 上限。
    - ``"unavailable"``：未提供訂單查詢介面，或第 1 頁查詢即失敗。

    配額與快取策略：
    - 預設 ``max_pages=3``（最多 3 次 ``companyOrders`` 訂閱），避免單次圖表操作耗盡全域 18/60s DDP 配額。
    - 分頁查詢一律強制 ``use_cache=False``（若實作支援），避免混用不同時間點的單頁快取。
    - 同公司並發查詢採 single-flight 合併，正常／部分結果快取 ``cache_ttl`` 秒，``"unavailable"`` 則採短暫負快取 ``negative_cache_ttl`` 秒（預設 8 秒）。

    註：依 ACGN-stock 官方伺服器實作（``createOrder.js`` / ``retrieveOrder.js``），
    下賣單時會即時從 ``dbDirectors.stocks`` 扣除賣單股數，撤單時才補回；
    因此 ``companyDirector`` 回傳的是未鎖定持股，與此處掛賣中股數互不重疊。
    買單鎖定現金、不計入股權分母；僅統計賣單（orderType 若存在須為「賣出」）的 (amount - done)。
    """
    if not hasattr(api, "get_company_orders"):
        return 0, "unavailable"

    agg_cache_key = f"ownershipPendingSell:{company_id}:{max_pages}"
    if cache_ttl > 0 and hasattr(api, "_get_cached"):
        cached = api._get_cached(agg_cache_key)
        if isinstance(cached, tuple) and len(cached) == 2:
            return int(cached[0]), str(cached[1])

    inflight_key = (id(api), company_id, max_pages)
    existing_task = _PENDING_SELL_INFLIGHT.get(inflight_key)
    if existing_task is not None and not existing_task.done():
        return await asyncio.shield(existing_task)

    async def _fetch_page(offset: int) -> Any:
        try:
            return await api.get_company_orders(company_id, "sell", offset=offset, use_cache=False)
        except TypeError as exc:
            if "use_cache" not in str(exc):
                raise
            return await api.get_company_orders(company_id, "sell", offset=offset)

    async def _run_scan() -> tuple[int, str]:
        try:
            total_sell = 0
            seen_ids: set[str] = set()
            seen_prev_idless: set[tuple[Any, ...]] = set()
            prev_page: list[dict[str, Any]] | None = None
            status = "complete"
            page_size = 10

            for page_idx in range(max_pages):
                try:
                    page = await _fetch_page(page_idx * page_size)
                except Exception:
                    status = "unavailable" if page_idx == 0 else "partial"
                    break
                if not page:
                    if page_idx > 0:
                        status = "partial"
                    break

                if page_idx > 0:
                    # companyOrders 以即時 skip/limit 排序且無伺服器快照游標，跨頁結果一律保守標示 partial。
                    status = "partial"
                    if page == prev_page:
                        break
                prev_page = list(page)

                page_idless: set[tuple[Any, ...]] = set()
                added_new = 0
                for o in page:
                    if not isinstance(o, dict):
                        status = "partial"
                        continue
                    oid = o.get("_id")
                    if oid is not None:
                        oid_str = str(oid)
                        if oid_str in seen_ids:
                            continue
                        seen_ids.add(oid_str)
                    else:
                        # 缺乏穩定 _id 時無法保證跨頁相同訂單不產生去重歧義，保守標示 partial。
                        status = "partial"
                        sig = (
                            str(o.get("userId") or ""),
                            str(o.get("orderType") or ""),
                            int(o.get("unitPrice") or 0),
                            int(o.get("amount") or 0),
                            int(o.get("done") or 0),
                            str(o.get("createdAt") or ""),
                        )
                        if sig in seen_prev_idless:
                            continue
                        page_idless.add(sig)
                    added_new += 1
                    otype = o.get("orderType")
                    if otype is not None and str(otype) != "賣出":
                        continue
                    rem = max(0, int(o.get("amount") or 0) - int(o.get("done") or 0))
                    total_sell += rem

                seen_prev_idless.update(page_idless)
                if added_new == 0:
                    status = "partial"
                    break
                if len(page) < page_size:
                    break
                if page_idx == max_pages - 1:
                    status = "partial"

            if cache_ttl > 0 and hasattr(api, "_set_cached"):
                eff_ttl = negative_cache_ttl if status == "unavailable" else cache_ttl
                if eff_ttl > 0:
                    api._set_cached(agg_cache_key, (total_sell, status), ttl=eff_ttl)

            return total_sell, status
        finally:
            if _PENDING_SELL_INFLIGHT.get(inflight_key) is task:
                _PENDING_SELL_INFLIGHT.pop(inflight_key, None)

    task = asyncio.create_task(_run_scan())
    _PENDING_SELL_INFLIGHT[inflight_key] = task
    return await asyncio.shield(task)


def render_ownership_donut_chart(
    company_name: str,
    holders: list[tuple[str, int]],
    *,
    total_release: int,
    pending_sell_shares: int = 0,
) -> bytes:
    """將公司前幾大股東、掛賣中股數與其餘散戶持股渲染為股權集中度甜甜圈圖 PNG。"""
    clean = [(str(n), int(q)) for n, q in (holders or []) if int(q) > 0]
    pending_sell = max(0, int(pending_sell_shares or 0))
    if not clean and pending_sell <= 0:
        raise ValueError(f"**{company_name}** 查無股東持股資料。")
    clean.sort(key=lambda x: x[1], reverse=True)
    top = clean[:8]
    top_sum = sum(q for _, q in top)
    total_shares = max(int(total_release or 0), top_sum + pending_sell)
    others = max(0, total_shares - top_sum - pending_sell)

    slices: list[tuple[str, float, str | None]] = [(n, float(q), None) for n, q in top]
    if pending_sell > 0:
        slices.append(("掛賣中", float(pending_sell), "#EB459E"))
    if others > 0:
        slices.append(("其他股東", float(others), "#6D727E"))

    top3_pct = (sum(q for _, q in top[:3]) / total_shares * 100.0) if total_shares > 0 else 0.0
    sell_pct = (pending_sell / total_shares * 100.0) if total_shares > 0 else 0.0
    if top:
        top1_name, top1_q = top[0]
        top1_pct = (top1_q / total_shares * 100.0) if total_shares > 0 else 0.0
        if pending_sell > 0:
            subtitle = (
                f"最大股東：{top1_name}（{top1_pct:.1f}%）  |  前 3 大：{top3_pct:.1f}%  |  "
                f"掛賣中：{sell_pct:.1f}%  |  總釋股：{total_shares:,} 股"
            )
        else:
            subtitle = f"最大股東：{top1_name}（{top1_pct:.1f}%）  |  前 3 大合計：{top3_pct:.1f}%  |  總釋股：{total_shares:,} 股"
    else:
        subtitle = f"掛賣中：{pending_sell:,} 股（{sell_pct:.1f}%）  |  總釋股：{total_shares:,} 股"
    return _render_donut_chart(
        f"{company_name}｜股權集中度分佈",
        subtitle,
        slices,
        "總釋股數",
        f"{total_shares:,} 股",
        value_fmt="shares",
    )


_OWNERSHIP_SNAPSHOT_INFLIGHT: dict[
    tuple[int, str, int],
    asyncio.Task[tuple[list[dict[str, Any]], int, str]],
] = {}


async def _fetch_ownership_snapshot(
    api: Any,
    company_id: str,
    *,
    max_pages: int = 3,
    cache_ttl: float = 30.0,
    negative_cache_ttl: float = 8.0,
) -> tuple[list[dict[str, Any]], int, str]:
    """同步拉取大股東名單與未成交賣單並共用單一 TTL 快取，避免兩組資料命中不同時間點的舊快取。"""
    snapshot_key = f"ownershipSnapshot:{company_id}:{max_pages}"
    if cache_ttl > 0 and hasattr(api, "_get_cached"):
        cached = api._get_cached(snapshot_key)
        if isinstance(cached, tuple) and len(cached) == 3:
            return list(cached[0]), int(cached[1]), str(cached[2])

    inflight_key = (id(api), company_id, max_pages)
    existing_task = _OWNERSHIP_SNAPSHOT_INFLIGHT.get(inflight_key)
    if existing_task is not None and not existing_task.done():
        dirs, sells, status = await asyncio.shield(existing_task)
        return list(dirs), sells, status

    async def _fetch_directors_fresh() -> Any:
        try:
            return await api.get_company_directors(company_id, offset=0, use_cache=False)
        except TypeError as exc:
            if "use_cache" not in str(exc):
                raise
            return await api.get_company_directors(company_id, offset=0)

    async def _run_snapshot() -> tuple[list[dict[str, Any]], int, str]:
        try:
            raw_directors, (pending_sell, sell_status) = await asyncio.gather(
                _fetch_directors_fresh(),
                _fetch_pending_sell_shares(api, company_id, max_pages=max_pages, cache_ttl=0.0),
            )
            directors_list = list(raw_directors or [])
            if cache_ttl > 0 and hasattr(api, "_set_cached"):
                eff_ttl = negative_cache_ttl if sell_status == "unavailable" else cache_ttl
                if eff_ttl > 0:
                    api._set_cached(snapshot_key, (directors_list, pending_sell, sell_status), ttl=eff_ttl)
            return directors_list, pending_sell, sell_status
        finally:
            if _OWNERSHIP_SNAPSHOT_INFLIGHT.get(inflight_key) is task:
                _OWNERSHIP_SNAPSHOT_INFLIGHT.pop(inflight_key, None)

    task = asyncio.create_task(_run_snapshot())
    _OWNERSHIP_SNAPSHOT_INFLIGHT[inflight_key] = task
    dirs, sells, status = await asyncio.shield(task)
    return list(dirs), sells, status


async def build_ownership_donut_message(
    api: Any,
    company: dict[str, Any],
    *,
    user_names: dict[str, str] | None = None,
) -> tuple[discord.Embed, discord.File]:
    """抓取公司大股東清單與市場未成交賣單並繪製股權集中度甜甜圈圖，回傳 (Embed, File)。"""
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    directors, pending_sell_shares, sell_status = await _fetch_ownership_snapshot(api, cid)
    if not directors and pending_sell_shares <= 0:
        raise ValueError(f"**{cname}** 查無股東持股名單。")

    name_map = dict(user_names or {})
    missing_uids = [
        str(d.get("userId") or "")
        for d in directors[:8]
        if d.get("userId") and str(d.get("userId")) not in name_map and not str(d.get("userId")).startswith("!")
    ]
    if missing_uids:
        infos = await asyncio.gather(*(api.get_user_info_http(u) for u in missing_uids), return_exceptions=True)
        for u, info in zip(missing_uids, infos):
            if isinstance(info, dict) and info.get("name"):
                name_map[u] = str(info["name"])

    holders: list[tuple[str, int]] = []
    for d in directors[:8]:
        uid = str(d.get("userId") or "")
        qty = int(d.get("stocks") or 0)
        if qty > 0:
            label = "系統帳號" if uid.startswith("!") else (name_map.get(uid) or uid[:8] or "未知股東")
            holders.append((label, qty))

    total_release = int(company.get("totalRelease") or 0)
    effective_total = max(total_release, sum(q for _, q in holders) + pending_sell_shares)
    png_bytes = await asyncio.to_thread(
        render_ownership_donut_chart,
        cname,
        holders,
        total_release=total_release,
        pending_sell_shares=pending_sell_shares,
    )
    filename = f"ownership_{cid}.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"🍩 {cname} — 股權集中度分佈",
        url=f"https://acgn-stock.com/company/detail/{cid}",
        color=discord.Color.purple(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    if sell_status == "unavailable":
        embed.set_footer(
            text=f"總釋股 {effective_total:,} 股 ｜ 掛賣資料暫不可用 ｜ 顯示前 {len(holders)} 大股東與其餘持股比例（即時估算，故障快取 8 秒）"
        )
    elif pending_sell_shares > 0 or sell_status == "partial":
        suffix = "（部分資料）" if sell_status == "partial" else ""
        embed.set_footer(
            text=f"總釋股 {effective_total:,} 股 ｜ 掛賣中 {pending_sell_shares:,} 股{suffix} ｜ 顯示前 {len(holders)} 大股東與其餘持股比例（即時估算，快取 30 秒）"
        )
    else:
        embed.set_footer(text=f"總釋股 {effective_total:,} 股 ｜ 顯示前 {len(holders)} 大股東與其餘持股比例（即時估算，快取 30 秒）")
    return embed, file


def render_vip_lv5_competition_chart(
    company_name: str,
    lv5_entries: list[tuple[str, float]],
    lv4_entries: list[tuple[str, float]],
    *,
    base_lv5_threshold: float | None = None,
) -> bytes:
    """將公司 VIP Lv.5 名單與 Lv.4 追兵分數渲染為橫向競爭線長條圖 PNG。"""
    lv5_sorted = sorted(
        [(str(n), float(s)) for n, s in (lv5_entries or []) if float(s) > 0],
        key=lambda x: x[1],
        reverse=True,
    )[:7]
    lv4_sorted = sorted(
        [(str(n), float(s)) for n, s in (lv4_entries or []) if float(s) > 0],
        key=lambda x: x[1],
        reverse=True,
    )[:5]

    combined: list[tuple[str, float, int]] = []
    for idx, (n, s) in enumerate(lv5_sorted, start=1):
        combined.append((f"[Lv.5 #{idx}] {_truncate_chart_label(n, 11)}", s, 5))
    for idx, (n, s) in enumerate(lv4_sorted, start=1):
        combined.append((f"[Lv.4 #{idx}] {_truncate_chart_label(n, 11)}", s, 4))

    if not combined:
        raise ValueError(f"**{company_name}** 目前尚無 Lv.5 或 Lv.4 VIP 資料。")

    with _MPL_LOCK:
        _configure_cjk_font()
        labels = [x[0] for x in combined]
        scores = [x[1] for x in combined]
        colors = [_MA5_COLOR if x[2] == 5 else _LINE_COLOR for x in combined]

        fig_h = max(4.2, 1.35 + 0.42 * len(combined))
        fig, ax = plt.subplots(figsize=(9.6, fig_h), dpi=140)
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax)
            ax.grid(True, axis="x", color=_GRID_COLOR, linestyle="--", linewidth=0.7, alpha=0.8)
            ax.grid(False, axis="y")

            ys = list(range(len(combined)))
            bars = ax.barh(ys, scores, color=colors, height=0.60, zorder=3)
            ax.invert_yaxis()
            ax.set_yticks(ys)
            ax.set_yticklabels(labels, color=_TEXT_PRIMARY, fontsize=9.2)

            cut_line: float | None = None
            cut_label = ""
            if len(lv5_sorted) >= 7:
                cut_line = lv5_sorted[6][1]
                cut_label = f"Lv.5 第 7 名競爭線 ({cut_line:,.1f})"
            elif base_lv5_threshold is not None and base_lv5_threshold > 0:
                cut_line = float(base_lv5_threshold)
                cut_label = f"Lv.5 基礎門檻 ({cut_line:,.1f})"

            max_x = max(scores + ([cut_line] if cut_line else [1.0]))
            ax.set_xlim(0.0, max_x * 1.24)

            if cut_line is not None:
                ax.axvline(cut_line, color=_UP_COLOR, linestyle="--", linewidth=1.6, label=cut_label, zorder=4)
                ax.legend(loc="lower right", frameon=False, labelcolor=_UP_COLOR, fontsize=9.0)

            offset = max_x * 0.015
            for bar, sc in zip(bars, scores):
                ax.text(
                    bar.get_width() + offset,
                    bar.get_y() + bar.get_height() / 2.0,
                    f"{sc:,.1f}",
                    va="center",
                    ha="left",
                    color=_TEXT_PRIMARY,
                    fontsize=8.8,
                    fontweight="bold",
                )

            ax.set_xlabel("VIP 分數", color=_TEXT_MUTED, fontsize=9.2)
            ax.set_title(
                f"{company_name}｜VIP Lv.5 競爭線（含 Lv.4 追兵）",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
                loc="left",
                pad=26,
            )
            ax.text(
                0.0,
                1.02,
                f"Lv.5 人數 {len(lv5_sorted)}/7  |  顯示前 {len(lv4_sorted)} 名 Lv.4 追兵  |  黃色=Lv.5、藍色=Lv.4",
                transform=ax.transAxes,
                color=_TEXT_MUTED,
                fontsize=9.0,
                va="bottom",
                ha="left",
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)

async def build_vip_lv5_competition_message(
    api: Any,
    company: dict[str, Any],
    *,
    user_names: dict[str, str] | None = None,
) -> tuple[discord.Embed, discord.File]:
    """抓取公司 Lv.5 與 Lv.4 VIP 名單並繪製競爭線長條圖，回傳 (Embed, File)。"""
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    lv5_rows, lv4_rows = await asyncio.gather(
        api.get_all_company_vips_by_level(cid, 5),
        api.get_all_company_vips_by_level(cid, 4),
    )
    lv5_top = sorted(lv5_rows or [], key=lambda r: float(r.get("score") or 0), reverse=True)[:7]
    lv4_top = sorted(lv4_rows or [], key=lambda r: float(r.get("score") or 0), reverse=True)[:5]
    if not lv5_top and not lv4_top:
        raise ValueError(f"**{cname}** 目前尚無 Lv.5 或 Lv.4 VIP 名單。")

    name_map = dict(user_names or {})
    missing_uids = list({
        str(r.get("userId") or "")
        for r in (lv5_top + lv4_top)
        if r.get("userId") and str(r.get("userId")) not in name_map and not str(r.get("userId")).startswith("!")
    })
    if missing_uids:
        infos = await asyncio.gather(*(api.get_user_info_http(u) for u in missing_uids), return_exceptions=True)
        for u, info in zip(missing_uids, infos):
            if isinstance(info, dict) and info.get("name"):
                name_map[u] = str(info["name"])

    def _to_pairs(rows: list[dict[str, Any]]) -> list[tuple[str, float]]:
        out = []
        for r in rows:
            uid = str(r.get("userId") or "")
            sc = float(r.get("score") or 0)
            if sc > 0:
                out.append((name_map.get(uid) or uid[:8] or "未知玩家", sc))
        return out

    capital = int(company.get("capital") or 0)
    base_lv5 = float(get_vip_thresholds(capital)[5]) if capital > 0 else None

    png_bytes = await asyncio.to_thread(
        render_vip_lv5_competition_chart,
        cname,
        _to_pairs(lv5_top),
        _to_pairs(lv4_top),
        base_lv5_threshold=base_lv5,
    )
    filename = f"vip_lv5_{cid}.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"👑 {cname} — VIP Lv.5 競爭線",
        url=f"https://acgn-stock.com/company/detail/{cid}",
        color=discord.Color.gold(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=f"目前 Lv.5 共 {len(lv5_rows or [])} 人 ｜ Lv.4 共 {len(lv4_rows or [])} 人")
    return embed, file


def render_portfolio_allocation_chart(
    player_name: str,
    cash: float,
    holdings: list[tuple[str, float]],
) -> bytes:
    """將玩家現金與各公司持股參考市值渲染為資產配置甜甜圈圖 PNG。"""
    clean_h = sorted(
        [(str(n), float(v)) for n, v in (holdings or []) if float(v) > 0],
        key=lambda x: x[1],
        reverse=True,
    )
    cash_v = max(0.0, float(cash or 0))
    if cash_v <= 0 and not clean_h:
        raise ValueError(f"玩家「{player_name}」查無可繪製的現金或持股資產。")

    slices: list[tuple[str, float, str | None]] = []
    if cash_v > 0:
        slices.append(("現金餘額", cash_v, _DOWN_COLOR))

    top_h = clean_h[:7]
    for n, v in top_h:
        slices.append((n, v, None))
    others_v = sum(v for _, v in clean_h[7:])
    if others_v > 0:
        slices.append((f"其他 {len(clean_h) - 7} 檔持股", others_v, "#6D727E"))

    stock_total = sum(v for _, v in clean_h)
    grand_total = cash_v + stock_total
    cash_pct = (cash_v / grand_total * 100.0) if grand_total > 0 else 0.0
    subtitle = f"現金 {_fmt_compact_money(cash_v)}（{cash_pct:.1f}%）  |  持股 {_fmt_compact_money(stock_total)}（{len(clean_h)} 檔）"
    return _render_donut_chart(
        f"{player_name}｜資產與持股配置",
        subtitle,
        slices,
        "估算總資產",
        _fmt_compact_money(grand_total),
        value_fmt="money",
    )


async def build_portfolio_allocation_message(
    api: Any,
    user_id: str,
    *,
    max_companies: int = 20,
) -> tuple[discord.Embed, discord.File]:
    """抓取玩家現金餘額與持股參考市值並繪製資產配置圖，回傳 (Embed, File)。"""
    account_doc, user_http, est = await asyncio.gather(
        api.get_account_info(user_id),
        api.get_user_info_http(user_id),
        api.estimate_portfolio_dividends(user_id, max_companies=max_companies, include_vip_dilution=False),
    )
    profile = (account_doc or {}).get("profile") or {}
    player_name = str(profile.get("name") or (user_http or {}).get("name") or user_id[:8] or "未知玩家")
    cash = float(profile.get("money") or 0)
    holdings = [
        (str(it.get("companyName") or it.get("companyId") or "未知"), float(it.get("stockValue") or 0))
        for it in (est.get("items") or [])
        if float(it.get("stockValue") or 0) > 0
    ]

    png_bytes = await asyncio.to_thread(
        render_portfolio_allocation_chart,
        player_name,
        cash,
        holdings,
    )
    filename = f"portfolio_alloc_{user_id}.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"🍩 {player_name} — 資產與持股配置圖",
        url=f"https://acgn-stock.com/accountInfo/{user_id}",
        color=discord.Color.green(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=f"統計前 {len(holdings)} 檔持股參考市值與現金餘額（不含未結算掛單）")
    return embed, file


def render_dividend_contribution_chart(
    player_name: str,
    items: list[dict[str, Any]],
) -> bytes:
    """將玩家本季各公司預估分紅（基礎分紅 + VIP 加權）渲染為堆疊橫向長條圖 PNG。"""
    clean = [
        it for it in (items or [])
        if isinstance(it, dict) and float(it.get("estDividend") or 0) > 0
    ]
    clean.sort(key=lambda x: float(x.get("estDividend") or 0), reverse=True)
    top = clean[:10]
    if not top:
        raise ValueError(f"玩家「{player_name}」目前尚無正數預估分紅可繪製。")

    with _MPL_LOCK:
        _configure_cjk_font()
        labels: list[str] = []
        base_vals: list[float] = []
        vip_vals: list[float] = []
        totals: list[float] = []

        for it in top:
            cname = _truncate_chart_label(str(it.get("companyName") or it.get("companyId") or "未知"), 12)
            lv = int(it.get("vipLevel") or 0)
            lv_tag = f" [Lv.{lv}]" if lv > 0 else ""
            est = float(it.get("estDividend") or 0)
            factor = max(1.0, float(it.get("vipFactor") or 1.0))
            base = est / factor
            bonus = max(0.0, est - base)
            labels.append(f"{cname}{lv_tag}")
            base_vals.append(base)
            vip_vals.append(bonus)
            totals.append(est)

        sum_total = sum(float(it.get("estDividend") or 0) for it in clean)
        sum_bonus = sum(vip_vals)

        fig_h = max(4.2, 1.35 + 0.44 * len(top))
        fig, ax = plt.subplots(figsize=(9.6, fig_h), dpi=140)
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax)
            ax.grid(True, axis="x", color=_GRID_COLOR, linestyle="--", linewidth=0.7, alpha=0.8)
            ax.grid(False, axis="y")

            ys = list(range(len(top)))
            ax.barh(ys, base_vals, color=_LINE_COLOR, height=0.60, label="基礎分紅", zorder=3)
            ax.barh(ys, vip_vals, left=base_vals, color=_MA5_COLOR, height=0.60, label="VIP 加權紅利", zorder=3)
            ax.invert_yaxis()
            ax.set_yticks(ys)
            ax.set_yticklabels(labels, color=_TEXT_PRIMARY, fontsize=9.2)

            max_v = max(totals) if totals else 1.0
            ax.set_xlim(0.0, max_v * 1.24)
            ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: _fmt_compact_money(v)))
            ax.legend(loc="lower right", frameon=False, labelcolor=_TEXT_PRIMARY, fontsize=9.0)

            offset = max_v * 0.015
            for y, tot in zip(ys, totals):
                ax.text(
                    tot + offset,
                    y,
                    _fmt_compact_money(tot),
                    va="center",
                    ha="left",
                    color=_TEXT_PRIMARY,
                    fontsize=8.8,
                    fontweight="bold",
                )

            ax.set_title(
                f"{player_name}｜本季預估分紅貢獻排行（Top {len(top)}）",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
                loc="left",
                pad=26,
            )
            ax.text(
                0.0,
                1.02,
                f"預估總分紅 {_fmt_compact_money(sum_total)}  |  前 {len(top)} 檔 VIP 加權貢獻 {_fmt_compact_money(sum_bonus)}",
                transform=ax.transAxes,
                color=_TEXT_MUTED,
                fontsize=9.0,
                va="bottom",
                ha="left",
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)

async def build_dividend_contribution_message(
    api: Any,
    user_id: str,
    *,
    max_companies: int = 15,
    include_vip_dilution: bool = True,
) -> tuple[discord.Embed, discord.File]:
    """抓取玩家本季預估分紅明細並繪製堆疊排行圖，回傳 (Embed, File)。"""
    account_doc, user_http, est = await asyncio.gather(
        api.get_account_info(user_id),
        api.get_user_info_http(user_id),
        api.estimate_portfolio_dividends(
            user_id,
            max_companies=max_companies,
            include_vip_dilution=include_vip_dilution,
        ),
    )
    profile = (account_doc or {}).get("profile") or {}
    player_name = str(profile.get("name") or (user_http or {}).get("name") or user_id[:8] or "未知玩家")

    png_bytes = await asyncio.to_thread(
        render_dividend_contribution_chart,
        player_name,
        est.get("items") or [],
    )
    filename = f"dividends_rank_{user_id}.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"💰 {player_name} — 本季預估分紅貢獻排行",
        url=f"https://acgn-stock.com/accountInfo/{user_id}",
        color=discord.Color.gold(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(
        text=f"估算總分紅 {_fmt_compact_money(est.get('totalDividend') or 0)} ｜ 藍色=基礎分紅、黃色=VIP 加權"
    )
    return embed, file


def render_season_quota_chart(
    player_name: str,
    companies: list[dict[str, Any]],
    *,
    total_spent: int = 0,
    total_voucher: int = 0,
    total_money: int = 0,
) -> bytes:
    """將本商業季度各公司 10% 購買額度使用進度與消費券／現金分拆渲染為 PNG。"""
    clean = [
        c for c in (companies or [])
        if isinstance(c, dict) and (int(c.get("spent") or 0) > 0 or int(c.get("quota") or 0) > 0)
    ]
    clean.sort(key=lambda c: int(c.get("spent") or 0), reverse=True)
    top = clean[:10]
    if not top:
        raise ValueError(f"玩家「{player_name}」本商業季度尚無產品購買或額度紀錄。")

    with _MPL_LOCK:
        _configure_cjk_font()
        labels: list[str] = []
        voucher_vals: list[float] = []
        money_vals: list[float] = []
        rem_vals: list[float] = []
        annots: list[tuple[float, str]] = []

        for c in top:
            cname = _truncate_chart_label(str(c.get("companyName") or c.get("companyId") or "未知"), 12)
            spent = max(0, int(c.get("spent") or 0))
            v_sp = max(0, int(c.get("voucherSpent") or 0))
            m_sp = max(0, int(c.get("moneySpent") or 0))
            # 若紀錄未分拆消費券／現金，整筆歸入現金色塊以保總額正確
            if v_sp + m_sp == 0 and spent > 0:
                m_sp = spent
            quota = int(c.get("quota") or 0)
            rem = max(0, quota - spent) if quota > 0 else 0
            pct_txt = f"{(spent / quota * 100.0):.0f}%" if quota > 0 else "—"

            labels.append(cname)
            voucher_vals.append(float(v_sp))
            money_vals.append(float(m_sp))
            rem_vals.append(float(rem))
            bar_end = float(max(v_sp + m_sp + rem, spent))
            q_part = f" / {_fmt_compact_money(quota)} ({pct_txt})" if quota > 0 else ""
            annots.append((bar_end, f"{_fmt_compact_money(spent)}{q_part}"))

        fig_h = max(4.2, 1.4 + 0.44 * len(top))
        fig, ax = plt.subplots(figsize=(9.8, fig_h), dpi=140)
        try:
            fig.patch.set_facecolor(_BG_OUTER)
            _apply_dark_style(ax)
            ax.grid(True, axis="x", color=_GRID_COLOR, linestyle="--", linewidth=0.7, alpha=0.8)
            ax.grid(False, axis="y")

            ys = list(range(len(top)))
            left_m = voucher_vals
            left_r = [v + m for v, m in zip(voucher_vals, money_vals)]

            ax.barh(ys, voucher_vals, color=_MA5_COLOR, height=0.58, label="消費券已購", zorder=3)
            ax.barh(ys, money_vals, left=left_m, color=_MA10_COLOR, height=0.58, label="現金已購", zorder=3)
            ax.barh(ys, rem_vals, left=left_r, color="#3E4149", height=0.58, label="剩餘 10% 額度", zorder=2)
            ax.invert_yaxis()
            ax.set_yticks(ys)
            ax.set_yticklabels(labels, color=_TEXT_PRIMARY, fontsize=9.2)

            max_x = max([x for x, _ in annots] + [1.0])
            ax.set_xlim(0.0, max_x * 1.34)
            ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: _fmt_compact_money(v)))
            ax.legend(loc="lower right", ncol=3, frameon=False, labelcolor=_TEXT_PRIMARY, fontsize=8.8)

            offset = max_x * 0.015
            for y, (bar_end, txt) in zip(ys, annots):
                ax.text(
                    bar_end + offset,
                    y,
                    txt,
                    va="center",
                    ha="left",
                    color=_TEXT_PRIMARY,
                    fontsize=8.5,
                )

            ax.set_title(
                f"{player_name}｜本季消費與 10% 額度分佈",
                color=_TEXT_PRIMARY,
                fontsize=13,
                fontweight="bold",
                loc="left",
                pad=26,
            )
            ax.text(
                0.0,
                1.02,
                (
                    f"本季累計消費 {_fmt_compact_money(total_spent)}  |  "
                    f"消費券 {_fmt_compact_money(total_voucher)}  |  現金 {_fmt_compact_money(total_money)}"
                ),
                transform=ax.transAxes,
                color=_TEXT_MUTED,
                fontsize=9.0,
                va="bottom",
                ha="left",
            )

            fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
            buf = io.BytesIO()
            fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
            return buf.getvalue()
        finally:
            plt.close(fig)

async def build_season_quota_message(
    plan_context: dict[str, Any],
) -> tuple[discord.Embed, discord.File]:
    """直接由 /vip_plan 的 plan_context 繪製單季消費與 10% 額度分佈圖，回傳 (Embed, File)。"""
    uid = str(plan_context.get("userId") or "")
    player_name = str(plan_context.get("playerName") or uid[:8] or "未知玩家")
    sp = plan_context.get("seasonPurchases") or {}
    companies = list(sp.get("companies") or [])
    if not companies:
        # 若本季尚未購買，退而顯示 VIP／持股公司的 10% 剩餘額度
        for e in (plan_context.get("entries") or [])[:10]:
            cap = int(e.get("capital") or 0)
            quota = int((cap * 0.1) + 0.999999) if cap > 0 else 0
            spent = int(e.get("curSpent") or 0)
            if quota > 0 or spent > 0:
                companies.append(
                    {
                        "companyId": e.get("companyId"),
                        "companyName": e.get("companyName"),
                        "spent": spent,
                        "voucherSpent": int(e.get("voucherSpent") or 0),
                        "moneySpent": int(e.get("moneySpent") or 0),
                        "quota": quota,
                        "remQuota": max(0, quota - spent),
                    }
                )

    png_bytes = await asyncio.to_thread(
        render_season_quota_chart,
        player_name,
        companies,
        total_spent=int(sp.get("totalSpent") or 0),
        total_voucher=int(sp.get("totalVoucherCost") or 0),
        total_money=int(sp.get("totalMoneyCost") or 0),
    )
    filename = f"season_quota_{uid or 'me'}.png"
    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"🧾 {player_name} — 單季消費與 10% 額度分佈",
        url=f"https://acgn-stock.com/accountInfo/{uid}" if uid else "https://acgn-stock.com",
        color=discord.Color.orange(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text="黃色=消費券、藍色=現金、深灰=剩餘 10% 單季購買額度")
    return embed, file
