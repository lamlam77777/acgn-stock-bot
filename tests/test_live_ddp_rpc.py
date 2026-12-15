"""Opt-in 正式服 Meteor DDP RPC 整合測試（預設於 CI 略過，僅手動啟用執行）。

驗證目標（對真實 acgn-stock.com Meteor 服務）：
1. get_current_round() 與 search_companies() 可取得當前賽季 beginDate 與活躍公司。
2. queryStocksPrice 原始 RPC（{x, y}）與 get_company_price_history() 參數／回傳結構吻合，且至少取得 1 筆有效資料。
3. queryStocksCandlestick 原始 RPC（{lastTime, unitTime(ms), count}）與 get_company_candlesticks() 結構及賽季過濾吻合，且至少取得 1 根有效 K 線。
4. 端到端呼叫 build_company_chart_message() 同時驗證折線圖與 K 線圖皆可輸出有效 PNG。

手動執行方式：
- Windows PowerShell:
    $env:RUN_LIVE_ACGN_API="1"; .\\venv\\Scripts\\python.exe -m unittest tests/test_live_ddp_rpc.py -v; Remove-Item Env:RUN_LIVE_ACGN_API
- Linux / macOS:
    RUN_LIVE_ACGN_API=1 python3 -m unittest tests/test_live_ddp_rpc.py -v
- 選填環境變數：
    LIVE_ACGN_COMPANY_ID=<公司 _id>（未設定時自動從市值前段活躍公司挑選有成交紀錄者）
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

    async def _resolve_candidate_companies(self) -> list[dict[str, Any]]:
        override_cid = os.getenv("LIVE_ACGN_COMPANY_ID", "").strip()
        if override_cid:
            detail = await self.client.get_company_detail(override_cid, use_cache=False)
            self.assertIsInstance(detail, dict, f"查無指定公司 {override_cid}")
            self.assertEqual(str(detail.get("_id") or ""), override_cid)
            return [detail]

        companies = await self.client.search_companies("", sort_by="totalValue", offset=0, use_cache=False)
        self.assertIsInstance(companies, list)
        self.assertGreater(len(companies), 0, "正式服 companyList 未回傳任何活躍公司")
        valid = [c for c in companies if isinstance(c, dict) and str(c.get("_id") or "").strip()]
        self.assertGreater(len(valid), 0, "正式服 companyList 缺少有效 _id")
        return valid[:5]

    async def test_live_current_round_and_company_list(self) -> None:
        cur_round = await self.client.get_current_round(use_cache=False)
        self.assertIsInstance(cur_round, dict)
        begin_ms = _extract_begin_ms(cur_round)
        self.assertGreater(begin_ms, 1_500_000_000_000, f"無效的賽季 beginDate: {cur_round!r}")

        from acgnbot.charts import _extract_last_trade_ms, should_record_company_price_snapshot

        candidates = await self._resolve_candidate_companies()
        sample = candidates[0]
        self.assertTrue(str(sample.get("companyName") or "").strip())

        # 驗證正式服 companyList 回傳欄位下的 fail-closed 行為：
        # 若無成交時間欄位，冷啟動或價格未變動時不得寫入快照；價格變動時才允許寫入
        if _extract_last_trade_ms(sample) is None and sample.get("lastPrice"):
            lp = float(sample["lastPrice"])
            self.assertFalse(should_record_company_price_snapshot(sample, prev_last_price=None))
            self.assertFalse(should_record_company_price_snapshot(sample, prev_last_price=lp))
            self.assertTrue(should_record_company_price_snapshot(sample, prev_last_price=lp + 1.0))

    async def test_live_query_stocks_price_contract(self) -> None:
        cur_round = await self.client.get_current_round(use_cache=False)
        begin_ms = _extract_begin_ms(cur_round)
        candidates = await self._resolve_candidate_companies()

        # 從候選活躍公司中找出至少有 1 筆成交紀錄的公司，避免空陣列誤過
        raw_begin = begin_ms if begin_ms > 0 else int(time.time() * 1000) - 30 * 24 * 3600_000
        picked_cid = ""
        raw: list[Any] = []
        for comp in candidates:
            cid = str(comp["_id"])
            res = await self.client._ddp_call("queryStocksPrice", [cid, {"begin": raw_begin}])
            self.assertIsInstance(res, list, f"queryStocksPrice 應回傳 list，實際為 {type(res).__name__}")
            if res:
                picked_cid = cid
                raw = res
                break

        if not raw:
            self.skipTest("候選活躍公司在本季目前均無成交紀錄，略過股價契約欄位驗證")

        # 1) 驗證正式服原始回傳欄位 {x, y}
        for item in raw[:10]:
            self.assertIsInstance(item, dict)
            self.assertIn("x", item, f"queryStocksPrice 缺少 x 時間戳欄位: {item!r}")
            self.assertIn("y", item, f"queryStocksPrice 缺少 y 價格欄位: {item!r}")
            self.assertIsInstance(item["x"], (int, float))
            self.assertIsInstance(item["y"], (int, float))

        # 2) 驗證封裝方法 get_company_price_history() 至少回傳 1 筆有效資料且嚴格遞增
        pts = await self.client.get_company_price_history(
            picked_cid, begin_ms=raw_begin, hours=24 * 120, use_cache=False
        )
        self.assertGreater(len(pts), 0, "get_company_price_history() 未解析出任何有效股價點")
        prev_t = 0
        for p in pts:
            self.assertIsInstance(p["time_ms"], int)
            self.assertGreaterEqual(p["time_ms"], raw_begin)
            self.assertGreaterEqual(p["time_ms"], prev_t)
            self.assertTrue(math.isfinite(p["price"]) and p["price"] > 0)
            prev_t = p["time_ms"]

    async def test_live_query_stocks_candlestick_contract(self) -> None:
        cur_round = await self.client.get_current_round(use_cache=False)
        begin_ms = _extract_begin_ms(cur_round)
        candidates = await self._resolve_candidate_companies()

        now_ms = int(time.time() * 1000)
        picked_cid = ""
        raw: list[Any] = []
        for comp in candidates:
            cid = str(comp["_id"])
            res = await self.client._ddp_call(
                "queryStocksCandlestick",
                [cid, {"lastTime": now_ms, "unitTime": 86400 * 1000, "count": 30}],
            )
            self.assertIsInstance(res, list, f"queryStocksCandlestick 應回傳 list，實際為 {type(res).__name__}")
            if res:
                picked_cid = cid
                raw = res
                break

        if not raw:
            self.skipTest("候選活躍公司近 30 日均無 K 線資料，略過 K 線契約欄位驗證")

        # 1) 驗證正式服原始回傳 OHLC 欄位
        for item in raw[:10]:
            self.assertIsInstance(item, dict)
            for key in ("time", "open", "high", "low", "close"):
                self.assertIn(key, item, f"queryStocksCandlestick 缺少 {key}: {item!r}")

        # 2) 驗證封裝方法 get_company_candlesticks() 至少回傳 1 根有效 K 線
        bars = await self.client.get_company_candlesticks(
            picked_cid,
            unit_time_sec=86400,
            begin_ms=begin_ms if begin_ms > 0 else None,
            count=120,
            use_cache=False,
        )
        self.assertGreater(len(bars), 0, "get_company_candlesticks() 未解析出任何有效 K 線")
        prev_t = 0
        for b in bars:
            self.assertGreater(b["time_ms"], 0)
            self.assertGreaterEqual(b["time_ms"], prev_t)
            if begin_ms > 0:
                self.assertGreaterEqual(b["time_ms"], begin_ms)
            self.assertLessEqual(b["low"], min(b["open"], b["close"]))
            self.assertGreaterEqual(b["high"], max(b["open"], b["close"]))
            prev_t = b["time_ms"]

    async def test_live_end_to_end_chart_rendering(self) -> None:
        from acgnbot.charts import build_company_chart_message

        candidates = await self._resolve_candidate_companies()
        line_ok = False
        candle_ok = False

        for comp in candidates:
            if not line_ok:
                for tf in ("7d", "season"):
                    try:
                        emb, f = await build_company_chart_message(
                            self.client, comp, chart_type="line", timeframe=tf, use_cache=False
                        )
                    except ValueError:
                        continue
                    try:
                        png = f.fp.read()
                        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
                        self.assertTrue(bool(emb.title))
                        line_ok = True
                        break
                    finally:
                        f.close()

            if not candle_ok:
                for tf in ("7d", "season"):
                    try:
                        emb, f = await build_company_chart_message(
                            self.client, comp, chart_type="candlestick", timeframe=tf, use_cache=False
                        )
                    except ValueError:
                        continue
                    try:
                        png = f.fp.read()
                        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
                        self.assertTrue(bool(emb.title))
                        candle_ok = True
                        break
                    finally:
                        f.close()

            if line_ok and candle_ok:
                break

        self.assertTrue(line_ok, "正式服候選活躍公司皆未成功渲染任何折線圖")
        self.assertTrue(candle_ok, "正式服候選活躍公司皆未成功渲染任何 K 線圖")


if __name__ == "__main__":
    unittest.main()
