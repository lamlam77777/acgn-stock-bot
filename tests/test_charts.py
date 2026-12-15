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
    render_candlestick_chart,
    render_price_line_chart,
)
from acgnbot.company_views import CompanyChartView
from ddp_client import ACGNStockClient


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
                {"time": {"$date": 1_765_003_600_000}, "price": 120},
                {"createdAt": 1_765_000_000, "price": 100},  # Unix 秒自動轉毫秒
                {"time": 1_765_007_200_000, "price": 135},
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


if __name__ == "__main__":
    unittest.main()
