from __future__ import annotations

import asyncio
import io
from datetime import datetime, timedelta, timezone
from typing import Any

import discord
import matplotlib

matplotlib.use("Agg")

from matplotlib import font_manager
from matplotlib import pyplot as plt
from matplotlib.patches import Rectangle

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
}

_FONT_CONFIGURED = False


def _configure_cjk_font() -> None:
    """自動偵測系統內建 CJK 字型，確保中文公司名稱與標題正常顯示。"""
    global _FONT_CONFIGURED
    if _FONT_CONFIGURED:
        return
    preferred = (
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
        "DejaVu Sans",
    )
    available = {f.name for f in font_manager.fontManager.ttflist}
    chosen = [name for name in preferred if name in available]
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
    """將股價時間序列渲染為 Discord 深色主題 PNG 走勢圖。"""
    valid = [
        (int(p["time_ms"]), float(p["price"]))
        for p in (points or [])
        if isinstance(p, dict) and p.get("time_ms") is not None and p.get("price") is not None
    ]
    if not valid:
        raise ValueError("查無區間股價資料")
    valid.sort(key=lambda x: x[0])

    _configure_cjk_font()
    xs = list(range(len(valid)))
    times = [p[0] for p in valid]
    prices = [p[1] for p in valid]

    first_p = prices[0]
    cur_p = float(last_price) if last_price is not None else prices[-1]
    hi_p = max(prices)
    lo_p = min(prices)
    pct = ((cur_p - first_p) / first_p * 100.0) if first_p > 0 else 0.0
    delta_sign = "+" if pct >= 0 else ""
    line_col = _UP_COLOR if cur_p > first_p else (_DOWN_COLOR if cur_p < first_p else _LINE_COLOR)

    fig, ax = plt.subplots(figsize=(9.2, 4.8), dpi=140)
    try:
        fig.patch.set_facecolor(_BG_OUTER)
        _apply_dark_style(ax)

        if len(xs) == 1:
            ax.plot(xs, prices, marker="o", color=line_col, linewidth=2.2, markersize=6)
        else:
            ax.plot(xs, prices, color=line_col, linewidth=2.2, zorder=3)
            y_floor = min(prices) - max(1.0, (hi_p - lo_p) * 0.08)
            ax.fill_between(xs, prices, y_floor, color=line_col, alpha=0.14, zorder=2)
            ax.scatter([xs[-1]], [prices[-1]], color=line_col, s=36, zorder=4)

        if list_price is not None and float(list_price) > 0:
            lp = float(list_price)
            ax.axhline(lp, color=_REF_LINE_COLOR, linestyle=":", linewidth=1.2, alpha=0.85, label=f"掛牌價 {_fmt_price(lp)}")
            ax.legend(loc="upper left", frameon=False, labelcolor=_TEXT_MUTED, fontsize=8.5)

        pad = max(1.0, (hi_p - lo_p) * 0.12)
        ax.set_ylim(max(0.0, lo_p - pad), hi_p + pad)

        multi_day = hours >= 48 or (times[-1] - times[0]) >= 36 * 3600_000
        tick_count = min(6, len(xs))
        if tick_count == 1:
            tick_idx = [0]
        else:
            step = (len(xs) - 1) / (tick_count - 1)
            tick_idx = sorted({int(round(i * step)) for i in range(tick_count)})
        ax.set_xticks(tick_idx)
        ax.set_xticklabels([_fmt_dt(times[i], multi_day=multi_day) for i in tick_idx])
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"${v:,.0f}"))

        ax.set_title(
            f"{company_name}｜股價走勢（{timeframe_label}）",
            color=_TEXT_PRIMARY,
            fontsize=13,
            fontweight="bold",
            loc="left",
            pad=22,
        )
        fig.text(
            0.095,
            0.905,
            f"最新 {_fmt_price(cur_p)}（{delta_sign}{pct:.2f}%）  |  高 {_fmt_price(hi_p)}  |  低 {_fmt_price(lo_p)}  |  筆數 {len(valid)}",
            color=_TEXT_MUTED,
            fontsize=9.2,
        )

        fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.90))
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
) -> bytes:
    """將 OHLC K 線資料渲染為 Discord 深色主題 PNG K 線圖（含 MA5 / MA10）。"""
    valid = [
        {
            "time_ms": int(b["time_ms"]),
            "open": float(b["open"]),
            "high": float(b["high"]),
            "low": float(b["low"]),
            "close": float(b["close"]),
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

    _configure_cjk_font()
    xs = list(range(len(valid)))
    times = [b["time_ms"] for b in valid]
    opens = [b["open"] for b in valid]
    highs = [b["high"] for b in valid]
    lows = [b["low"] for b in valid]
    closes = [b["close"] for b in valid]

    hi_p = max(highs)
    lo_p = min(lows)
    last_bar = valid[-1]
    pct = ((last_bar["close"] - opens[0]) / opens[0] * 100.0) if opens[0] > 0 else 0.0
    delta_sign = "+" if pct >= 0 else ""

    fig, ax = plt.subplots(figsize=(9.4, 5.0), dpi=140)
    try:
        fig.patch.set_facecolor(_BG_OUTER)
        _apply_dark_style(ax)

        width = 0.58
        min_body = max(0.25, (hi_p - lo_p) * 0.008)
        for i, b in enumerate(valid):
            is_up = b["close"] >= b["open"]
            col = _UP_COLOR if is_up else _DOWN_COLOR
            ax.vlines(i, b["low"], b["high"], color=col, linewidth=1.2, zorder=2)
            body_lo = min(b["open"], b["close"])
            body_h = abs(b["close"] - b["open"])
            if body_h < min_body:
                body_h = min_body
            rect = Rectangle(
                (i - width / 2, body_lo),
                width,
                body_h,
                facecolor=col,
                edgecolor=col,
                linewidth=0.8,
                zorder=3,
            )
            ax.add_patch(rect)

        has_legend = False
        if len(closes) >= 5:
            ma5 = [sum(closes[i - 4 : i + 1]) / 5.0 for i in range(4, len(closes))]
            ax.plot(xs[4:], ma5, color=_MA5_COLOR, linewidth=1.3, label="MA5", zorder=4)
            has_legend = True
        if len(closes) >= 10:
            ma10 = [sum(closes[i - 9 : i + 1]) / 10.0 for i in range(9, len(closes))]
            ax.plot(xs[9:], ma10, color=_MA10_COLOR, linewidth=1.3, label="MA10", zorder=4)
            has_legend = True
        if list_price is not None and float(list_price) > 0:
            lp = float(list_price)
            ax.axhline(lp, color=_REF_LINE_COLOR, linestyle=":", linewidth=1.1, alpha=0.8, label=f"掛牌價 {_fmt_price(lp)}")
            has_legend = True
        if has_legend:
            ax.legend(loc="upper left", ncol=3, frameon=False, labelcolor=_TEXT_MUTED, fontsize=8.5)

        ax.set_xlim(-0.8, max(0.8, len(valid) - 0.2))
        pad = max(1.0, (hi_p - lo_p) * 0.12)
        ax.set_ylim(max(0.0, lo_p - pad), hi_p + pad)

        multi_day = (times[-1] - times[0]) >= 36 * 3600_000
        tick_count = min(6, len(xs))
        if tick_count == 1:
            tick_idx = [0]
        else:
            step = (len(xs) - 1) / (tick_count - 1)
            tick_idx = sorted({int(round(i * step)) for i in range(tick_count)})
        ax.set_xticks(tick_idx)
        ax.set_xticklabels([_fmt_dt(times[i], multi_day=multi_day) for i in tick_idx])
        ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, _: f"${v:,.0f}"))

        ax.set_title(
            f"{company_name}｜K 線圖（{candle_label}）",
            color=_TEXT_PRIMARY,
            fontsize=13,
            fontweight="bold",
            loc="left",
            pad=22,
        )
        fig.text(
            0.095,
            0.905,
            (
                f"開 {_fmt_price(last_bar['open'])}  高 {_fmt_price(last_bar['high'])}  "
                f"低 {_fmt_price(last_bar['low'])}  收 {_fmt_price(last_bar['close'])}（{delta_sign}{pct:.2f}%）"
            ),
            color=_TEXT_MUTED,
            fontsize=9.2,
        )

        fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.90))
        buf = io.BytesIO()
        fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
        return buf.getvalue()
    finally:
        plt.close(fig)


async def build_company_chart_message(
    api: Any,
    company: dict[str, Any],
    *,
    chart_type: str = "line",
    timeframe: str = "24h",
    use_cache: bool = True,
) -> tuple[discord.Embed, discord.File]:
    """抓取指定公司的走勢／K 線資料並於背景執行緒渲染 PNG，回傳 (Embed, File)。"""
    cid = str(company.get("_id") or "")
    cname = str(company.get("companyName") or cid)
    preset = CHART_TIMEFRAME_PRESETS.get(timeframe, CHART_TIMEFRAME_PRESETS["24h"])
    last_price = company.get("lastPrice")
    list_price = company.get("listPrice")

    if chart_type == "candlestick":
        bars = await api.get_company_candlesticks(
            cid,
            unit_time_sec=int(preset["unit_time_sec"]),
            count=int(preset["count"]),
            use_cache=use_cache,
        )
        if not bars:
            raise ValueError(f"**{cname}** 在 {preset['candle_label']} 區間暫無 K 線資料。")
        png_bytes = await asyncio.to_thread(
            render_candlestick_chart,
            cname,
            bars,
            candle_label=str(preset["candle_label"]),
            list_price=list_price,
        )
        mode_title = f"K 線圖（{preset['candle_label']}）"
        filename = f"chart_{cid}_candle_{timeframe}.png"
    else:
        points = await api.get_company_price_history(
            cid,
            hours=int(preset["hours"]),
            use_cache=use_cache,
        )
        if not points:
            raise ValueError(f"**{cname}** 在最近 {preset['label']} 暫無成交股價紀錄。")
        png_bytes = await asyncio.to_thread(
            render_price_line_chart,
            cname,
            points,
            last_price=last_price,
            list_price=list_price,
            timeframe_label=str(preset["label"]),
            hours=int(preset["hours"]),
        )
        mode_title = f"股價走勢圖（{preset['label']}）"
        filename = f"chart_{cid}_line_{timeframe}.png"

    file = discord.File(io.BytesIO(png_bytes), filename=filename)
    embed = discord.Embed(
        title=f"📈 {cname} — {mode_title}",
        url=f"https://acgn-stock.com/company/detail/{cid}",
        color=discord.Color.blurple(),
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=f"最後價格 {_fmt_price(last_price or 0)} ｜ 掛牌參考價 {_fmt_price(list_price or 0)}")
    return embed, file
