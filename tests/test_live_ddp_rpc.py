"""Opt-in 正式服 Meteor DDP RPC 整合測試（預設於 CI 略過，僅手動啟用執行）。

驗證目標（對真實 acgn-stock.com Meteor 服務）：
1. get_current_round() 與 search_companies() 可取得當前賽季 beginDate 與活躍公司。
2. queryStocksPrice 原始 RPC 與 get_company_price_history() 參數／回傳結構吻合。
3. queryStocksCandlestick 原始 RPC 與 get_company_candlesticks() 參數／OHLC 結構與賽季過濾吻合。
4. 端到端呼叫 build_company_chart_message() 可將真實資料渲染為有效 PNG 圖表。

手動執行方式：
- Windows PowerShell:
    $env:RUN_LIVE_ACGN_API="1"; .\\.venv\\Scripts\\python.exe -m unittest tests/test_live_ddp_rpc.py -v; Remove-Item Env:RUN_LIVE_ACGN_API
- Linux / macOS:
    RUN_LIVE_ACGN_API=1 python3 -m unittest tests/test_live_ddp_rpc.py -v
- 選填環境變數：
    LIVE_ACGN_COMPANY_ID=<公司 _id>（未設定時自動挑選市值前段活躍公司）
"""

from __future__ import annotations

import math
import os
import time
import unittest
from typing import Any

_RUN_LIVE = os.getenv("RUN_LIVE_ACGN_API", "").strip() == "1"


def _extract_begin_ms(cur_round: dict[str, Any] | None) -> int:
    b_raw = (cur_round or {}).get("beginDate")
    if isinstance(b_raw, dict) and "$date" in b_raw:
        return int(b_raw["$date"])
    if isinstance(b_raw, (int, float)) and b_raw > 0:
        return int(b_raw * 1000) if b_raw < 10_000_000_000 else int(b_raw)
    return 0


@unittest.skipUnless(_RUN_LIVE, "需設定 RUN_LIVE_ACGN_API=1 才執行正式服 Meteor DDP RPC 整合測試")
class TestLiveMeteorDDPRPC(unittest.IsolatedAsyncioTestCase):
    """對正式服 acgn-stock.com 驗證圖表相關 Meteor DDP RPC 契約與端到端渲染。"""

    async def asyncSetUp(self) -> None:
        from ddp_client import ACGNStockClient

        self.client = ACGNStockClient(timeout=20.0)

    async def asyncTearDown(self) -> None:
        close_fn = getattr(self.client, "close", None)
        if callable(close_fn):
            await close_fn()

    async def _resolve_target_company(self) -> dict[str, Any]:
        override_cid = os.getenv("LIVE_ACGN_COMPANY_ID", "").strip()
        if override_cid:
            detail = await self.client.get_company_detail(override_cid, use_cache=False)
            self.assertIsInstance(detail, dict, f"查無指定公司 {override_cid}")
            self.assertEqual(str(detail.get("_id") or ""), override_cid)
            return detail

        companies = await self.client.search_companies("", sort_by="totalValue", offset=0, use_cache=False)
        self.assertIsInstance(companies, list)
        self.assertGreater(len(companies), 0, "正式服 companyList 未回傳任何活躍公司")
        picked = companies[0]
        self.assertTrue(str(picked.get("_id") or "").strip(), "公司缺少 _id 欄位")
        return picked

    async def test_live_current_round_and_company_list(self) -> None:
        cur_round = await self.client.get_current_round(use_cache=False)
        self.assertIsInstance(cur_round, dict)
        begin_ms = _extract_begin_ms(cur_round)
        self.assertGreater(begin_ms, 1_500_000_000_000, f"無效的賽季 beginDate: {cur_round!r}")

        comp = await self._resolve_target_company()
        self.assertTrue(str(comp.get("companyName") or "").strip())

    async def test_live_query_stocks_price_contract(self) -> None:
        cur_round = await self.client.get_current_round(use_cache=False)
        begin_ms = _extract_begin_ms(cur_round)
        comp = await self._resolve_target_company()
        cid = str(comp["_id"])

        # 1) 驗證原始 Meteor RPC: queryStocksPrice
        raw_begin = int(time.time() * 1000) - 7 * 24 * 3600_000
        raw = await self.client._ddp_call("queryStocksPrice", [cid, {"begin": raw_begin}])
        self.assertIsInstance(raw, list, f"queryStocksPrice 應回傳 list，實際為 {type(raw).__name__}")
        for item in raw[:10]:
            self.assertIsInstance(item, dict)
            self.assertTrue(
                item.get("time") is not None or item.get("createdAt") is not None,
                f"queryStocksPrice 元素缺少時間欄位: {item!r}",
            )
            self.assertIn("price", item, f"queryStocksPrice 元素缺少 price 欄位: {item!r}")

        # 2) 驗證封裝方法 get_company_price_history()（7 天與全賽季）
        pts_7d = await self.client.get_company_price_history(cid, hours=24 * 7, use_cache=False)
        self.assertIsInstance(pts_7d, list)
        prev_t = 0
        for p in pts_7d:
            self.assertIsInstance(p["time_ms"], int)
            self.assertGreater(p["time_ms"], 0)
            self.assertGreaterEqual(p["time_ms"], prev_t)
            self.assertTrue(math.isfinite(p["price"]) and p["price"] > 0)
            prev_t = p["time_ms"]

        if begin_ms > 0:
            pts_season = await self.client.get_company_price_history(
                cid, begin_ms=begin_ms, hours=24 * 120, use_cache=False
            )
            self.assertIsInstance(pts_season, list)
            for p in pts_season:
                self.assertGreaterEqual(p["time_ms"], begin_ms)

    async def test_live_query_stocks_candlestick_contract(self) -> None:
        cur_round = await self.client.get_current_round(use_cache=False)
        begin_ms = _extract_begin_ms(cur_round)
        comp = await self._resolve_target_company()
        cid = str(comp["_id"])

        # 1) 驗證原始 Meteor RPC: queryStocksCandlestick
        now_ms = int(time.time() * 1000)
        raw = await self.client._ddp_call(
            "queryStocksCandlestick",
            [cid, {"lastTime": now_ms, "unitTime": 3600}],
        )
        self.assertIsInstance(raw, list, f"queryStocksCandlestick 應回傳 list，實際為 {type(raw).__name__}")
        for item in raw[:10]:
            self.assertIsInstance(item, dict)
            for key in ("open", "high", "low", "close"):
                self.assertIn(key, item, f"queryStocksCandlestick 缺少 {key}: {item!r}")
            self.assertTrue(
                item.get("time") is not None or item.get("createdAt") is not None,
                f"queryStocksCandlestick 缺少時間欄位: {item!r}",
            )

        # 2) 驗證封裝方法 get_company_candlesticks()（1h K 與全賽季日 K）
        bars_1h = await self.client.get_company_candlesticks(
            cid, unit_time_sec=3600, count=48, use_cache=False
        )
        self.assertIsInstance(bars_1h, list)
        prev_t = 0
        for b in bars_1h:
            self.assertGreater(b["time_ms"], 0)
            self.assertGreaterEqual(b["time_ms"], prev_t)
            self.assertLessEqual(b["low"], min(b["open"], b["close"]))
            self.assertGreaterEqual(b["high"], max(b["open"], b["close"]))
            prev_t = b["time_ms"]

        if begin_ms > 0:
            bars_season = await self.client.get_company_candlesticks(
                cid, unit_time_sec=86400, begin_ms=begin_ms, count=120, use_cache=False
            )
            self.assertIsInstance(bars_season, list)
            for b in bars_season:
                self.assertGreaterEqual(b["time_ms"], begin_ms)

    async def test_live_end_to_end_chart_rendering(self) -> None:
        from acgnbot.charts import build_company_chart_message

        comp = await self._resolve_target_company()
        rendered_any = False
        for chart_type, timeframe in (("line", "7d"), ("candlestick", "7d"), ("candlestick", "season")):
            try:
                emb, f = await build_company_chart_message(
                    self.client,
                    comp,
                    chart_type=chart_type,
                    timeframe=timeframe,
                    use_cache=False,
                )
            except ValueError:
                # 該區間若剛好無成交紀錄屬正常市場狀況，跳過該組合
                continue
            try:
                png = f.fp.read()
                self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"), f"{chart_type}/{timeframe} 輸出非有效 PNG")
                self.assertTrue(bool(emb.title))
                rendered_any = True
            finally:
                f.close()

        self.assertTrue(rendered_any, "正式服活躍公司於所有區間皆未渲染出任何圖表")


if __name__ == "__main__":
    unittest.main()
