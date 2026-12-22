"""原生股價走勢圖／K 線圖渲染、DDP method RPC 與互動面板單元測試。"""

from __future__ import annotations

import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tests.test_reliability import _install_minimal_stubs

_install_minimal_stubs()

import discord  # noqa: E402

import acgnbot.company_views as company_views_mod  # noqa: E402
from acgnbot.charts import (
    CHART_TIMEFRAME_PRESETS,
    build_company_chart_message,
    build_dividend_contribution_message,
    build_museum_company_trend_message,
    build_museum_player_trend_message,
    build_orderbook_depth_message,
    build_ownership_donut_message,
    build_portfolio_allocation_message,
    build_season_quota_message,
    build_season_report_chart_message,
    build_vip_lv5_competition_message,
    render_candlestick_chart,
    render_dividend_contribution_chart,
    render_museum_company_trend_chart,
    render_museum_player_trend_chart,
    render_orderbook_depth_chart,
    render_ownership_donut_chart,
    render_portfolio_allocation_chart,
    render_price_line_chart,
    render_season_quota_chart,
    render_season_report_bar_chart,
    render_vip_lv5_competition_chart,
)
from acgnbot.company_views import CompanyChartView
import acgnbot.charts as charts_mod  # noqa: E402
from ddp_client import ACGNStockClient, get_vip_thresholds


class _FakeWebSocket:
    """模擬短連線 Meteor DDP method RPC 對話。"""

    def __init__(self, result_payload=None, error_payload=None):
        self.sent: list[dict] = []
        self._result_payload = result_payload
        self._error_payload = error_payload
        self._step = 0
        self._method_id = ""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def send(self, raw: str) -> None:
        msg = json.loads(raw)
        self.sent.append(msg)
        if msg.get("msg") == "method":
            self._method_id = str(msg.get("id") or "")

    async def recv(self) -> str:
        self._step += 1
        if self._step == 1:
            return json.dumps({"msg": "ping", "id": "p1"})
        if self._step == 2:
            return json.dumps({"msg": "connected", "session": "s1"})
        if self._step == 3:
            if self._error_payload is not None:
                return json.dumps(
                    {
                        "msg": "result",
                        "id": self._method_id,
                        "error": self._error_payload,
                    }
                )
            return json.dumps(
                {
                    "msg": "result",
                    "id": self._method_id,
                    "result": self._result_payload,
                }
            )
        raise AssertionError("Unexpected extra recv() call")


class TestChartRendering(unittest.TestCase):
    """驗證走勢圖與 K 線圖 PNG 輸出與邊界防禦。"""

    def test_render_price_line_chart_produces_valid_png(self):
        base_ms = 1_765_000_000_000
        points = [
            {"time_ms": base_ms + i * 3600_000, "price": 100 + i * 5}
            for i in range(12)
        ]
        png = render_price_line_chart(
            "測試公司股份有限公司",
            points,
            last_price=155,
            list_price=110,
            timeframe_label="24 小時",
            hours=24,
        )
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 5_000)

    def test_render_price_line_chart_single_point_and_multiday(self):
        png = render_price_line_chart(
            "單點公司",
            [{"time_ms": 1_765_000_000_000, "price": 250}],
            last_price=250,
            list_price=200,
            timeframe_label="7 天",
            hours=168,
        )
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_render_price_line_chart_empty_raises(self):
        with self.assertRaises(ValueError):
            render_price_line_chart("空資料公司", [])

    def test_render_price_line_chart_uses_steps_post_and_sparse_markers(self):
        from matplotlib.axes import Axes

        base_ms = 1_765_000_000_000
        sparse_pts = [
            {"time_ms": base_ms + i * 86_400_000, "price": 50 + i * 5}
            for i in range(6)
        ]
        dense_pts = [
            {"time_ms": base_ms + i * 3600_000, "price": 100 + (i % 7)}
            for i in range(30)
        ]

        recorded_plot_kwargs: list[dict] = []
        recorded_fill_kwargs: list[dict] = []
        scatter_counts: list[int] = []

        orig_plot = Axes.plot
        orig_fill = Axes.fill_between
        orig_scatter = Axes.scatter

        def _spy_plot(ax_self, *args, **kwargs):
            recorded_plot_kwargs.append(dict(kwargs))
            return orig_plot(ax_self, *args, **kwargs)

        def _spy_fill(ax_self, *args, **kwargs):
            recorded_fill_kwargs.append(dict(kwargs))
            return orig_fill(ax_self, *args, **kwargs)

        def _spy_scatter(ax_self, *args, **kwargs):
            scatter_counts.append(len(args[0]) if args else 0)
            return orig_scatter(ax_self, *args, **kwargs)

        with (
            patch.object(Axes, "plot", _spy_plot),
            patch.object(Axes, "fill_between", _spy_fill),
            patch.object(Axes, "scatter", _spy_scatter),
        ):
            # 1) 稀疏資料（6 筆 <= 25）：steps-post + 填色 step='post' + 5 個歷史小圓點與 1 個最新圓點
            png_sparse = render_price_line_chart(
                "冷門股", sparse_pts, last_price=75, list_price=60, timeframe_label="7 天", hours=168
            )
            self.assertTrue(png_sparse.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(recorded_plot_kwargs[-1].get("drawstyle"), "steps-post")
            self.assertEqual(recorded_fill_kwargs[-1].get("step"), "post")
            self.assertEqual(scatter_counts, [5, 1])

            # 2) 密集資料（30 筆 > 25）：維持 steps-post，僅保留最新 1 個圓點
            scatter_counts.clear()
            png_dense = render_price_line_chart(
                "熱門股", dense_pts, last_price=105, list_price=100, timeframe_label="24 小時", hours=24
            )
            self.assertTrue(png_dense.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(recorded_plot_kwargs[-1].get("drawstyle"), "steps-post")
            self.assertEqual(recorded_fill_kwargs[-1].get("step"), "post")
            self.assertEqual(scatter_counts, [1])

    def test_render_candlestick_chart_with_ma_and_list_price(self):
        base_ms = 1_765_000_000_000
        bars = []
        price = 100.0
        for i in range(15):
            o = price
            c = price + (6.0 if i % 2 == 0 else -4.0)
            h = max(o, c) + 3.0
            l = min(o, c) - 2.0
            bars.append(
                {
                    "time_ms": base_ms + i * 3600_000,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                }
            )
            price = c

        png = render_candlestick_chart(
            "K線測試公司",
            bars,
            candle_label="1小時K",
            list_price=105,
        )
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 5_000)

    def test_render_candlestick_chart_empty_raises(self):
        with self.assertRaises(ValueError):
            render_candlestick_chart("空K線公司", [{"time_ms": 123, "open": 1}])


class TestDDPChartRPC(unittest.IsolatedAsyncioTestCase):
    """驗證 DDP method RPC、EJSON／秒級時間戳解析、快取與限流回呼。"""

    async def test_ddp_call_success_and_pong(self):
        client = ACGNStockClient(timeout=5.0)
        fake_ws = _FakeWebSocket(result_payload=[{"ok": True}])
        with patch("ddp_client.websockets.connect", return_value=fake_ws):
            res = await client._ddp_call("queryStocksPrice", ["cid_1", {"begin": 1000}])

        self.assertEqual(res, [{"ok": True}])
        msgs = [m.get("msg") for m in fake_ws.sent]
        self.assertIn("connect", msgs)
        self.assertIn("pong", msgs)
        self.assertIn("method", msgs)

    async def test_ddp_call_rate_limit_notifies_callback(self):
        client = ACGNStockClient(timeout=5.0)
        cb = AsyncMock()
        client.on_rate_limited = cb
        fake_ws = _FakeWebSocket(
            error_payload={"error": "too-many-requests", "reason": "Too many requests"}
        )
        with patch("ddp_client.websockets.connect", return_value=fake_ws):
            with self.assertRaises(RuntimeError):
                await client._ddp_call("queryStocksPrice", ["cid_1", {"begin": 1000}])
        await asyncio.sleep(0)
        cb.assert_awaited_once()
        self.assertEqual(cb.await_args.args[0], "ddp_call")
        self.assertEqual(cb.await_args.args[1], "queryStocksPrice")

    async def test_get_company_price_history_parsing_sorting_and_cache(self):
        client = ACGNStockClient(timeout=5.0)
        mock_call = AsyncMock(
            return_value=[
                {"x": 1_765_003_600_000, "y": 120},  # 正式服 Meteor queryStocksPrice 格式
                {"createdAt": 1_765_000_000, "price": 100},  # Unix 秒自動轉毫秒
                {"time": {"$date": 1_765_007_200_000}, "price": 135},
                {"time": None, "price": 999},  # 無效資料忽略
            ]
        )
        client._ddp_call = mock_call  # type: ignore[method-assign]

        pts1 = await client.get_company_price_history("cid_abc", hours=24, use_cache=True)
        pts2 = await client.get_company_price_history("cid_abc", hours=24, use_cache=True)

        self.assertEqual(mock_call.await_count, 1)
        self.assertEqual(
            pts1,
            [
                {"time_ms": 1_765_000_000_000, "price": 100.0},
                {"time_ms": 1_765_003_600_000, "price": 120.0},
                {"time_ms": 1_765_007_200_000, "price": 135.0},
            ],
        )
        self.assertEqual(pts1, pts2)
        self.assertIsNot(pts1, pts2)

    async def test_get_company_candlesticks_slicing_and_cache(self):
        client = ACGNStockClient(timeout=5.0)
        raw_bars = [
            {
                "time": {"$date": 1_765_000_000_000 + i * 3600_000},
                "open": 100 + i,
                "high": 105 + i,
                "low": 95 + i,
                "close": 102 + i,
            }
            for i in range(10)
        ]
        # 故意倒序，驗證自動排序並截取最新 count 筆
        mock_call = AsyncMock(return_value=list(reversed(raw_bars)))
        client._ddp_call = mock_call  # type: ignore[method-assign]

        bars = await client.get_company_candlesticks(
            "cid_k", unit_time_sec=3600, count=4, use_cache=True
        )
        self.assertEqual(len(bars), 4)
        self.assertEqual(bars[0]["open"], 106.0)
        self.assertEqual(bars[-1]["open"], 109.0)
        # 確認正式服 Meteor 規格：unitTime 為毫秒且包含 count
        call_method, call_params = mock_call.await_args.args
        self.assertEqual(call_method, "queryStocksCandlestick")
        self.assertEqual(call_params[0], "cid_k")
        self.assertEqual(call_params[1]["unitTime"], 3600 * 1000)
        self.assertEqual(call_params[1]["count"], 4)
        self.assertIsInstance(call_params[1]["lastTime"], int)

        # 再查一次命中快取
        bars2 = await client.get_company_candlesticks(
            "cid_k", unit_time_sec=3600, count=4, use_cache=True
        )
        self.assertEqual(mock_call.await_count, 1)
        self.assertEqual(bars, bars2)


class TestCompanyChartViewAndMessage(unittest.IsolatedAsyncioTestCase):
    """驗證 build_company_chart_message 與 CompanyChartView 互動切換與權限保護。"""

    async def test_build_company_chart_message_line_and_candlestick(self):
        api = SimpleNamespace(
            get_company_price_history=AsyncMock(
                return_value=[
                    {"time_ms": 1_765_000_000_000, "price": 100.0},
                    {"time_ms": 1_765_003_600_000, "price": 110.0},
                ]
            ),
            get_company_candlesticks=AsyncMock(
                return_value=[
                    {
                        "time_ms": 1_765_000_000_000,
                        "open": 100.0,
                        "high": 115.0,
                        "low": 95.0,
                        "close": 110.0,
                    }
                ]
            ),
        )
        comp = {
            "_id": "comp_01",
            "companyName": "幻夢科技",
            "lastPrice": 110,
            "listPrice": 100,
        }

        emb_line, file_line = await build_company_chart_message(
            api, comp, chart_type="line", timeframe="24h"
        )
        self.assertIsInstance(emb_line, discord.Embed)
        self.assertIsInstance(file_line, discord.File)
        self.assertEqual(file_line.filename, "chart_comp_01_line_24h.png")
        self.assertEqual(emb_line.image.url, "attachment://chart_comp_01_line_24h.png")
        file_line.close()

        emb_k, file_k = await build_company_chart_message(
            api, comp, chart_type="candlestick", timeframe="7d", use_cache=False
        )
        self.assertEqual(file_k.filename, "chart_comp_01_candle_7d.png")
        self.assertEqual(emb_k.image.url, "attachment://chart_comp_01_candle_7d.png")
        api.get_company_candlesticks.assert_awaited_once_with(
            "comp_01",
            unit_time_sec=CHART_TIMEFRAME_PRESETS["7d"]["unit_time_sec"],
            count=CHART_TIMEFRAME_PRESETS["7d"]["count"],
            use_cache=False,
        )
        file_k.close()

    async def test_chart_view_rejects_other_user_and_handles_refresh(self):
        fake_api = SimpleNamespace(
            get_company_detail=AsyncMock(
                return_value={
                    "_id": "comp_02",
                    "companyName": "星辰株式會社",
                    "lastPrice": 200,
                    "listPrice": 180,
                }
            ),
            get_company_price_history=AsyncMock(
                return_value=[
                    {"time_ms": 1_765_000_000_000, "price": 190.0},
                    {"time_ms": 1_765_003_600_000, "price": 200.0},
                ]
            ),
            get_company_candlesticks=AsyncMock(return_value=[]),
        )
        fake_bot = SimpleNamespace(api=fake_api)

        with patch.object(company_views_mod, "bot", fake_bot):
            view = CompanyChartView(
                company_id="comp_02",
                requester_id=1001,
                chart_type="line",
                timeframe="24h",
            )
            # 找到重新整理按鈕
            refresh_btn = next(
                item
                for item in view.children
                if isinstance(item, discord.ui.Button) and "重新整理" in (item.label or "")
            )

            # 1) 非原查詢者被 ephemeral 擋下
            other_inter = MagicMock()
            other_inter.user = SimpleNamespace(id=9999)
            other_inter.response = SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock())
            await refresh_btn.callback(other_inter)
            other_inter.response.send_message.assert_awaited_once()
            self.assertTrue(other_inter.response.send_message.await_args.kwargs.get("ephemeral"))

            # 2) 原查詢者點擊重新整理，繞過快取並更新 attachments
            owner_inter = MagicMock()
            owner_inter.user = SimpleNamespace(id=1001)
            owner_inter.response = SimpleNamespace(defer=AsyncMock())
            owner_inter.edit_original_response = AsyncMock()
            owner_inter.followup = SimpleNamespace(send=AsyncMock())
            await refresh_btn.callback(owner_inter)

            fake_api.get_company_detail.assert_awaited_once_with("comp_02", use_cache=False)
            fake_api.get_company_price_history.assert_awaited_once_with(
                "comp_02", hours=24, use_cache=False
            )
            owner_inter.edit_original_response.assert_awaited_once()
            attachments = owner_inter.edit_original_response.await_args.kwargs["attachments"]
            self.assertEqual(len(attachments), 1)
            self.assertIsInstance(attachments[0], discord.File)
            attachments[0].close()


class TestAnalyticsCharts(unittest.IsolatedAsyncioTestCase):
    """驗證季報 Top 10、跨賽季曲線、盤口深度、股權、VIP、資產、分紅與消費額度圖表。"""

    def test_render_season_report_bar_chart(self):
        entries = [(f"測試公司{i}", 1_000_000.0 * (11 - i)) for i in range(1, 11)]
        png = render_season_report_bar_chart("公司營利排行 Top 10", entries, subtitle="第 1 名：測試公司1")
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertGreater(len(png), 5_000)
        with self.assertRaises(ValueError):
            render_season_report_bar_chart("空榜", [])

    async def test_build_season_report_chart_message(self):
        season_doc = {"_id": "s_01"}
        report = {
            "profit": [{"companyId": "c1", "profit": 500_000}, {"companyId": "c2", "profit": 250_000}],
            "wealth": [{"userId": "u1", "money": 100_000, "stocksValue": 900_000}],
        }
        emb, f = await build_season_report_chart_message(
            season_doc, report, {"c1": "幻夢科技", "c2": "星辰演藝"}, {"u1": "大富翁A"}, tab="profit"
        )
        self.assertIn("公司營利排行", emb.title)
        self.assertEqual(f.filename, "season_report_s_01_profit_top10.png")
        f.close()

        emb_w, fw = await build_season_report_chart_message(
            season_doc, report, {}, {"u1": "大富翁A"}, tab="wealth"
        )
        self.assertIn("玩家財富排行", emb_w.title)
        fw.close()

        # 含 priceToEarn 時，營利排行應以益本比（%）作為長條長度以符合官方名次順序
        report_p2e = {
            "profit": [
                {"companyId": "c1", "profit": 361_012, "priceToEarn": 0.558},
                {"companyId": "c2", "profit": 796_268, "priceToEarn": 0.556},
            ]
        }
        captured_args: dict = {}
        orig_render = charts_mod.render_season_report_bar_chart

        def _spy_render(board_title, entries, **kwargs):
            captured_args["board_title"] = board_title
            captured_args["entries"] = entries
            captured_args["kwargs"] = kwargs
            return orig_render(board_title, entries, **kwargs)

        with patch.object(charts_mod, "render_season_report_bar_chart", side_effect=_spy_render):
            emb_p2e, fp2e = await build_season_report_chart_message(
                season_doc, report_p2e, {"c1": "春日野穹", "c2": "黑貓"}, {}, tab="profit"
            )
            fp2e.close()
        self.assertIn("依益本比", emb_p2e.title)
        self.assertTrue(captured_args["kwargs"]["is_percent"])
        self.assertGreater(captured_args["entries"][0][1], captured_args["entries"][1][1])
        self.assertIn("55.8%", captured_args["kwargs"]["value_labels"][0])
        self.assertIn("$361.0K", captured_args["kwargs"]["value_labels"][0])

    async def test_museum_company_and_player_trend_messages(self):
        rounds = [
            {"round": "round2", "num": 2, "title": "第 2 期"},
            {"round": "round1", "num": 1, "title": "第 1 期"},
        ]
        api = SimpleNamespace(
            get_museum_round_companies=AsyncMock(
                side_effect=lambda rkey, use_cache=True: (
                    [{"companyName": "星辰演藝", "lastPrice": 120, "totalValue": 120_000}]
                    if rkey == "round1"
                    else [{"companyName": "星辰演藝", "lastPrice": 280, "totalValue": 350_000}]
                )
            ),
            get_museum_round_wealth_rank=AsyncMock(
                side_effect=lambda rkey, use_cache=True: {
                    "rows": (
                        [{"userId": "u_a", "name": "玩家A", "totalWealth": 500_000}]
                        if rkey == "round1"
                        else [
                            {"userId": "u_other", "name": "玩家B", "totalWealth": 1_200_000},
                            {"userId": "u_a", "name": "玩家A", "totalWealth": 950_000},
                        ]
                    )
                }
            ),
        )

        emb_c, fc = await build_museum_company_trend_message(api, rounds, "星辰演藝")
        self.assertIn("跨賽季股價／市值曲線", emb_c.title)
        self.assertEqual(fc.filename, "museum_company_trend.png")
        fc.close()

        emb_p, fp = await build_museum_player_trend_message(api, rounds, "u_a", player_name="玩家A")
        self.assertIn("跨賽季財富／排名走勢", emb_p.title)
        self.assertEqual(fp.filename, "museum_player_trend.png")
        fp.close()

        # 未入大富翁前 100 名但有參賽之賽季應補查 accountInfo 估算總資產；未參賽賽季不應多發 detail 請求
        rounds_ext = [
            {"round": "round1", "num": 1, "title": "第 1 期"},
            {"round": "round2", "num": 2, "title": "第 2 期"},
            {"round": "round3", "num": 3, "title": "第 3 期"},
        ]
        detail_mock = AsyncMock(
            return_value={
                "wealth": {"money": 25_000},
                "stocks": [{"companyId": "c1", "stocks": 100, "isSeal": False}],
            }
        )
        api_ext = SimpleNamespace(
            get_museum_round_wealth_rank=AsyncMock(
                side_effect=lambda rkey, use_cache=True: (
                    {"rows": [{"userId": "u_a", "name": "玩家A", "totalWealth": 500_000}]}
                    if rkey == "round1"
                    else {"rows": [{"userId": "u_other", "name": "玩家B", "totalWealth": 900_000}]}
                )
            ),
            get_museum_round_users=AsyncMock(
                side_effect=lambda rkey, use_cache=True: (
                    {"u_a": "玩家A"} if rkey in ("round1", "round2") else {"u_other": "玩家B"}
                )
            ),
            get_museum_player_detail=detail_mock,
            get_museum_round_companies=AsyncMock(
                return_value=[{"_id": "c1", "lastPrice": 200, "isSeal": False}]
            ),
        )
        emb_ext, f_ext = await build_museum_player_trend_message(
            api_ext, rounds_ext, "u_a", player_name="玩家A"
        )
        f_ext.close()
        detail_mock.assert_awaited_once_with("round2", "u_a", use_cache=True)
        ft = emb_ext.footer["text"] if isinstance(emb_ext.footer, dict) else (getattr(emb_ext.footer, "text", None) or "")
        self.assertIn("大富翁入榜 1 屆、未入榜補查 1 屆", ft)

        # 全程未入榜玩家仍可單獨繪製總財富曲線，下圖顯示無入榜提示
        api_unranked_only = SimpleNamespace(
            get_museum_round_wealth_rank=AsyncMock(return_value={"rows": []}),
            get_museum_round_users=AsyncMock(return_value={"u_c": "休閒玩家"}),
            get_museum_player_detail=AsyncMock(
                return_value={"wealth": {"money": 10_000}, "stocks": []}
            ),
            get_museum_round_companies=AsyncMock(return_value=[]),
        )
        emb_u, f_u = await build_museum_player_trend_message(
            api_unranked_only, [{"round": "round2", "num": 2, "title": "第 2 期"}], "u_c", player_name="休閒玩家"
        )
        f_u.close()

    async def test_orderbook_ownership_and_vip_lv5_charts(self):
        comp = {"_id": "c_demo", "companyName": "演示公司", "lastPrice": 150, "listPrice": 140, "totalRelease": 1000, "capital": 500_000}
        api = SimpleNamespace(
            get_company_orders=AsyncMock(
                side_effect=lambda cid, side, offset=0: (
                    [{"unitPrice": 145, "amount": 50, "done": 10}, {"unitPrice": 140, "amount": 80, "done": 0}]
                    if side == "buy"
                    else [{"unitPrice": 155, "amount": 60, "done": 0}, {"unitPrice": 160, "amount": 90, "done": 20}]
                )
            ),
            get_company_directors=AsyncMock(
                return_value=[{"userId": "u1", "stocks": 400}, {"userId": "u2", "stocks": 250}]
            ),
            get_all_company_vips_by_level=AsyncMock(
                side_effect=lambda cid, lv: (
                    [{"userId": f"v5_{i}", "score": 10000 - i * 500} for i in range(7)]
                    if lv == 5
                    else [{"userId": "v4_1", "score": 6800}, {"userId": "v4_2", "score": 6200}]
                )
            ),
            get_user_info_http=AsyncMock(side_effect=lambda u: {"name": f"名稱_{u}"}),
        )

        emb_d, fd = await build_orderbook_depth_message(api, comp)
        self.assertIn("買賣盤深度圖", emb_d.title)
        fd.close()

        emb_o, fo = await build_ownership_donut_message(api, comp)
        self.assertIn("股權集中度分佈", emb_o.title)
        fo.close()

        emb_v, fv = await build_vip_lv5_competition_message(api, comp)
        self.assertIn("VIP Lv.5 競爭線", emb_v.title)
        fv.close()

    async def test_portfolio_dividend_and_season_quota_charts(self):
        api = SimpleNamespace(
            get_account_info=AsyncMock(return_value={"profile": {"name": "投資人甲", "money": 300_000}}),
            get_user_info_http=AsyncMock(return_value={"name": "投資人甲"}),
            estimate_portfolio_dividends=AsyncMock(
                return_value={
                    "totalDividend": 85_000,
                    "items": [
                        {"companyId": "c1", "companyName": "公司甲", "stockValue": 500_000, "vipLevel": 5, "vipFactor": 2.0, "estDividend": 60_000},
                        {"companyId": "c2", "companyName": "公司乙", "stockValue": 200_000, "vipLevel": 2, "vipFactor": 1.25, "estDividend": 25_000},
                    ],
                }
            ),
        )

        emb_a, fa = await build_portfolio_allocation_message(api, "u_inv")
        self.assertIn("資產與持股配置圖", emb_a.title)
        fa.close()

        emb_div, fdiv = await build_dividend_contribution_message(api, "u_inv")
        self.assertIn("預估分紅貢獻排行", emb_div.title)
        fdiv.close()

        plan_ctx = {
            "userId": "u_inv",
            "playerName": "投資人甲",
            "seasonPurchases": {
                "totalSpent": 120_000,
                "totalVoucherCost": 70_000,
                "totalMoneyCost": 50_000,
                "companies": [
                    {"companyId": "c1", "companyName": "公司甲", "spent": 80_000, "voucherSpent": 50_000, "moneySpent": 30_000, "quota": 100_000, "remQuota": 20_000},
                    {"companyId": "c2", "companyName": "公司乙", "spent": 40_000, "voucherSpent": 20_000, "moneySpent": 20_000, "quota": 60_000, "remQuota": 20_000},
                ],
            },
            "entries": [],
        }
        emb_q, fq = await build_season_quota_message(plan_ctx)
        self.assertIn("單季消費與 10% 額度分佈", emb_q.title)
        fq.close()


    async def test_full_season_timeframe_uses_round_begin_and_valid_rows(self):
        api = SimpleNamespace(
            get_current_round=AsyncMock(return_value={"beginDate": {"$date": 1_760_000_000_000}}),
            get_company_price_history=AsyncMock(
                return_value=[
                    {"time_ms": 1_760_000_000_000, "price": 100.0},
                    {"time_ms": 1_765_000_000_000, "price": 180.0},
                ]
            ),
        )
        comp = {"_id": "c_sea", "companyName": "全季測試", "lastPrice": 180, "listPrice": 100}
        emb, f = await build_company_chart_message(api, comp, chart_type="line", timeframe="season")
        self.assertIn("全賽季", emb.title)
        api.get_company_price_history.assert_awaited_once_with(
            "c_sea",
            begin_ms=1_760_000_000_000,
            hours=24 * 120,
            use_cache=True,
        )
        f.close()

        view = CompanyChartView(company_id="c_sea", requester_id=42, chart_type="line", timeframe="season")
        row_counts: dict[int, int] = {}
        for child in view.children:
            r = int(getattr(child, "row", 0) or 0)
            row_counts[r] = row_counts.get(r, 0) + 1
        for r, cnt in row_counts.items():
            self.assertLessEqual(cnt, 5, f"Row {r} exceeds Discord 5-item limit")


class TestChartReviewRegressions(unittest.IsolatedAsyncioTestCase):
    """PR #24 審查回歸測試：多執行緒鎖、真實時間軸、全賽季 K 線過濾、VIP 門檻公式、負數營利與字型檢查。"""

    async def test_p2_1_matplotlib_lock_serializes_concurrent_renders(self):
        base_ms = 1_765_000_000_000
        pts = [{"time_ms": base_ms + i * 60_000, "price": 100 + i} for i in range(6)]
        orig_subplots = charts_mod.plt.subplots
        active = 0
        max_active = 0

        def _guarded_subplots(*args, **kwargs):
            nonlocal active, max_active
            active += 1
            if active > max_active:
                max_active = active
            try:
                return orig_subplots(*args, **kwargs)
            finally:
                active -= 1

        with patch.object(charts_mod.plt, "subplots", side_effect=_guarded_subplots):
            results = await asyncio.gather(
                *(
                    asyncio.to_thread(render_price_line_chart, f"併發測試{i}", pts)
                    for i in range(6)
                )
            )
        self.assertEqual(len(results), 6)
        self.assertEqual(max_active, 1)
        for png in results:
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_p2_2_irregular_timestamps_use_real_time_coordinates(self):
        # 間隔分別為 1 分鐘與 30 分鐘，比例應為 1 : 30（而非等距索引 1 : 1）
        t0 = 1_765_000_000_000
        t1 = t0 + 60_000
        t2 = t1 + 30 * 60_000
        pts = [
            {"time_ms": t0, "price": 100},
            {"time_ms": t1, "price": 105},
            {"time_ms": t2, "price": 120},
        ]
        captured_line_x: list[list[float]] = []
        orig_subplots = charts_mod.plt.subplots

        def _spy_subplots(*args, **kwargs):
            fig, ax = orig_subplots(*args, **kwargs)
            orig_plot = ax.plot

            def _plot(x, y, *pa, **pkw):
                captured_line_x.append([float(v) for v in x])
                return orig_plot(x, y, *pa, **pkw)

            ax.plot = _plot
            return fig, ax

        with patch.object(charts_mod.plt, "subplots", side_effect=_spy_subplots):
            png = render_price_line_chart("時間軸測試", pts)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(captured_line_x)
        xs = captured_line_x[0]
        self.assertEqual(len(xs), 3)
        ratio = (xs[2] - xs[1]) / (xs[1] - xs[0])
        self.assertAlmostEqual(ratio, 30.0, places=3)

        # K 線圖採等距排列（剔除無成交空檔），X 軸依序列出實際時間標籤
        bars = [
            {"time_ms": t0, "open": 100, "high": 105, "low": 98, "close": 102},
            {"time_ms": t1, "open": 102, "high": 108, "low": 101, "close": 106},
            {"time_ms": t2, "open": 106, "high": 122, "low": 105, "close": 120},
        ]
        captured_candle_x: list[float] = []

        def _spy_candle_subplots(*args, **kwargs):
            fig, ax = orig_subplots(*args, **kwargs)
            orig_vlines = ax.vlines

            def _vlines(x, ymin, ymax, *va, **vkw):
                captured_candle_x.append(float(x))
                return orig_vlines(x, ymin, ymax, *va, **vkw)

            ax.vlines = _vlines
            return fig, ax

        with patch.object(charts_mod.plt, "subplots", side_effect=_spy_candle_subplots):
            png_k = render_candlestick_chart("K線等距測試", bars, unit_time_sec=60)
        self.assertTrue(png_k.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(captured_candle_x, [0.0, 1.0, 2.0])

    async def test_p2_3_full_season_candlestick_filters_prior_round_bars(self):
        begin_ms = 1_765_000_000_000
        old_bar = {"time_ms": begin_ms - 86_400_000, "open": 50, "high": 60, "low": 45, "close": 55}
        cur_bar1 = {"time_ms": begin_ms + 3_600_000, "open": 100, "high": 110, "low": 95, "close": 105}
        cur_bar2 = {"time_ms": begin_ms + 90_000_000, "open": 105, "high": 120, "low": 100, "close": 118}

        # 1) 驗證 ddp_client.get_company_candlesticks 會依 begin_ms 過濾
        client = ACGNStockClient(timeout=5.0)
        client._ddp_call = AsyncMock(  # type: ignore[method-assign]
            return_value=[
                {"time": old_bar["time_ms"], "open": 50, "high": 60, "low": 45, "close": 55},
                {"time": cur_bar1["time_ms"], "open": 100, "high": 110, "low": 95, "close": 105},
            ]
        )
        filtered = await client.get_company_candlesticks("cid_s", unit_time_sec=86400, begin_ms=begin_ms, count=120)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["time_ms"], cur_bar1["time_ms"])

        # 2) 驗證 build_company_chart_message 全賽季 K 線會取得 beginDate 並排除上一賽季 K 線
        api = SimpleNamespace(
            get_current_round=AsyncMock(return_value={"beginDate": {"$date": begin_ms}}),
            get_company_candlesticks=AsyncMock(return_value=[old_bar, cur_bar1, cur_bar2]),
        )
        comp = {"_id": "cid_s", "companyName": "全季K線測試", "lastPrice": 118, "listPrice": 100}
        with patch.object(charts_mod, "render_candlestick_chart", wraps=render_candlestick_chart) as spy_render:
            emb, f = await build_company_chart_message(api, comp, chart_type="candlestick", timeframe="season")
            f.close()
        self.assertIn("全賽季日K", emb.title)
        passed_bars = spy_render.call_args.args[1]
        self.assertEqual([b["time_ms"] for b in passed_bars], [cur_bar1["time_ms"], cur_bar2["time_ms"]])

    async def test_p2_4_vip_lv5_base_threshold_uses_official_formula(self):
        comp = {"_id": "c_vip", "companyName": "VIP門檻測試", "capital": 1_000_000}
        api = SimpleNamespace(
            get_all_company_vips_by_level=AsyncMock(
                side_effect=lambda cid, lv: (
                    [{"userId": "u1", "score": 25000}] if lv == 5 else [{"userId": "u2", "score": 18000}]
                )
            ),
            get_user_info_http=AsyncMock(side_effect=lambda u: {"name": f"玩家_{u}"}),
        )
        expected_lv5 = float(get_vip_thresholds(1_000_000)[5])
        with patch.object(charts_mod, "render_vip_lv5_competition_chart", wraps=render_vip_lv5_competition_chart) as spy_vip:
            emb, f = await build_vip_lv5_competition_message(api, comp)
            f.close()
        self.assertIn("VIP Lv.5 競爭線", emb.title)
        actual_threshold = spy_vip.call_args.kwargs["base_lv5_threshold"]
        self.assertAlmostEqual(actual_threshold, expected_lv5, places=4)
        self.assertNotAlmostEqual(actual_threshold, 50_000.0)

    def test_p2_5_negative_and_mixed_season_report_profits_not_clipped(self):
        orig_subplots = charts_mod.plt.subplots
        captured_xlims: list[tuple[float, float]] = []

        def _spy_subplots(*args, **kwargs):
            fig, ax = orig_subplots(*args, **kwargs)
            orig_savefig = fig.savefig

            def _savefig(*sa, **skw):
                lo, hi = ax.get_xlim()
                captured_xlims.append((float(lo), float(hi)))
                return orig_savefig(*sa, **skw)

            fig.savefig = _savefig
            return fig, ax

        with patch.object(charts_mod.plt, "subplots", side_effect=_spy_subplots):
            png_neg = render_season_report_bar_chart(
                "公司營利排行 Top 10",
                [("虧損A", -100_000.0), ("虧損B", -500_000.0)],
            )
            png_mix = render_season_report_bar_chart(
                "公司營利排行 Top 10",
                [("獲利A", 300_000.0), ("虧損B", -200_000.0)],
            )

        self.assertTrue(png_neg.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertTrue(png_mix.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(len(captured_xlims), 2)
        # 全負數：左界必須小於 -500,000，右界 >= 0
        self.assertLess(captured_xlims[0][0], -500_000.0)
        self.assertGreaterEqual(captured_xlims[0][1], 0.0)
        # 正負混合：左界 < -200,000 且右界 > 300,000
        self.assertLess(captured_xlims[1][0], -200_000.0)
        self.assertGreater(captured_xlims[1][1], 300_000.0)

    def test_p3_has_cjk_font_and_missing_custom_path_graceful(self):
        import os

        self.assertIsInstance(charts_mod.has_cjk_font(), bool)
        with patch.dict(os.environ, {"CHART_FONT_PATH": "/nonexistent/cjk_font.ttf"}):
            with patch.object(charts_mod, "_FONT_CONFIGURED", False):
                charts_mod._configure_cjk_font()


    def test_p2_orderbook_depth_bids_use_pre_and_asks_use_post(self):
        orig_subplots = charts_mod.plt.subplots
        step_calls: list[tuple[list[float], list[int], str | None]] = []
        fill_calls: list[tuple[list[float], list[int], str | None]] = []

        def _spy_subplots(*args, **kwargs):
            fig, ax = orig_subplots(*args, **kwargs)
            orig_step = ax.step
            orig_fill = ax.fill_between

            def _step(x, y, *sa, **skw):
                step_calls.append((list(x), list(y), skw.get("where")))
                return orig_step(x, y, *sa, **skw)

            def _fill(x, y1, *fa, **fkw):
                fill_calls.append((list(x), list(y1), fkw.get("step")))
                return orig_fill(x, y1, *fa, **fkw)

            ax.step = _step
            ax.fill_between = _fill
            return fig, ax

        buy_orders = [
            {"unitPrice": 145, "amount": 40, "done": 0},
            {"unitPrice": 140, "amount": 80, "done": 0},
            {"unitPrice": 135, "amount": 30, "done": 0},
        ]
        sell_orders = [
            {"unitPrice": 150, "amount": 50, "done": 0},
            {"unitPrice": 155, "amount": 70, "done": 0},
            {"unitPrice": 160, "amount": 20, "done": 0},
        ]
        with patch.object(charts_mod.plt, "subplots", side_effect=_spy_subplots):
            png = render_orderbook_depth_chart("深度階梯測試", buy_orders, sell_orders, last_price=148)

        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(len(step_calls), 2)
        self.assertEqual(len(fill_calls), 2)
        # 買盤（價格由低至高 [135, 140, 145]，累積 [150, 120, 40]）必須使用 pre
        self.assertEqual(step_calls[0], ([135.0, 140.0, 145.0], [150, 120, 40], "pre"))
        self.assertEqual(fill_calls[0], ([135.0, 140.0, 145.0], [150, 120, 40], "pre"))
        # 賣盤（價格由低至高 [150, 155, 160]，累積 [50, 120, 140]）維持使用 post
        self.assertEqual(step_calls[1], ([150.0, 155.0, 160.0], [50, 120, 140], "post"))
        self.assertEqual(fill_calls[1], ([150.0, 155.0, 160.0], [50, 120, 140], "post"))

    async def test_p2_holdings_action_view_preserves_ephemeral_state(self):
        import acgnbot.company_views as cv_mod

        fake_emb = SimpleNamespace(title="chart")
        fake_file = SimpleNamespace(filename="chart.png")

        def _make_interaction():
            return SimpleNamespace(
                response=SimpleNamespace(defer=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
            )

        async def _invoke_view_button(view, attr_name: str, interaction):
            item = getattr(view, attr_name)
            if hasattr(item, "callback") and callable(item.callback):
                return await item.callback(interaction)
            return await item(interaction, None)

        with (
            patch.object(cv_mod, "bot", SimpleNamespace(api=SimpleNamespace(), store=SimpleNamespace())),
            patch.object(
                cv_mod,
                "build_portfolio_allocation_message",
                AsyncMock(return_value=(fake_emb, fake_file)),
            ),
            patch.object(
                cv_mod,
                "build_dividend_contribution_message",
                AsyncMock(return_value=(fake_emb, fake_file)),
            ),
            patch.object(
                cv_mod,
                "build_portfolio_dividends_embed",
                AsyncMock(return_value=(fake_emb, "")),
            ),
        ):
            # 1) 私密 /player（ephemeral=True）：按鈕產生的圖表與後續訊息皆須為 ephemeral=True
            priv_view = cv_mod.HoldingsActionView("u_priv", ephemeral=True)

            inter_alloc = _make_interaction()
            await _invoke_view_button(priv_view, "btn_allocation_chart", inter_alloc)
            inter_alloc.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            inter_alloc.followup.send.assert_awaited_once_with(embed=fake_emb, file=fake_file, ephemeral=True)

            inter_div_chart = _make_interaction()
            await _invoke_view_button(priv_view, "btn_dividend_chart", inter_div_chart)
            inter_div_chart.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            inter_div_chart.followup.send.assert_awaited_once_with(embed=fake_emb, file=fake_file, ephemeral=True)

            inter_div = _make_interaction()
            await _invoke_view_button(priv_view, "btn_dividends", inter_div)
            inter_div.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            div_send_kw = inter_div.followup.send.call_args.kwargs
            self.assertTrue(div_send_kw["ephemeral"])
            self.assertTrue(div_send_kw["view"].ephemeral)

            # 2) 公開 /player（ephemeral=False）：按鈕回覆維持公開
            pub_view = cv_mod.HoldingsActionView("u_pub", ephemeral=False)
            inter_pub = _make_interaction()
            await _invoke_view_button(pub_view, "btn_allocation_chart", inter_pub)
            inter_pub.response.defer.assert_awaited_once_with(thinking=True, ephemeral=False)
            inter_pub.followup.send.assert_awaited_once_with(embed=fake_emb, file=fake_file, ephemeral=False)

    async def test_p2_museum_player_view_preserves_ephemeral_across_nested_interactions(self):
        import acgnbot.company_views as cv_mod
        import acgnbot.museum as museum_mod

        round_info = {"round": "round10", "beginDate": 1_700_000_000_000, "endDate": 1_710_000_000_000}
        matches = [(round_info, "u_priv", "私密玩家")]
        fake_emb = SimpleNamespace(title="nested")
        fake_file = SimpleNamespace(filename="trend.png")

        def _make_interaction():
            return SimpleNamespace(
                response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
            )

        fake_api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[round_info]),
            get_museum_round_companies=AsyncMock(return_value=[]),
            get_museum_round_users=AsyncMock(return_value={"u_priv": "私密玩家"}),
            get_museum_round_wealth_rank=AsyncMock(return_value={}),
            get_museum_player_detail=AsyncMock(return_value={"stocks": [], "wealth": {}}),
        )
        fake_bot = SimpleNamespace(api=fake_api, store=SimpleNamespace(), museum_rounds=[round_info])

        with (
            patch.object(cv_mod, "bot", fake_bot),
            patch.object(museum_mod, "bot", fake_bot),
            patch.object(museum_mod, "HoldingsActionView", cv_mod.HoldingsActionView),
            patch.object(
                cv_mod,
                "search_museum_players_across_rounds",
                AsyncMock(return_value=matches),
            ),
            patch.object(
                cv_mod,
                "build_museum_player_embed",
                return_value=(fake_emb, 1),
            ),
            patch.object(
                museum_mod,
                "build_museum_player_embed",
                return_value=(fake_emb, 1),
            ),
            patch.object(
                museum_mod,
                "build_museum_player_trend_message",
                AsyncMock(return_value=(fake_emb, fake_file)),
            ),
            patch.object(
                museum_mod,
                "build_holdings_embed",
                AsyncMock(return_value=(fake_emb, "")),
            ),
        ):
            # 1) 從私密 HoldingsActionView 點「查詢歷史博物館」應透傳 ephemeral=True 至 MuseumPlayerView
            priv_holdings = cv_mod.HoldingsActionView("u_priv", ephemeral=True)
            inter_museum = _make_interaction()
            btn_museum = priv_holdings.btn_museum_player
            if hasattr(btn_museum, "callback") and callable(btn_museum.callback):
                await btn_museum.callback(inter_museum)
            else:
                await btn_museum(inter_museum, None)
            inter_museum.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            m_send_kw = inter_museum.followup.send.call_args.kwargs
            self.assertTrue(m_send_kw["ephemeral"])
            museum_view = m_send_kw["view"]
            self.assertTrue(museum_view.ephemeral)

            # 2) 在私密 MuseumPlayerView 點「跨賽季財富曲線」必須維持 ephemeral=True
            trend_btn = next(c for c in museum_view.children if getattr(c, "label", "") == "📈 跨賽季財富曲線")
            inter_trend = _make_interaction()
            await trend_btn.callback(inter_trend)
            inter_trend.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            inter_trend.followup.send.assert_awaited_once_with(embed=fake_emb, file=fake_file, ephemeral=True)

            # 3) 在私密 MuseumPlayerView 點「查詢本賽季」必須維持 ephemeral=True 並透傳至新 HoldingsActionView
            cur_btn = next(c for c in museum_view.children if "本賽季" in str(getattr(c, "label", "")))
            inter_cur = _make_interaction()
            await cur_btn.callback(inter_cur)
            inter_cur.response.defer.assert_awaited_once_with(thinking=True, ephemeral=True)
            cur_send_kw = inter_cur.followup.send.call_args.kwargs
            self.assertTrue(cur_send_kw["ephemeral"])
            self.assertTrue(cur_send_kw["view"].ephemeral)

            # 4) 切換分頁重建 MuseumPlayerView 仍須保留 ephemeral=True
            stocks_btn = next(c for c in museum_view.children if "持股" in str(getattr(c, "label", "")))
            inter_tab = _make_interaction()
            await stocks_btn.callback(inter_tab)
            rebuilt_view = inter_tab.response.edit_message.call_args.kwargs["view"]
            self.assertTrue(rebuilt_view.ephemeral)

            # 5) 公開 MuseumPlayerView 維持 ephemeral=False
            pub_museum = museum_mod.MuseumPlayerView(
                round_info,
                matches,
                user_map={"u_priv": "公開玩家"},
                companies=[],
                wealth_data={},
                player_stocks=[],
                selected_uid="u_priv",
                ephemeral=False,
            )
            pub_trend_btn = next(c for c in pub_museum.children if getattr(c, "label", "") == "📈 跨賽季財富曲線")
            inter_pub_trend = _make_interaction()
            await pub_trend_btn.callback(inter_pub_trend)
            inter_pub_trend.response.defer.assert_awaited_once_with(thinking=True, ephemeral=False)
            inter_pub_trend.followup.send.assert_awaited_once_with(embed=fake_emb, file=fake_file, ephemeral=False)

    async def test_p3_full_season_fallback_label_when_round_begin_missing(self):
        base_ms = 1_760_000_000_000
        api = SimpleNamespace(
            get_current_round=AsyncMock(side_effect=RuntimeError("round api unavailable")),
            get_company_price_history=AsyncMock(
                return_value=[
                    {"time_ms": base_ms, "price": 100},
                    {"time_ms": base_ms + 86_400_000, "price": 115},
                ]
            ),
            get_company_candlesticks=AsyncMock(
                return_value=[
                    {"time_ms": base_ms, "open": 100, "high": 110, "low": 95, "close": 105},
                    {"time_ms": base_ms + 86_400_000, "open": 105, "high": 120, "low": 102, "close": 118},
                ]
            ),
        )
        comp = {"_id": "cid_fb", "companyName": "回退標籤測試", "lastPrice": 118, "listPrice": 100}

        emb_line, f_line = await build_company_chart_message(api, comp, chart_type="line", timeframe="season")
        f_line.close()
        self.assertIn("最近 120 天", emb_line.title)
        self.assertNotIn("全賽季", emb_line.title)

        emb_k, f_k = await build_company_chart_message(api, comp, chart_type="candlestick", timeframe="season")
        f_k.close()
        self.assertIn("最近 120 天日K", emb_k.title)
        self.assertNotIn("全賽季", emb_k.title)


    async def test_build_company_chart_message_merges_local_daily_history(self):
        import os
        import tempfile
        from datetime import datetime, timezone
        from storage import SubscriptionStore

        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "chart_hist.db"))
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
            day_ms = 86_400_000
            # 在本機寫入 20 天前到 6 天前的 15 天每日紀錄
            for days_ago in range(20, 5, -1):
                ts = now_ms - days_ago * day_ms
                price = 50.0 + (20 - days_ago)
                store.record_company_prices_batch([("cid_hist", price)], ts_ms=ts)

            # 官方 API 僅回傳最近 5 天資料（模擬官方 7 天清理機制）
            official_pts = [
                {"time_ms": now_ms - d * day_ms, "price": 70.0 + (5 - d)}
                for d in range(5, -1, -1)
            ]
            official_bars = [
                {
                    "time_ms": now_ms - d * day_ms,
                    "open": 68.0 + (5 - d),
                    "high": 74.0 + (5 - d),
                    "low": 66.0 + (5 - d),
                    "close": 70.0 + (5 - d),
                }
                for d in range(4, -1, -1)
            ]
            api = SimpleNamespace(
                get_current_round=AsyncMock(
                    return_value={"beginDate": {"$date": now_ms - 60 * day_ms}}
                ),
                get_company_price_history=AsyncMock(return_value=official_pts),
                get_company_candlesticks=AsyncMock(return_value=official_bars),
            )
            comp = {"_id": "cid_hist", "companyName": "長期紀錄測試", "lastPrice": 75, "listPrice": 64}

            def _footer_text(emb):
                ft = emb.footer
                return ft["text"] if isinstance(ft, dict) else (getattr(ft, "text", None) or "")

            # 1) 30d 走勢圖應合併 15 天本機歷史，且頁尾註記 +15 天
            emb_line, f_line = await build_company_chart_message(
                api, comp, chart_type="line", timeframe="30d", store=store
            )
            f_line.close()
            self.assertIn("含本機每日紀錄 +15 天", _footer_text(emb_line))

            # 2) 全賽季 K 線應合併較早的本機日 K 並將官方日 K 回填進本機表
            emb_k, f_k = await build_company_chart_message(
                api, comp, chart_type="candlestick", timeframe="season", store=store
            )
            f_k.close()
            self.assertIn("含本機每日紀錄 +", _footer_text(emb_k))
            all_saved = store.get_company_daily_prices("cid_hist")
            self.assertGreaterEqual(len(all_saved), 19)

            # 3) 官方 API 回傳空時，30d 仍應可由本機每日紀錄正常繪圖
            api_empty = SimpleNamespace(
                get_company_price_history=AsyncMock(return_value=[]),
                get_company_candlesticks=AsyncMock(return_value=[]),
            )
            emb_fb, f_fb = await build_company_chart_message(
                api_empty, comp, chart_type="line", timeframe="30d", store=store
            )
            f_fb.close()
            self.assertIn("本機每日紀錄（", _footer_text(emb_fb))

            # 4) 尚無較早本機紀錄時，頁尾應提示官方 7–14 天清理與本機累積機制
            comp_new = {"_id": "cid_brand_new", "companyName": "新公司", "lastPrice": 75, "listPrice": 64}
            emb_new, f_new = await build_company_chart_message(
                api, comp_new, chart_type="line", timeframe="30d", store=store
            )
            f_new.close()
            self.assertIn("官方僅保留約 7–14 天明細", _footer_text(emb_new))



class ButtonLayoutTests(unittest.IsolatedAsyncioTestCase):
    """驗證所有多按鈕互動面板均符合手機友善排版、同類分排、分頁置底與 Discord 5 列上限規則。"""

    def _assert_valid_discord_rows(self, view) -> dict[int, list]:
        rows: dict[int, list] = {}
        for item in view.children:
            r = getattr(item, "row", None)
            self.assertIsNotNone(r, f"{type(view).__name__} 存在未指定 row 的元件：{item}")
            self.assertGreaterEqual(r, 0)
            self.assertLessEqual(r, 4)
            rows.setdefault(r, []).append(item)
        for r, items in rows.items():
            has_select = any(isinstance(i, discord.ui.Select) for i in items)
            if has_select:
                self.assertEqual(len(items), 1, f"{type(view).__name__} row {r} Select 不可與其他元件同列")
            else:
                self.assertLessEqual(len(items), 5, f"{type(view).__name__} row {r} 超過 5 顆按鈕")
        return rows

    def _collect_decorated_button_rows(self, rel_path: str, class_name: str) -> dict[int, list[str]]:
        import ast

        src = (ROOT_DIR / rel_path).read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name == class_name:
                rows: dict[int, list[str]] = {}
                for item in node.body:
                    if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    for dec in item.decorator_list:
                        if not isinstance(dec, ast.Call):
                            continue
                        if "button" not in ast.unparse(dec.func):
                            continue
                        kw = {k.arg: k.value for k in dec.keywords if k.arg}
                        self.assertIn("row", kw, f"{class_name}.{item.name} 應明確指定 row=")
                        r = ast.literal_eval(kw["row"])
                        lbl = ast.literal_eval(kw["label"]) if "label" in kw else item.name
                        self.assertGreaterEqual(r, 0)
                        self.assertLessEqual(r, 4)
                        rows.setdefault(r, []).append(str(lbl))
                for r, labels in rows.items():
                    self.assertLessEqual(len(labels), 5, f"{class_name} row {r} 超過 5 顆按鈕")
                return rows
        self.fail(f"找不到 {rel_path} 中的 class {class_name}")

    async def test_company_chart_and_season_report_layouts(self):
        from acgnbot.company_views import CompanyChartView
        from acgnbot.season_report import SeasonReportChartView, SeasonReportView

        chart_view = CompanyChartView(company_id="c1", requester_id=1, chart_type="line", timeframe="24h")
        c_rows = self._assert_valid_discord_rows(chart_view)
        self.assertEqual([len(c_rows[r]) for r in sorted(c_rows)], [3, 3, 3])

        sr_view = SeasonReportView(
            season_doc={"_id": "s1"},
            report={"profit": [{"companyId": "c1", "profit": 100}]},
            company_names={"c1": "甲"},
            user_names={},
        )
        sr_rows = self._assert_valid_discord_rows(sr_view)
        self.assertEqual([len(sr_rows[r]) for r in sorted(sr_rows)], [3, 2, 1, 3])
        self.assertEqual([b.label for b in sr_rows[2]], ["📊 Top 10 圖表"])
        self.assertEqual(sr_rows[max(sr_rows)][0].label, "◀️ 上一頁")

        src_view = SeasonReportChartView(
            season_doc={"_id": "s1"},
            report={"profit": [{"companyId": "c1", "profit": 100}]},
            company_names={"c1": "甲"},
            user_names={},
        )
        src_rows = self._assert_valid_discord_rows(src_view)
        self.assertEqual([len(src_rows[r]) for r in sorted(src_rows)], [3, 2])

    async def test_vip_holdings_bind_and_status_layouts(self):
        from acgnbot.company_views import HoldingsActionView
        from acgnbot.subscriptions_view import UnsubscribeView
        from storage import SavedUser

        vip_rows = self._collect_decorated_button_rows("acgnbot/vip.py", "VipPlanView")
        self.assertEqual([len(vip_rows[r]) for r in sorted(vip_rows)], [2, 2, 1, 2])
        self.assertEqual(vip_rows[2], ["📊 消費額度分佈圖"])
        self.assertEqual(vip_rows[3], ["◀️ 上一頁", "下一頁 ▶️"])

        h_dec_rows = self._collect_decorated_button_rows("acgnbot/company_views.py", "HoldingsActionView")
        self.assertEqual([len(h_dec_rows[r]) for r in sorted(h_dec_rows)], [2, 2])
        saved = [
            SavedUser("u1", "玩家甲", "", False, 1, 1000.0, "", 0),
            SavedUser("u2", "玩家乙", "", False, 2, 900.0, "", 0),
        ]
        h_view = HoldingsActionView("u1", fuzzy_candidates=saved)
        selects = [c for c in h_view.children if isinstance(c, discord.ui.Select)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(selects[0].row, 2)

        b_rows = self._collect_decorated_button_rows("acgnbot/bind_view.py", "BindVerifyView")
        self.assertEqual(b_rows[0], ["📋 單獨顯示驗證碼", "✅ 我已貼上，立即驗證"])
        self.assertEqual(b_rows[1], ["❌ 取消驗證"])

        sl_rows = self._collect_decorated_button_rows("acgnbot/status_panel.py", "StatusLogView")
        self.assertEqual([len(sl_rows[r]) for r in sorted(sl_rows)], [2, 1])

        st_rows = self._collect_decorated_button_rows("bot.py", "StatusRefreshView")
        self.assertEqual(st_rows[0], ["🔄 重新整理倒數與狀態", "📜 查看最近日誌"])
        self.assertEqual(st_rows[1], ["🔔 開啟此頻道系統監控通知", "📥 立即背景預熱"])
        self.assertEqual(st_rows[2], ["🧹 清除記憶體快取", "🗑️ 清空本地博物館快取"])

        bl_rows = self._collect_decorated_button_rows("acgnbot/admin_commands.py", "BlacklistManageView")
        self.assertEqual(bl_rows[0], ["✏️ 修改原因", "✅ 移出黑名單"])

        fu_rows = self._collect_decorated_button_rows("acgnbot/admin_commands.py", "ForceUnbindConfirmView")
        self.assertEqual(fu_rows[0], ["❌ 取消", "🔓 確認強制解綁"])

        # UnsubscribeView：管理員選單在分頁按鈕之上，分頁列置最底
        opts = [discord.SelectOption(label=f"訂閱{i}", value=f"v{i}") for i in range(30)]
        mod_opts = [discord.SelectOption(label="成員甲", value="123")]
        u_view = UnsubscribeView(owner_id=1, channel_id=10, options=opts, mod_member_options=mod_opts)
        u_rows = self._assert_valid_discord_rows(u_view)
        self.assertEqual([len(u_rows[r]) for r in sorted(u_rows)], [1, 1, 3])
        self.assertEqual(u_rows[max(u_rows)][0].label, "⬅️ 上一頁")

    async def test_company_dashboard_dynamic_row_packing(self):
        from acgnbot.company_views import CompanyDashboardView

        fuzzy = [{"_id": "c1", "companyName": "甲", "lastPrice": 10}, {"_id": "c2", "companyName": "乙", "lastPrice": 20}]
        dir_opts = [discord.SelectOption(label="股東1", value="u1")]

        # 1) 一般頁面無模糊選單：3+2 分頁 + 2 行情圖表 + 3 持股／股權（共 4 列）
        v1 = CompanyDashboardView("c1", requester_id=1, active_tab="overview")
        r1 = self._assert_valid_discord_rows(v1)
        self.assertEqual([len(r1[k]) for k in sorted(r1)], [3, 2, 2, 3])
        self.assertEqual([b.label for b in r1[2]], ["📈 走勢與K線", "📊 買賣盤深度"])
        self.assertEqual([b.label for b in r1[3]], ["🔒 我的持股", "🍩 股權分佈", "👑 VIP 競爭線"])

        # 2) 一般頁面含模糊選單：3+2 分頁 + 選單 + 2 行情圖表 + 3 持股／股權（共 5 列）
        v2 = CompanyDashboardView("c1", requester_id=1, active_tab="overview", fuzzy_candidates=fuzzy)
        r2 = self._assert_valid_discord_rows(v2)
        self.assertEqual([len(r2[k]) for k in sorted(r2)], [3, 2, 1, 2, 3])

        # 3) 股東排行頁無模糊選單：5 分頁 + Select + 2 行情圖表 + 3 持股／股權 + 3 翻頁置最底（共 5 列）
        v3 = CompanyDashboardView("c1", requester_id=1, active_tab="directors", director_options=dir_opts)
        r3 = self._assert_valid_discord_rows(v3)
        self.assertEqual([len(r3[k]) for k in sorted(r3)], [5, 1, 2, 3, 3])
        self.assertEqual(r3[max(r3)][0].label, "◀️ 上一頁")

        # 4) 最滿狀態（股東排行 + 股東選單 + 模糊選單）：翻頁仍置最底且嚴守 5 列
        v4 = CompanyDashboardView(
            "c1", requester_id=1, active_tab="directors", director_options=dir_opts, fuzzy_candidates=fuzzy
        )
        r4 = self._assert_valid_discord_rows(v4)
        self.assertEqual([len(r4[k]) for k in sorted(r4)], [5, 1, 1, 5, 3])
        self.assertEqual(r4[max(r4)][0].label, "◀️ 上一頁")

    async def test_museum_views_layouts_including_worst_case(self):
        from acgnbot.museum import MuseumPlayerView, MuseumStockView, MuseumTop3View

        rinfo = {"round": "r10", "title": "第 10 賽季"}
        top3 = MuseumTop3View(rinfo, companies=[])
        t3_rows = self._assert_valid_discord_rows(top3)
        self.assertEqual([len(t3_rows[r]) for r in sorted(t3_rows)], [3, 2])

        many_comps = [{"_id": f"c{i}", "companyName": f"公司{i}", "lastPrice": 10, "totalValue": 100} for i in range(30)]
        ms_worst = MuseumStockView(
            rinfo,
            matches=many_comps,
            user_map={},
            selected_cid="c0",
            active_tab="directors",
            directors_page=0,
            directors_total_pages=3,
        )
        ms_rows = self._assert_valid_discord_rows(ms_worst)
        self.assertEqual([len(ms_rows[r]) for r in sorted(ms_rows)], [3, 1, 1, 3, 2])
        self.assertEqual([b.label for b in ms_rows[0]], ["公司總覽", "👥 股東排行", "角色簡介"])
        self.assertEqual([b.label for b in ms_rows[1]], ["📈 跨賽季走勢圖"])
        self.assertEqual([b.label for b in ms_rows[max(ms_rows)]], ["◀️ 上頁", "下頁 ▶️"])

        many_players = [(rinfo, f"u{i}", f"玩家{i}") for i in range(30)]
        mp_simple = MuseumPlayerView(
            rinfo,
            matches=many_players[:1],
            user_map={"u0": "玩家0"},
            companies=[],
            wealth_data=None,
            player_stocks=[],
            selected_uid="u0",
            total_pages=1,
        )
        mps_rows = self._assert_valid_discord_rows(mp_simple)
        self.assertEqual([len(mps_rows[r]) for r in sorted(mps_rows)], [2, 2])
        self.assertEqual([b.label for b in mps_rows[1]], ["📈 跨賽季財富曲線", "📊 查詢本賽季資料"])

        mp_worst = MuseumPlayerView(
            rinfo,
            matches=many_players,
            user_map={"u0": "玩家0"},
            companies=[],
            wealth_data=None,
            player_stocks=[],
            selected_uid="u0",
            total_pages=3,
        )
        mpw_rows = self._assert_valid_discord_rows(mp_worst)
        self.assertEqual([len(mpw_rows[r]) for r in sorted(mpw_rows)], [2, 2, 1, 3, 2])
        self.assertEqual([b.label for b in mpw_rows[max(mpw_rows)]], ["◀️ 上一頁", "下一頁 ▶️"])

    async def test_catalog_price_snapshot_ignores_list_price_when_last_price_missing(self):
        import bot as bot_mod

        recorded: list[list[tuple[str, float]]] = []

        fake_self = SimpleNamespace(
            api=SimpleNamespace(
                search_companies=AsyncMock(
                    return_value=[
                        {"_id": "c_traded", "companyName": "已成交公司", "lastPrice": 88, "listPrice": 64, "totalValue": 1000},
                        {"_id": "c_untraded", "companyName": "未成交公司", "lastPrice": None, "listPrice": 64, "totalValue": 500},
                    ]
                )
            ),
            store=SimpleNamespace(
                record_company_prices_batch=lambda batch: recorded.append(list(batch)) or len(batch),
            ),
            company_catalog=[
                {"_id": "c_traded", "companyName": "已成交公司", "lastPrice": 80, "listPrice": 64, "totalValue": 900},
                {"_id": "c_untraded", "companyName": "未成交公司", "lastPrice": None, "listPrice": 64, "totalValue": 500},
            ],
            _persisted_company_catalog=None,
            _save_json_meta=lambda key, val: True,
        )

        async def _run_db(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        fake_self._run_db = _run_db

        count = await type(bot_mod.bot)._refresh_company_catalog_once(fake_self)
        self.assertEqual(count, 2)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0], [("c_traded", 88.0)])

    async def test_sampled_bars_labeled_as_estimated_and_catalog_paginates_past_60(self):
        import bot as bot_mod
        from storage import SubscriptionStore
        import tempfile

        # 1) 超過 300 家公司（305 家）應完整分頁採集，無硬上限截斷
        recorded: list[list[tuple[str, float]]] = []
        pages = {
            offset: [
                {"_id": f"c_{i}", "companyName": f"公司{i}", "lastPrice": 50 + i, "listPrice": 50, "totalValue": 1000 - i}
                for i in range(offset, min(offset + 12, 305))
            ]
            for offset in range(0, 305, 12)
        }

        async def _fake_search(*, offset: int = 0, **kwargs):
            return pages.get(offset, [])

        fake_self = SimpleNamespace(
            api=SimpleNamespace(search_companies=_fake_search),
            store=SimpleNamespace(
                record_company_prices_batch=lambda batch: recorded.append(list(batch)) or len(batch),
            ),
            company_catalog=[
                {"_id": f"c_{i}", "companyName": f"公司{i}", "lastPrice": 49 + i, "listPrice": 50, "totalValue": 1000 - i}
                for i in range(305)
            ],
            _persisted_company_catalog=None,
            _save_json_meta=lambda key, val: True,
        )

        async def _run_db(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        fake_self._run_db = _run_db
        with patch("asyncio.sleep", new=AsyncMock()):
            total_cnt = await type(bot_mod.bot)._refresh_company_catalog_once(fake_self)
        self.assertEqual(total_cnt, 305)
        self.assertEqual(len(recorded[0]), 305)

        # 2) 本機採樣紀錄於 K 線圖應標示為「採樣估算，非官方完整 OHLC」
        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(f"{td}/test.db")
            day_ms = 86_400_000
            now_ms = 1_765_500_000_000
            store.record_company_prices_batch([("cid_est", 80)], ts_ms=now_ms - 10 * day_ms)
            api_empty = SimpleNamespace(
                get_current_round=AsyncMock(return_value={"beginDate": {"$date": now_ms - 30 * day_ms}}),
                get_company_candlesticks=AsyncMock(return_value=[]),
            )
            emb, f = await build_company_chart_message(
                api_empty,
                {"_id": "cid_est", "companyName": "採樣測試", "lastPrice": 80, "listPrice": 64},
                chart_type="candlestick",
                timeframe="season",
                store=store,
            )
            f.close()
            ft = emb.footer["text"] if isinstance(emb.footer, dict) else (getattr(emb.footer, "text", None) or "")
            self.assertIn("採樣估算，未必代表當日有成交，非官方完整 OHLC", ft)

            # 3) 驗證 render_candlestick_chart 實際將 is_estimated=True 繪製為虛線半透明矩形，
            #    且含估算採樣時不再宣稱「僅顯示有成交區間」；純官方 K 線則維持「僅顯示有成交區間」
            captured_rects: list[tuple[float | None, str | None]] = []
            captured_texts: list[str] = []
            orig_rect = charts_mod.Rectangle
            orig_subplots = charts_mod.plt.subplots

            def _spy_rect(*args, **kwargs):
                captured_rects.append((kwargs.get("alpha"), kwargs.get("linestyle")))
                return orig_rect(*args, **kwargs)

            def _spy_subplots(*args, **kwargs):
                fig, ax = orig_subplots(*args, **kwargs)
                orig_text = ax.text

                def _spy_text(*ta, **tkw):
                    if len(ta) >= 3:
                        captured_texts.append(str(ta[2]))
                    return orig_text(*ta, **tkw)

                ax.text = _spy_text
                return fig, ax

            with patch.object(charts_mod, "Rectangle", side_effect=_spy_rect), patch.object(
                charts_mod.plt, "subplots", side_effect=_spy_subplots
            ):
                render_candlestick_chart(
                    "樣式驗證",
                    [
                        {"time_ms": now_ms - 2 * day_ms, "open": 80, "high": 90, "low": 75, "close": 85, "is_estimated": True},
                        {"time_ms": now_ms - day_ms, "open": 85, "high": 95, "low": 82, "close": 92, "is_estimated": False},
                    ],
                    candle_label="日K",
                    unit_time_sec=86400,
                )
            self.assertEqual(captured_rects, [(0.38, "--"), (1.0, "-")])
            self.assertTrue(any("虛線半透明=本機採樣估算（未驗證當日成交）" in t for t in captured_texts))
            self.assertFalse(any("僅顯示有成交區間" in t for t in captured_texts))

            captured_texts.clear()
            with patch.object(charts_mod.plt, "subplots", side_effect=_spy_subplots):
                render_candlestick_chart(
                    "純官方驗證",
                    [
                        {"time_ms": now_ms - day_ms, "open": 85, "high": 95, "low": 82, "close": 92, "is_estimated": False},
                    ],
                    candle_label="日K",
                    unit_time_sec=86400,
                )
            self.assertTrue(any("僅顯示有成交區間（等距排列）" in t for t in captured_texts))

            # 4) 混合來源（較舊快取 official 回填＋較新快照極值 → source='mixed'）於圖表合併時仍須標示為採樣估算
            day_mix = now_ms - 12 * day_ms
            store.record_company_prices_batch([("cid_mix", 130)], ts_ms=day_mix + 4 * 3600_000)
            store.record_company_daily_bars(
                "cid_mix",
                [{"time_ms": day_mix, "fetched_ts_ms": day_mix + 3 * 3600_000, "open": 100, "high": 120, "low": 98, "close": 115}],
            )
            emb_mix, f_mix = await build_company_chart_message(
                api_empty,
                {"_id": "cid_mix", "companyName": "混合來源測試", "lastPrice": 130, "listPrice": 64},
                chart_type="candlestick",
                timeframe="season",
                store=store,
            )
            f_mix.close()
            ft_mix = emb_mix.footer["text"] if isinstance(emb_mix.footer, dict) else (getattr(emb_mix.footer, "text", None) or "")
            self.assertIn("採樣估算，未必代表當日有成交，非官方完整 OHLC", ft_mix)

            # 5) 帶有前一日 lastTradeTime 的沿用 lastPrice 不應寫入今日採樣快照；今日有成交者則正常寫入
            import time as _time
            recorded_stale: list[list[tuple[str, float]]] = []
            now_real_ms = int(_time.time() * 1000)
            yesterday_ms = now_real_ms - 86_400_000

            async def _fake_search_trade_ts(*, offset: int = 0, **kwargs):
                if offset > 0:
                    return []
                return [
                    {
                        "_id": "c_stale_carryover",
                        "companyName": "無當日成交沿用價",
                        "lastPrice": 120,
                        "listPrice": 100,
                        "totalValue": 500,
                        "lastTradeTime": {"$date": yesterday_ms},
                    },
                    {
                        "_id": "c_traded_today",
                        "companyName": "當日有成交",
                        "lastPrice": 125,
                        "listPrice": 100,
                        "totalValue": 600,
                        "lastTradeTime": {"$date": now_real_ms},
                    },
                ]

            fake_self2 = SimpleNamespace(
                api=SimpleNamespace(search_companies=_fake_search_trade_ts),
                store=SimpleNamespace(
                    record_company_prices_batch=lambda batch: recorded_stale.append(list(batch)) or len(batch),
                ),
                company_catalog=[],
                _persisted_company_catalog=None,
                _save_json_meta=lambda key, val: True,
                _run_db=_run_db,
            )
            await type(bot_mod.bot)._refresh_company_catalog_once(fake_self2)
            self.assertEqual(recorded_stale, [[("c_traded_today", 125.0)]])

            # 6) 模擬正式服 companyList（不含任何成交時間欄位）：
            #    - 冷啟動無前次基準價 → fail-closed 不寫入
            #    - 沿用前次相同 lastPrice（無成交日）→ fail-closed 不寫入
            #    - lastPrice 相較前次基準價發生實質變動 → 確認當日有成交才寫入
            recorded_no_ts: list[list[tuple[str, float]]] = []
            poll_state = {"round": 0}

            async def _fake_search_no_ts(*, offset: int = 0, **kwargs):
                if offset > 0:
                    return []
                r = poll_state["round"]
                if r in (0, 1):
                    # 第 1 輪冷啟動、第 2 輪價格不變（無成交沿用價）
                    return [
                        {"_id": "c_flat", "companyName": "無成交沿用", "lastPrice": 100, "listPrice": 80, "totalValue": 500},
                        {"_id": "c_move", "companyName": "稍後變動", "lastPrice": 200, "listPrice": 150, "totalValue": 600},
                    ]
                # 第 3 輪 c_move 發生價格變動，c_flat 依然維持 100
                return [
                    {"_id": "c_flat", "companyName": "無成交沿用", "lastPrice": 100, "listPrice": 80, "totalValue": 500},
                    {"_id": "c_move", "companyName": "稍後變動", "lastPrice": 210, "listPrice": 150, "totalValue": 630},
                ]

            fake_self3 = SimpleNamespace(
                api=SimpleNamespace(search_companies=_fake_search_no_ts),
                store=SimpleNamespace(
                    record_company_prices_batch=lambda batch: recorded_no_ts.append(list(batch)) or len(batch),
                ),
                company_catalog=[],
                _persisted_company_catalog=None,
                _save_json_meta=lambda key, val: True,
                _run_db=_run_db,
            )
            # 冷啟動：建立基準但不誤寫當日快照
            await type(bot_mod.bot)._refresh_company_catalog_once(fake_self3)
            self.assertEqual(recorded_no_ts, [])
            # 價格未變動（無成交沿用價）：依然不寫入
            poll_state["round"] = 1
            await type(bot_mod.bot)._refresh_company_catalog_once(fake_self3)
            self.assertEqual(recorded_no_ts, [])
            # c_move 價格變動為 210：僅寫入 c_move，c_flat 仍略過
            poll_state["round"] = 2
            await type(bot_mod.bot)._refresh_company_catalog_once(fake_self3)
            self.assertEqual(recorded_no_ts, [[("c_move", 210.0)]])

    async def test_get_company_candlesticks_preserves_original_fetched_ts_ms_in_cache(self):
        from ddp_client import ACGNStockClient

        client = ACGNStockClient()
        day_start_ms = 1_796_832_000_000
        client._ddp_call = AsyncMock(
            return_value=[{"time": {"$date": day_start_ms}, "open": 100, "high": 120, "low": 98, "close": 115}]
        )
        with patch("ddp_client.time.time", side_effect=[1_796_860_000.0, 1_796_860_000.0, 1_796_860_030.0]):
            bars1 = await client.get_company_candlesticks("cid_1", unit_time_sec=86400, count=10, use_cache=True)
            bars2 = await client.get_company_candlesticks("cid_1", unit_time_sec=86400, count=10, use_cache=True)
        self.assertEqual(client._ddp_call.await_count, 1)
        self.assertEqual(bars1[0]["time_ms"], day_start_ms)
        self.assertEqual(bars1[0]["fetched_ts_ms"], 1_796_860_000_000)
        self.assertEqual(bars2[0]["fetched_ts_ms"], 1_796_860_000_000)

    async def test_museum_disk_cache_clear_blocks_stale_in_flight_writes(self):
        import os
        import tempfile
        import threading
        from pathlib import Path
        from ddp_client import ACGNStockClient

        with tempfile.TemporaryDirectory() as td:
            client = ACGNStockClient(museum_cache_dir=td)
            # 1) 排隊中的舊寫入（generation 較舊）在 clear 後取得鎖時必須直接放棄，不可重新寫回快取
            old_gen = client._museum_disk_generation
            client._write_museum_disk_sync("museum:companies:round1", [{"_id": "c1"}], expected_generation=old_gen)
            self.assertEqual(len(list(Path(td).rglob("*.json.gz"))), 1)

            removed = client.clear_museum_disk_cache()
            self.assertEqual(removed, 1)
            self.assertEqual(list(Path(td).rglob("*.json.gz")), [])

            # 模擬清除前就已排程的舊寫入執行緒在清除完成後才執行
            client._write_museum_disk_sync("museum:companies:round1", [{"_id": "c_stale"}], expected_generation=old_gen)
            self.assertEqual(list(Path(td).rglob("*.json.gz")), [])

            # 2) 並發測試：寫檔進行中呼叫 clear_museum_disk_cache()，清除完成後磁碟上不可殘留檔案
            write_started = threading.Event()
            release_write = threading.Event()
            orig_replace = os.replace

            def _slow_replace(src_p, dst_p):
                write_started.set()
                release_write.wait(timeout=2.0)
                return orig_replace(src_p, dst_p)

            gen_now = client._museum_disk_generation
            with patch("ddp_client.os.replace", side_effect=_slow_replace):
                writer = threading.Thread(
                    target=client._write_museum_disk_sync,
                    args=("museum:companies:round2", [{"_id": "c2"}], gen_now),
                )
                writer.start()
                self.assertTrue(write_started.wait(timeout=2.0))
                clear_result: list[int] = []
                cleaner = threading.Thread(target=lambda: clear_result.append(client.clear_museum_disk_cache()))
                cleaner.start()
                release_write.set()
                writer.join(timeout=2.0)
                cleaner.join(timeout=2.0)

            self.assertEqual(clear_result, [1])
            self.assertEqual(list(Path(td).rglob("*.json.gz")), [])
            self.assertEqual(list(Path(td).rglob("*.tmp")), [])

    async def test_bind_verify_rejects_superseded_and_expired_requests_after_api_wait(self):
        import asyncio
        import time as _time
        import acgnbot.bind_view as bind_view_mod

        discord_uid = 424242
        now = _time.time()
        api_entered = asyncio.Event()
        release_api = asyncio.Event()

        async def _slow_account_info(acgn_uid: str, *, use_cache: bool = False):
            api_entered.set()
            await release_api.wait()
            return {"about": {"description": "bio contains ACGN-AAAAAA"}}

        bind_calls: list[dict] = []
        user_locks: dict[int, asyncio.Lock] = {}

        def _get_lock(uid: int) -> asyncio.Lock:
            lk = user_locks.get(uid)
            if lk is None:
                lk = asyncio.Lock()
                user_locks[uid] = lk
            return lk

        async def _run_db(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        fake_bot = SimpleNamespace(
            _pending_binds={
                discord_uid: {
                    "acgn_user_id": "acgn_old",
                    "acgn_name": "舊帳號",
                    "code": "ACGN-AAAAAA",
                    "expires_at": now + 600.0,
                }
            },
            get_bind_user_lock=_get_lock,
            api=SimpleNamespace(get_account_info=_slow_account_info),
            store=SimpleNamespace(
                bind_account=lambda **kw: bind_calls.append(kw) or ("ok", None),
                upsert_user=lambda **kw: None,
            ),
            _run_db=_run_db,
        )

        # 1) 舊驗證等待 API 期間，使用者發起新 /bind 取代 _pending_binds → 舊驗證必須被拒且不得覆蓋新請求
        orig_bot = bind_view_mod.bot
        try:
            bind_view_mod.install(bot=fake_bot)
            view = bind_view_mod.BindVerifyView(
                discord_user_id=discord_uid,
                acgn_user_id="acgn_old",
                acgn_name="舊帳號",
                code="ACGN-AAAAAA",
                expires_at=now + 600.0,
            )
            inter = SimpleNamespace(
                user=SimpleNamespace(id=discord_uid),
                response=SimpleNamespace(
                    defer=AsyncMock(),
                    send_message=AsyncMock(),
                    edit_message=AsyncMock(),
                ),
                followup=SimpleNamespace(send=AsyncMock()),
                edit_original_response=AsyncMock(),
            )
            def _call_verify(v, itx):
                cb = getattr(v.verify_btn, "callback", None)
                return cb(itx) if callable(cb) else v.verify_btn(itx, None)

            verify_task = asyncio.create_task(_call_verify(view, inter))
            await asyncio.wait_for(api_entered.wait(), timeout=2.0)

            # 模擬等待期間使用者重新執行 /bind 針對新帳號建立新驗證碼
            async with fake_bot.get_bind_user_lock(discord_uid):
                fake_bot._pending_binds[discord_uid] = {
                    "acgn_user_id": "acgn_new",
                    "acgn_name": "新帳號",
                    "code": "ACGN-BBBBBB",
                    "expires_at": now + 600.0,
                }

            release_api.set()
            await asyncio.wait_for(verify_task, timeout=2.0)

            self.assertEqual(bind_calls, [])
            self.assertEqual(fake_bot._pending_binds[discord_uid]["code"], "ACGN-BBBBBB")
            self.assertEqual(fake_bot._pending_binds[discord_uid]["acgn_user_id"], "acgn_new")
            inter.edit_original_response.assert_awaited_once()
            self.assertIn("已被新的 `/bind` 請求取代", inter.edit_original_response.await_args.kwargs["content"])

            # 2) 等待 API 期間驗證碼到期 → 亦必須被拒且清理已到期項目
            fake_bot._pending_binds[discord_uid] = {
                "acgn_user_id": "acgn_exp",
                "acgn_name": "逾期帳號",
                "code": "ACGN-CCCCCC",
                "expires_at": now + 600.0,
            }
            view_exp = bind_view_mod.BindVerifyView(
                discord_user_id=discord_uid,
                acgn_user_id="acgn_exp",
                acgn_name="逾期帳號",
                code="ACGN-CCCCCC",
                expires_at=now + 600.0,
            )

            async def _expire_during_api(acgn_uid: str, *, use_cache: bool = False):
                fake_bot._pending_binds[discord_uid]["expires_at"] = _time.time() - 1.0
                return {"about": {"description": "ACGN-CCCCCC"}}

            fake_bot.api = SimpleNamespace(get_account_info=_expire_during_api)
            inter2 = SimpleNamespace(
                user=SimpleNamespace(id=discord_uid),
                response=SimpleNamespace(
                    defer=AsyncMock(),
                    send_message=AsyncMock(),
                    edit_message=AsyncMock(),
                ),
                followup=SimpleNamespace(send=AsyncMock()),
                edit_original_response=AsyncMock(),
            )
            await _call_verify(view_exp, inter2)
            self.assertEqual(bind_calls, [])
            self.assertNotIn(discord_uid, fake_bot._pending_binds)
        finally:
            bind_view_mod.install(bot=orig_bot)


class OwnershipPendingSellTests(unittest.IsolatedAsyncioTestCase):
    async def test_ownership_donut_carves_out_pending_sell_shares_across_pages(self):
        from unittest.mock import patch
        import acgnbot.charts as charts_mod

        # ACGN-stock 伺服器下賣單時已即時自 dbDirectors.stocks 扣除賣單股數：
        # u1 持有 400 未鎖定股 + 掛賣中 100 股（含同 userId 賣單），加上 u2 200 股與其他賣單 35 股，其餘 265 股屬其他股東
        page0 = [
            {"_id": f"s{i}", "userId": "u1", "orderType": "賣出", "amount": 15, "done": 5}
            for i in range(10)
        ]
        page1 = [
            {"_id": "s9", "userId": "u1", "orderType": "賣出", "amount": 15, "done": 5},  # duplicate _id
            {"_id": "s10", "userId": "u3", "orderType": "賣出", "amount": 50, "done": 15},  # 35 remaining
            {"_id": "b1", "userId": "u4", "orderType": "購入", "amount": 999, "done": 0},  # non-sell ignored
        ]

        async def fake_orders(cid, side, offset=0):
            self.assertEqual(side, "sell")
            if offset == 0:
                return page0
            if offset == 10:
                return page1
            return []

        api = SimpleNamespace(
            get_company_directors=AsyncMock(
                return_value=[{"userId": "u1", "stocks": 400}, {"userId": "u2", "stocks": 200}]
            ),
            get_company_orders=AsyncMock(side_effect=fake_orders),
            get_user_info_http=AsyncMock(side_effect=lambda u: {"name": f"股東_{u}"}),
        )
        comp = {"_id": "c_sell", "companyName": "賣單測試公司", "totalRelease": 1000}

        captured: dict[str, object] = {}
        orig_donut = charts_mod._render_donut_chart

        def spy_donut(title, subtitle, slices, center_label, center_value, *, value_fmt="money"):
            captured["subtitle"] = subtitle
            captured["slices"] = list(slices)
            return orig_donut(title, subtitle, slices, center_label, center_value, value_fmt=value_fmt)

        with patch.object(charts_mod, "_render_donut_chart", side_effect=spy_donut):
            emb, f = await build_ownership_donut_message(api, comp)
            f.close()

        slice_map = {name: int(val) for name, val, _ in captured["slices"]}
        self.assertEqual(slice_map["股東_u1"], 400)
        self.assertEqual(slice_map["股東_u2"], 200)
        self.assertEqual(slice_map["掛賣中"], 135)
        self.assertEqual(slice_map["其他股東"], 265)
        self.assertIn("掛賣中：13.5%", str(captured["subtitle"]))
        footer_txt = emb.footer.get("text", "") if isinstance(emb.footer, dict) else (getattr(emb.footer, "text", "") or "")
        self.assertIn("掛賣中 135 股（部分資料）", footer_txt)

    async def test_ownership_donut_first_page_error_shows_unavailable_and_all_sell_edge(self):
        # 1) Page 0 fetch fails -> still renders chart, and footer explicitly marks pending sell data unavailable
        api_err = SimpleNamespace(
            get_company_directors=AsyncMock(return_value=[{"userId": "u1", "stocks": 300}]),
            get_company_orders=AsyncMock(side_effect=RuntimeError("ddp timeout")),
            get_user_info_http=AsyncMock(return_value={"name": "股東甲"}),
        )
        comp = {"_id": "c_err", "companyName": "容錯公司", "totalRelease": 500}
        emb, f = await build_ownership_donut_message(api_err, comp)
        f.close()
        footer_txt = emb.footer.get("text", "") if isinstance(emb.footer, dict) else (getattr(emb.footer, "text", "") or "")
        self.assertIn("掛賣資料暫不可用", footer_txt)
        self.assertNotIn("掛賣中", footer_txt)

        # 2) All shares on sell order (no directors) -> renders without IndexError
        png = render_ownership_donut_chart("全掛賣公司", [], total_release=200, pending_sell_shares=200)
        self.assertTrue(png.startswith(b"\x89PNG"))

    async def test_fetch_pending_sell_shares_partial_on_max_pages_and_later_page_error(self):
        import acgnbot.charts as charts_mod

        # 1) Reaching max_pages cap marks status as "partial" and shows （以上） in footer
        async def full_20_pages(cid, side, offset=0):
            base = offset
            return [
                {"_id": f"s{base + i}", "userId": f"u{base + i}", "orderType": "賣出", "amount": 5, "done": 0}
                for i in range(10)
            ]

        api_cap = SimpleNamespace(
            get_company_directors=AsyncMock(return_value=[{"userId": "u1", "stocks": 500}]),
            get_company_orders=AsyncMock(side_effect=full_20_pages),
            get_user_info_http=AsyncMock(return_value={"name": "股東甲"}),
        )
        total, status = await charts_mod._fetch_pending_sell_shares(api_cap, "c_cap", max_pages=20)
        self.assertEqual(total, 20 * 10 * 5)
        self.assertEqual(status, "partial")

        emb, f = await build_ownership_donut_message(
            api_cap, {"_id": "c_cap", "companyName": "滿頁公司", "totalRelease": 2000}
        )
        f.close()
        footer_txt = emb.footer.get("text", "") if isinstance(emb.footer, dict) else (getattr(emb.footer, "text", "") or "")
        self.assertIn("掛賣中 150 股（部分資料）", footer_txt)

        # 2) Error on page 1 (after page 0 succeeds) returns partial status while keeping page 0 total
        async def fail_on_page1(cid, side, offset=0):
            if offset == 0:
                return [{"_id": f"p0_{i}", "orderType": "賣出", "amount": 10, "done": 0} for i in range(10)]
            raise RuntimeError("page 1 failed")

        api_p1 = SimpleNamespace(get_company_orders=AsyncMock(side_effect=fail_on_page1))
        total_p1, status_p1 = await charts_mod._fetch_pending_sell_shares(api_p1, "c_p1")
        self.assertEqual(total_p1, 100)
        self.assertEqual(status_p1, "partial")

    async def test_fetch_pending_sell_shares_dedups_mixed_id_and_idless_pages(self):
        import acgnbot.charts as charts_mod

        # Page 0 mixes _id records and id-less records (including two identical id-less orders on the same page)
        page0 = [
            {"_id": f"s{i}", "userId": f"u{i}", "orderType": "賣出", "amount": 10, "done": 0}
            for i in range(8)
        ] + [
            {"userId": "u_noid", "orderType": "賣出", "unitPrice": 50, "amount": 20, "done": 5},  # 15
            {"userId": "u_noid", "orderType": "賣出", "unitPrice": 50, "amount": 20, "done": 5},  # 15 (same page)
        ]
        # Page 1 overlaps with both an _id record and the id-less record from page 0, plus one new sell order
        page1 = [
            {"_id": "s7", "userId": "u7", "orderType": "賣出", "amount": 10, "done": 0},  # dup _id
            {"userId": "u_noid", "orderType": "賣出", "unitPrice": 50, "amount": 20, "done": 5},  # dup id-less
            {"_id": "s8", "userId": "u8", "orderType": "賣出", "amount": 25, "done": 5},  # +20 new
        ]

        async def mixed_overlap(cid, side, offset=0):
            if offset == 0:
                return page0
            if offset == 10:
                return page1
            return []

        api_mixed = SimpleNamespace(get_company_orders=AsyncMock(side_effect=mixed_overlap))
        total, status = await charts_mod._fetch_pending_sell_shares(api_mixed, "c_mix")
        # 8*10 + 15 + 15 + 20 = 130 (dup s7 and dup u_noid on page 1 not double-counted)
        self.assertEqual(total, 130)
        self.assertEqual(status, "partial")

        # Repeated identical mixed page stops immediately and marks status as "partial" (showing （以上）)
        api_repeat = SimpleNamespace(
            get_company_directors=AsyncMock(return_value=[{"userId": "u1", "stocks": 200}]),
            get_company_orders=AsyncMock(return_value=page0),
            get_user_info_http=AsyncMock(return_value={"name": "股東甲"}),
        )
        total_rep, status_rep = await charts_mod._fetch_pending_sell_shares(api_repeat, "c_rep", max_pages=5)
        self.assertEqual(total_rep, 110)
        self.assertEqual(status_rep, "partial")
        self.assertEqual(api_repeat.get_company_orders.await_count, 2)

        emb_rep, f_rep = await build_ownership_donut_message(
            api_repeat, {"_id": "c_rep", "companyName": "重複分頁公司", "totalRelease": 500}
        )
        f_rep.close()
        footer_rep = emb_rep.footer.get("text", "") if isinstance(emb_rep.footer, dict) else (getattr(emb_rep.footer, "text", "") or "")
        self.assertIn("掛賣中 110 股（部分資料）", footer_rep)

        # Reordered/overlapping non-identical page with 0 new records also marks status as "partial"
        page1_reordered = list(reversed(page0))
        async def overlap_reordered(cid, side, offset=0):
            return page0 if offset == 0 else page1_reordered
        api_overlap = SimpleNamespace(get_company_orders=AsyncMock(side_effect=overlap_reordered))
        total_ov, status_ov = await charts_mod._fetch_pending_sell_shares(api_overlap, "c_ov", max_pages=5)
        self.assertEqual(total_ov, 110)
        self.assertEqual(status_ov, "partial")

    async def test_fetch_pending_sell_shares_quota_cap_uncached_pages_and_agg_cache(self):
        import acgnbot.charts as charts_mod

        # 1) Single short page (< 10) is a single-subscription atomic snapshot -> "complete"
        api_single = SimpleNamespace(
            get_company_orders=AsyncMock(
                return_value=[{"_id": "only1", "userId": "u1", "orderType": "賣出", "amount": 40, "done": 10}]
            )
        )
        total_s, status_s = await charts_mod._fetch_pending_sell_shares(api_single, "c_single")
        self.assertEqual(total_s, 30)
        self.assertEqual(status_s, "complete")

        # 2) Default max_pages caps DDP calls at 3, always passes use_cache=False, and caches aggregate result
        calls: list[tuple[int, object]] = []
        cache_store: dict[str, tuple[int, str]] = {}

        async def fake_orders(cid, side, offset=0, use_cache=True):
            calls.append((offset, use_cache))
            return [
                {"_id": f"o_{offset}_{i}", "userId": f"u_{i}", "orderType": "賣出", "amount": 10, "done": 0}
                for i in range(10)
            ]

        api_cached = SimpleNamespace(
            get_company_orders=AsyncMock(side_effect=fake_orders),
            _get_cached=lambda k: cache_store.get(k),
            _set_cached=lambda k, v, ttl=30.0: cache_store.__setitem__(k, v),
        )
        total_1, status_1 = await charts_mod._fetch_pending_sell_shares(api_cached, "c_quota")
        self.assertEqual(total_1, 300)
        self.assertEqual(status_1, "partial")
        self.assertEqual(calls, [(0, False), (10, False), (20, False)])

        # Second call hits aggregate cache -> zero extra DDP calls
        total_2, status_2 = await charts_mod._fetch_pending_sell_shares(api_cached, "c_quota")
        self.assertEqual((total_2, status_2), (300, "partial"))
        self.assertEqual(len(calls), 3)

    async def test_fetch_pending_sell_shares_single_flight_dedups_concurrent_callers(self):
        import acgnbot.charts as charts_mod

        calls: list[int] = []
        cache_store: dict[str, tuple[int, str]] = {}

        async def slow_orders(cid, side, offset=0, use_cache=True):
            calls.append(offset)
            await asyncio.sleep(0.02)
            return [
                {"_id": f"sf_{offset}_{i}", "userId": f"u_{i}", "orderType": "賣出", "amount": 5, "done": 0}
                for i in range(10)
            ]

        api_sf = SimpleNamespace(
            get_company_orders=AsyncMock(side_effect=slow_orders),
            _get_cached=lambda k: cache_store.get(k),
            _set_cached=lambda k, v, ttl=30.0: cache_store.__setitem__(k, v),
        )
        results = await asyncio.gather(
            *(charts_mod._fetch_pending_sell_shares(api_sf, "c_sf") for _ in range(5))
        )
        self.assertEqual(results, [(150, "partial")] * 5)
        # 5 concurrent callers share a single 3-page scan instead of firing 15 DDP calls
        self.assertEqual(calls, [0, 10, 20])
        self.assertEqual(charts_mod._PENDING_SELL_INFLIGHT, {})

    async def test_ownership_donut_syncs_directors_and_sells_without_stale_cache_mismatch(self):
        import acgnbot.charts as charts_mod

        dir_calls: list[object] = []
        order_calls: list[tuple[int, object]] = []
        # Pre-populate stale per-endpoint caches to ensure build_ownership_donut_message bypasses both
        cache_store: dict[str, object] = {
            "companyDirector:c_sync:0": [{"userId": "u1", "stocks": 400}],
            "ownershipPendingSell:c_sync:3": (0, "complete"),
        }

        async def fake_directors(cid, offset=0, use_cache=True):
            dir_calls.append(use_cache)
            if use_cache:
                return cache_store["companyDirector:c_sync:0"]
            # Fresh state after u1 placed a 100-share sell order
            return [{"userId": "u1", "stocks": 300}]

        async def fake_orders(cid, side, offset=0, use_cache=True):
            order_calls.append((offset, use_cache))
            if offset == 0:
                return [{"_id": "o1", "userId": "u1", "orderType": "賣出", "amount": 100, "done": 0}]
            return []

        api_sync = SimpleNamespace(
            get_company_directors=AsyncMock(side_effect=fake_directors),
            get_company_orders=AsyncMock(side_effect=fake_orders),
            get_user_info_http=AsyncMock(return_value={"name": "股東甲"}),
            _get_cached=lambda k: cache_store.get(k),
            _set_cached=lambda k, v, ttl=30.0: cache_store.__setitem__(k, v),
        )
        comp = {"_id": "c_sync", "companyName": "同步快照公司", "totalRelease": 1000}

        emb1, f1 = await build_ownership_donut_message(api_sync, comp)
        f1.close()
        self.assertEqual(dir_calls, [False])
        self.assertEqual(order_calls, [(0, False)])
        footer1 = emb1.footer.get("text", "") if isinstance(emb1.footer, dict) else (getattr(emb1.footer, "text", "") or "")
        self.assertIn("掛賣中 100 股", footer1)
        self.assertIn("即時估算，快取 30 秒", footer1)
        self.assertNotIn("（以上）", footer1)

        # Second call within TTL hits unified snapshot cache -> 0 extra DDP fetches for either endpoint
        emb2, f2 = await build_ownership_donut_message(api_sync, comp)
        f2.close()
        self.assertEqual(len(dir_calls), 1)
        self.assertEqual(len(order_calls), 1)
        self.assertEqual(charts_mod._OWNERSHIP_SNAPSHOT_INFLIGHT, {})

    async def test_idless_orders_downgrade_to_partial_and_unavailable_uses_negative_cache(self):
        import acgnbot.charts as charts_mod

        # 1) Single short page containing an order without _id downgrades status to "partial"
        api_idless = SimpleNamespace(
            get_company_orders=AsyncMock(
                return_value=[
                    {"userId": "u1", "orderType": "賣出", "unitPrice": 20, "amount": 15, "done": 5},
                    {"userId": "u1", "orderType": "賣出", "unitPrice": 20, "amount": 15, "done": 5},
                ]
            )
        )
        total_il, status_il = await charts_mod._fetch_pending_sell_shares(api_idless, "c_idless")
        self.assertEqual(total_il, 20)
        self.assertEqual(status_il, "partial")

        # 2) Unavailable sell fetch writes short negative cache (8s), reuses within 8s, and re-fetches after expiry
        now_t = [100.0]
        ttl_log: list[tuple[str, float]] = []
        cache_store: dict[str, tuple[float, object]] = {}
        dir_count = 0
        ord_count = 0
        outage_active = [True]

        async def ok_directors(cid, offset=0, use_cache=True):
            nonlocal dir_count
            dir_count += 1
            return [{"userId": "u1", "stocks": 300}]

        async def flaky_orders(cid, side, offset=0, use_cache=True):
            nonlocal ord_count
            ord_count += 1
            if outage_active[0]:
                raise RuntimeError("upstream outage")
            return [{"_id": "rec1", "userId": "u2", "orderType": "賣出", "amount": 50, "done": 0}]

        def get_cached(k):
            entry = cache_store.get(k)
            if entry is None:
                return None
            exp, val = entry
            if now_t[0] >= exp:
                cache_store.pop(k, None)
                return None
            return val

        def set_cached(k, v, ttl=30.0):
            ttl_log.append((k, float(ttl)))
            cache_store[k] = (now_t[0] + float(ttl), v)

        api_outage = SimpleNamespace(
            get_company_directors=AsyncMock(side_effect=ok_directors),
            get_company_orders=AsyncMock(side_effect=flaky_orders),
            get_user_info_http=AsyncMock(return_value={"name": "股東甲"}),
            _get_cached=get_cached,
            _set_cached=set_cached,
        )
        comp = {"_id": "c_outage", "companyName": "故障公司", "totalRelease": 500}
        emb1, f1 = await build_ownership_donut_message(api_outage, comp)
        f1.close()
        now_t[0] += 5.0  # still within 8s negative cache
        emb2, f2 = await build_ownership_donut_message(api_outage, comp)
        f2.close()

        self.assertEqual(dir_count, 1)
        self.assertEqual(ord_count, 1)
        self.assertEqual(ttl_log, [("ownershipSnapshot:c_outage:3", 8.0)])
        footer2 = emb2.footer.get("text", "") if isinstance(emb2.footer, dict) else (getattr(emb2.footer, "text", "") or "")
        self.assertIn("掛賣資料暫不可用", footer2)
        self.assertIn("故障快取 8 秒", footer2)

        # After 8s expiry, next call re-fetches and recovers with 30s normal cache
        outage_active[0] = False
        now_t[0] += 4.0  # total +9s > 8s TTL
        emb3, f3 = await build_ownership_donut_message(api_outage, comp)
        f3.close()
        self.assertEqual(dir_count, 2)
        self.assertEqual(ord_count, 2)
        self.assertEqual(ttl_log[-1], ("ownershipSnapshot:c_outage:3", 30.0))
        footer3 = emb3.footer.get("text", "") if isinstance(emb3.footer, dict) else (getattr(emb3.footer, "text", "") or "")
        self.assertIn("掛賣中 50 股", footer3)
        self.assertIn("快取 30 秒", footer3)

    async def test_pending_sell_orders_non_dict_entry_marks_partial(self) -> None:
        api = SimpleNamespace(
            get_company_orders=AsyncMock(
                return_value=[
                    {"_id": "o_ok_1", "orderType": "賣出", "amount": 40, "done": 10},
                    "corrupted_non_dict_entry",
                ]
            )
        )
        total, status = await charts_mod._fetch_pending_sell_shares(api, "c_nondict")
        self.assertEqual(total, 30)
        self.assertEqual(status, "partial")


if __name__ == "__main__":
    unittest.main()
