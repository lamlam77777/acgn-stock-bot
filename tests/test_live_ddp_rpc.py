"""Opt-in 正式服 Meteor DDP RPC 與歷史博物館 API 契約整合測試。

預設於日常 CI 略過，僅於手動啟用或排程 workflow（live-api-contract.yml）設定
``RUN_LIVE_ACGN_API=1`` 時執行。

驗證目標（對真實 acgn-stock.com 與 museum.acgn-stock.com）：
1. get_current_round() 與 search_companies() 可取得當前賽季 beginDate 與活躍公司。
2. queryStocksPrice 原始 RPC（{x, y}）與 get_company_price_history() 參數／回傳結構吻合，且至少取得 1 筆有效資料。
3. queryStocksCandlestick 原始 RPC（{lastTime, unitTime(ms), count}）與 get_company_candlesticks() 結構及賽季過濾吻合，且至少取得 1 根有效 K 線。
4. 端到端呼叫 build_company_chart_message() 分別驗證折線圖與 K 線圖皆可輸出有效 PNG。
5. get_recent_seasons() 與 get_latest_season_report() 季報五張排行榜回傳契約吻合。
6. get_museum_rounds() 與 get_museum_round_companies() 歷史博物館賽季清單與公司資料回傳契約吻合。

手動執行方式：
- Windows PowerShell:
    $env:RUN_LIVE_ACGN_API="1"; .\\venv\\Scripts\\python.exe -m unittest tests/test_live_ddp_rpc.py -v; Remove-Item Env:RUN_LIVE_ACGN_API
- Linux / macOS:
    RUN_LIVE_ACGN_API=1 python3 -m unittest tests/test_live_ddp_rpc.py -v
- 選填環境變數：
    LIVE_ACGN_COMPANY_ID=<公司 _id>（未設定時自動從市值前段活躍公司挑選有成交紀錄者）
    LIVE_ACGN_REQUEST_DELAY=<秒數>（跨測試共用之底層 WebSocket／HTTP 請求間隔，預設 1.0 秒，上限 10.0 秒）
"""

from __future__ import annotations

import asyncio
import math
import os
import time
import unittest
import weakref
from typing import Any
from unittest import mock

_RUN_LIVE = os.getenv("RUN_LIVE_ACGN_API", "").strip() == "1"


def _parse_request_delay(raw: str | None, default: float = 1.0) -> float:
    """解析 LIVE_ACGN_REQUEST_DELAY 秒數，夾於 [0.0, 10.0] 區間內。"""
    text = (raw or "").strip()
    if not text:
        return default
    try:
        value = float(text)
    except ValueError:
        return default
    if not math.isfinite(value):
        return default
    return min(10.0, max(0.0, value))


def _extract_date_ms(raw: Any) -> int:
    if isinstance(raw, dict) and "$date" in raw:
        return int(raw["$date"])
    if isinstance(raw, (int, float)) and raw > 0:
        return int(raw * 1000) if raw < 10_000_000_000 else int(raw)
    return 0


def _extract_begin_ms(cur_round: dict[str, Any] | None) -> int:
    return _extract_date_ms((cur_round or {}).get("beginDate"))


def _has_settled_season(seasons: list[dict[str, Any]], now_ms: int) -> bool:
    """判斷商業季度清單中是否已有已結算季度（排除新賽季首週僅有一筆進行中季度）。"""
    if len(seasons) > 1:
        return True
    return any(0 < _extract_date_ms(s.get("endDate")) <= now_ms for s in seasons if isinstance(s, dict))


class _RequestPacer:
    """跨測試案例與事件迴圈共用之底層網路請求節流器。"""

    def __init__(
        self,
        delay_sec: float,
        *,
        clock: Any = time.monotonic,
        sleeper: Any = asyncio.sleep,
    ) -> None:
        self.delay_sec = max(0.0, float(delay_sec))
        self._clock = clock
        self._sleeper = sleeper
        self._locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()
        self._last_ts = 0.0

    def _get_loop_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._locks.get(loop)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[loop] = lock
        return lock

    async def wait(self) -> None:
        if self.delay_sec <= 0.0:
            return
        async with self._get_loop_lock():
            now = self._clock()
            if self._last_ts > 0.0:
                wait_sec = self.delay_sec - (now - self._last_ts)
                if wait_sec > 0.0:
                    await self._sleeper(wait_sec)
            self._last_ts = self._clock()


class _PacedWebSocketConnect:
    """包裝 websockets.connect，攔截 open_tcp_connection() 使初始連線、重試與自動 redirect 逐跳節流。"""

    def __init__(self, pacer: _RequestPacer, factory: Any, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
        self._pacer = pacer
        self._factory = factory
        self._args = args
        self._kwargs = kwargs
        self._inner: Any = None

    async def __aenter__(self) -> Any:
        inner = self._factory(*self._args, **self._kwargs)
        self._inner = inner
        # websockets 17.x 於 connect.__await_impl__() 內對初始連線與每次 3xx redirect
        # 皆呼叫 open_tcp_connection()；舊版回退至 create_connection() 或 __aenter__()
        hook_name = None
        if callable(getattr(inner, "open_tcp_connection", None)):
            hook_name = "open_tcp_connection"
        elif callable(getattr(inner, "create_connection", None)):
            hook_name = "create_connection"

        if hook_name is not None:
            raw_open = getattr(inner, hook_name)

            async def _paced_open(*c_args: Any, **c_kwargs: Any) -> Any:
                await self._pacer.wait()
                return await raw_open(*c_args, **c_kwargs)

            setattr(inner, hook_name, _paced_open)
        else:
            await self._pacer.wait()
        return await inner.__aenter__()

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        if self._inner is None:
            return False
        return await self._inner.__aexit__(exc_type, exc, tb)


def _attach_http_pacer_hooks(trace_config: Any, pacer: _RequestPacer) -> Any:
    """掛載 aiohttp TraceConfig 連線取得 hooks（新建與重用），涵蓋初始請求、自動 redirect 與內部重試。"""

    async def _on_conn_acquire(_session: Any, _ctx: Any, _params: Any) -> None:
        await pacer.wait()

    trace_config.on_connection_create_start.append(_on_conn_acquire)
    trace_config.on_connection_reuseconn.append(_on_conn_acquire)
    return trace_config


_SHARED_LIVE_PACER: _RequestPacer | None = None


def _get_shared_live_pacer() -> _RequestPacer:
    """回傳整個測試執行期間共用的節流器，確保跨測試案例仍維持最短間隔。"""
    global _SHARED_LIVE_PACER
    delay = _parse_request_delay(os.getenv("LIVE_ACGN_REQUEST_DELAY"), default=1.0)
    if _SHARED_LIVE_PACER is None or _SHARED_LIVE_PACER.delay_sec != delay:
        _SHARED_LIVE_PACER = _RequestPacer(delay)
    return _SHARED_LIVE_PACER


class TestLiveContractHelpers(unittest.IsolatedAsyncioTestCase):
    """離線驗證正式服契約測試的輔助函式與節流器（日常 CI 亦會執行）。"""

    def test_parse_request_delay_bounds_and_fallback(self) -> None:
        self.assertEqual(_parse_request_delay(None), 1.0)
        self.assertEqual(_parse_request_delay(""), 1.0)
        self.assertEqual(_parse_request_delay("invalid"), 1.0)
        self.assertEqual(_parse_request_delay("nan"), 1.0)
        self.assertEqual(_parse_request_delay("-2"), 0.0)
        self.assertEqual(_parse_request_delay("1.5"), 1.5)
        self.assertEqual(_parse_request_delay("99"), 10.0)

    def test_extract_begin_ms_formats(self) -> None:
        self.assertEqual(_extract_begin_ms(None), 0)
        self.assertEqual(_extract_begin_ms({"beginDate": {"$date": 1_700_000_000_000}}), 1_700_000_000_000)
        self.assertEqual(_extract_begin_ms({"beginDate": 1_700_000_000}), 1_700_000_000_000)
        self.assertEqual(_extract_begin_ms({"beginDate": 1_700_000_000_123}), 1_700_000_000_123)

    def test_has_settled_season_first_week_detection(self) -> None:
        now_ms = 1_700_000_000_000
        self.assertFalse(_has_settled_season([{"_id": "s1", "endDate": {"$date": now_ms + 86_400_000}}], now_ms))
        self.assertTrue(_has_settled_season([{"_id": "s1", "endDate": {"$date": now_ms - 1_000}}], now_ms))
        self.assertTrue(_has_settled_season([{"_id": "s2"}, {"_id": "s1"}], now_ms))

    def test_request_pacer_enforces_interval_across_event_loops(self) -> None:
        now = 100.0
        slept: list[float] = []

        def fake_clock() -> float:
            return now

        async def fake_sleep(sec: float) -> None:
            nonlocal now
            slept.append(round(sec, 4))
            now += sec

        pacer = _RequestPacer(1.5, clock=fake_clock, sleeper=fake_sleep)
        # 模擬兩個獨立測試案例（不同 asyncio event loop）共用同一個節流器
        asyncio.run(pacer.wait())
        now += 0.4
        asyncio.run(pacer.wait())
        now += 2.0
        asyncio.run(pacer.wait())
        self.assertEqual(slept, [1.1])

    async def test_paced_websocket_connect_paces_internal_redirect_loop(self) -> None:
        now = 50.0
        slept: list[float] = []
        attempts: list[int] = []

        def fake_clock() -> float:
            return now

        async def fake_sleep(sec: float) -> None:
            nonlocal now
            slept.append(round(sec, 4))
            now += sec

        # 若環境已安裝 websockets（如 GitHub Actions CI），同步驗證真實 connect 物件具備 open_tcp_connection()
        try:
            import websockets  # type: ignore[import-not-found]
        except ImportError:
            websockets = None
        if websockets is not None:
            real_conn = websockets.connect("wss://acgn-stock.com/websocket")
            self.assertTrue(
                callable(getattr(real_conn, "open_tcp_connection", None)),
                "websockets.connect 物件應具備 open_tcp_connection() 方法",
            )

        class _FakeRedirectingWSConnect:
            """模擬 websockets 17.x connect 內部對 3xx redirect 連續呼叫 open_tcp_connection()。"""

            def __init__(self, _uri: str) -> None:
                self._attempt = 0

            async def open_tcp_connection(self) -> str:
                nonlocal now
                self._attempt += 1
                attempts.append(self._attempt)
                now += 0.2
                return f"ws-hop-{self._attempt}"

            async def __aenter__(self) -> str:
                # 模擬初始連線 + 2 次內部自動 redirect
                last_ws = ""
                for _ in range(3):
                    last_ws = await self.open_tcp_connection()
                return last_ws

            async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
                return False

        pacer = _RequestPacer(1.2, clock=fake_clock, sleeper=fake_sleep)
        async with _PacedWebSocketConnect(
            pacer, _FakeRedirectingWSConnect, ("wss://acgn-stock.com/websocket",), {}
        ) as ws:
            self.assertEqual(ws, "ws-hop-3")

        self.assertEqual(attempts, [1, 2, 3])
        self.assertEqual(slept, [1.0, 1.0])

    async def test_real_websockets_connect_paces_http_302_redirect(self) -> None:
        try:
            import websockets  # type: ignore[import-not-found]
        except ImportError:
            self.skipTest("離線零依賴環境未安裝 websockets，略過真實 WebSocket redirect 整合測試")

        now = 400.0
        slept: list[float] = []

        def fake_clock() -> float:
            return now

        async def fake_sleep(sec: float) -> None:
            nonlocal now
            slept.append(round(sec, 4))
            now += sec

        async def _ws_target_handler(websocket: Any) -> None:
            await websocket.send("ok")

        async with websockets.serve(_ws_target_handler, "127.0.0.1", 0) as ws_server:
            target_port = ws_server.sockets[0].getsockname()[1]

            async def _redirect_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                nonlocal now
                try:
                    await reader.readuntil(b"\r\n\r\n")
                    now += 0.2
                    writer.write(
                        (
                            "HTTP/1.1 302 Found\r\n"
                            f"Location: ws://127.0.0.1:{target_port}/ws\r\n"
                            "Content-Length: 0\r\n"
                            "Connection: close\r\n\r\n"
                        ).encode("ascii")
                    )
                    await writer.drain()
                finally:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass

            redirect_server = await asyncio.start_server(_redirect_handler, "127.0.0.1", 0)
            redirect_port = redirect_server.sockets[0].getsockname()[1]
            pacer = _RequestPacer(1.5, clock=fake_clock, sleeper=fake_sleep)
            try:
                async with _PacedWebSocketConnect(
                    pacer,
                    websockets.connect,
                    (f"ws://127.0.0.1:{redirect_port}/start",),
                    {"open_timeout": 5.0},
                ) as ws:
                    msg = await ws.recv()
                    self.assertEqual(msg, "ok")
            finally:
                redirect_server.close()
                await redirect_server.wait_closed()

        # 驗證初始連線與 302 自動重導向連線各自觸發節流（共 1 次間隔等待 1.3s）
        self.assertEqual(slept, [1.3])

    async def test_http_trace_hooks_pace_redirects_and_internal_retries(self) -> None:
        now = 200.0
        slept: list[float] = []

        def fake_clock() -> float:
            return now

        async def fake_sleep(sec: float) -> None:
            nonlocal now
            slept.append(round(sec, 4))
            now += sec

        try:
            import aiohttp  # type: ignore[import-not-found]
        except ImportError:
            aiohttp = None

        if aiohttp is not None:
            trace = _attach_http_pacer_hooks(aiohttp.TraceConfig(), _RequestPacer(1.5, clock=fake_clock, sleeper=fake_sleep))
        else:
            class _FakeTraceConfig:
                def __init__(self) -> None:
                    self.on_connection_create_start: list[Any] = []
                    self.on_connection_reuseconn: list[Any] = []

            trace = _attach_http_pacer_hooks(_FakeTraceConfig(), _RequestPacer(1.5, clock=fake_clock, sleeper=fake_sleep))

        # 模擬 aiohttp ClientSession._request()：
        # 1) 初始請求（新建連線） -> 2) 遇 ClientOSError / ServerDisconnectedError 內部重試（新建連線）
        # -> 3) 收到 302 自動 redirect（重用連線）
        for cb in trace.on_connection_create_start:
            await cb(None, None, None)
        now += 0.3
        for cb in trace.on_connection_create_start:
            await cb(None, None, None)
        now += 0.5
        for cb in trace.on_connection_reuseconn:
            await cb(None, None, None)

        self.assertEqual(slept, [1.2, 1.0])

    async def test_real_aiohttp_session_paces_redirect_and_internal_retry(self) -> None:
        try:
            import aiohttp  # type: ignore[import-not-found]
        except ImportError:
            self.skipTest("離線零依賴環境未安裝 aiohttp，略過真實 ClientSession 重試整合測試")

        now = 300.0
        slept: list[float] = []
        conn_count = 0

        def fake_clock() -> float:
            return now

        async def fake_sleep(sec: float) -> None:
            nonlocal now
            slept.append(round(sec, 4))
            now += sec

        async def _handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            nonlocal conn_count, now
            conn_count += 1
            cid = conn_count
            try:
                if cid == 1:
                    # 1) 初始請求 /start -> 回傳 302 自動重導向至 /target 並保持 keep-alive
                    await reader.readuntil(b"\r\n\r\n")
                    now += 0.2
                    writer.write(
                        b"HTTP/1.1 302 Found\r\n"
                        b"Location: /target\r\n"
                        b"Content-Length: 0\r\n"
                        b"Connection: keep-alive\r\n\r\n"
                    )
                    await writer.drain()
                    # 2) 重用同一連線送出 /target 後立刻斷線，觸發 aiohttp 內部 ServerDisconnectedError 重試
                    await reader.readuntil(b"\r\n\r\n")
                    now += 0.3
                else:
                    # 3) aiohttp 內部重試建立新連線並成功取得 200 OK
                    await reader.readuntil(b"\r\n\r\n")
                    writer.write(
                        b"HTTP/1.1 200 OK\r\n"
                        b"Content-Length: 2\r\n"
                        b"Connection: close\r\n\r\n"
                        b"ok"
                    )
                    await writer.drain()
            finally:
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

        server = await asyncio.start_server(_handle_client, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        pacer = _RequestPacer(1.5, clock=fake_clock, sleeper=fake_sleep)
        trace = _attach_http_pacer_hooks(aiohttp.TraceConfig(), pacer)
        try:
            async with aiohttp.ClientSession(trace_configs=[trace]) as session:
                async with session.get(f"http://127.0.0.1:{port}/start") as resp:
                    body = await resp.text()
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(body, "ok")
        finally:
            server.close()
            await server.wait_closed()

        # 驗證 3 次實際連線取得（初始新建 + 302 重用 + 斷線內部重試新建）觸發 2 次節流等待
        self.assertGreaterEqual(conn_count, 2)
        self.assertEqual(slept, [1.3, 1.2])


@unittest.skipUnless(_RUN_LIVE, "需設定 RUN_LIVE_ACGN_API=1 才執行正式服 Meteor DDP RPC 整合測試")
class TestLiveMeteorDDPRPC(unittest.IsolatedAsyncioTestCase):
    """對正式服 acgn-stock.com 與歷史博物館驗證 API 契約與端到端圖表渲染。"""

    async def asyncSetUp(self) -> None:
        import ddp_client
        from ddp_client import ACGNStockClient

        pacer = _get_shared_live_pacer()
        raw_ws_connect = ddp_client.websockets.connect

        def _paced_ws_connect(*args: Any, **kwargs: Any) -> _PacedWebSocketConnect:
            return _PacedWebSocketConnect(pacer, raw_ws_connect, args, kwargs)

        # 攔截底層 websockets.connect 並包裝內部 open_tcp_connection()，
        # 確保包含 DDP 重試與 WebSocket 自動 redirect 在內的每一次連線皆遵守跨測試節流
        ws_patcher = mock.patch.object(ddp_client.websockets, "connect", side_effect=_paced_ws_connect)
        ws_patcher.start()
        self.addCleanup(ws_patcher.stop)

        class _PacedACGNStockClient(ACGNStockClient):
            """透過 aiohttp.TraceConfig 連線取得 hooks 在初始請求、自動 redirect 與內部重試前套用跨測試節流。"""

            async def _get_http(self) -> Any:
                if self._http_session is None or self._http_session.closed:
                    trace_config = _attach_http_pacer_hooks(ddp_client.aiohttp.TraceConfig(), pacer)
                    self._http_session = ddp_client.aiohttp.ClientSession(
                        timeout=ddp_client.aiohttp.ClientTimeout(total=self.timeout),
                        trace_configs=[trace_config],
                    )
                return self._http_session

        self.client = _PacedACGNStockClient(timeout=20.0)

    async def asyncTearDown(self) -> None:
        await self.client.close()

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

    async def test_live_end_to_end_line_chart_rendering(self) -> None:
        from acgnbot.charts import CHART_TIMEFRAME_PRESETS, build_company_chart_message

        cur_round = await self.client.get_current_round(use_cache=False)
        begin_ms = _extract_begin_ms(cur_round)
        season_begin = begin_ms if begin_ms > 0 else None
        preset = CHART_TIMEFRAME_PRESETS["season"]
        candidates = await self._resolve_candidate_companies()

        line_comp: dict[str, Any] | None = None
        for comp in candidates:
            pts = await self.client.get_company_price_history(
                str(comp["_id"]),
                begin_ms=season_begin,
                hours=int(preset["hours"]),
                use_cache=False,
            )
            if pts:
                line_comp = comp
                break

        if line_comp is None:
            self.skipTest("候選活躍公司在本季目前均無可用股價資料，略過折線圖渲染驗證")

        emb, f = await build_company_chart_message(
            self.client, line_comp, chart_type="line", timeframe="season", use_cache=True
        )
        try:
            png = f.fp.read()
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertTrue(bool(emb.title))
        finally:
            f.close()

    async def test_live_end_to_end_candlestick_chart_rendering(self) -> None:
        from acgnbot.charts import CHART_TIMEFRAME_PRESETS, build_company_chart_message

        cur_round = await self.client.get_current_round(use_cache=False)
        begin_ms = _extract_begin_ms(cur_round)
        season_begin = begin_ms if begin_ms > 0 else None
        preset = CHART_TIMEFRAME_PRESETS["season"]
        candidates = await self._resolve_candidate_companies()

        candle_comp: dict[str, Any] | None = None
        for comp in candidates:
            bars = await self.client.get_company_candlesticks(
                str(comp["_id"]),
                unit_time_sec=int(preset["unit_time_sec"]),
                begin_ms=season_begin,
                count=int(preset["count"]),
                use_cache=False,
            )
            if bars:
                candle_comp = comp
                break

        if candle_comp is None:
            self.skipTest("候選活躍公司在本季目前均無可用 K 線資料，略過 K 線圖渲染驗證")

        emb, f = await build_company_chart_message(
            self.client, candle_comp, chart_type="candlestick", timeframe="season", use_cache=True
        )
        try:
            png = f.fp.read()
            self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertTrue(bool(emb.title))
        finally:
            f.close()

    async def test_live_season_report_contract(self) -> None:
        seasons = await self.client.get_recent_seasons(use_cache=False)
        self.assertIsInstance(seasons, list)
        self.assertGreater(len(seasons), 0, "正式服 currentSeason 未回傳任何商業季度")
        first = seasons[0]
        self.assertIsInstance(first, dict)
        self.assertTrue(str(first.get("_id") or "").strip(), f"季度資料缺少 _id: {first!r}")
        self.assertGreater(_extract_begin_ms(first), 1_500_000_000_000, f"無效的季度 beginDate: {first!r}")

        # 重用剛取得的 seasons 快取，避免重複訂閱 currentSeason，僅對季報進行實際 DDP 查詢
        season, report = await self.client.get_latest_season_report(use_cache=True)
        self.assertIsInstance(season, dict, "get_latest_season_report() 未回傳有效季度資訊")
        self.assertIsInstance(report, dict)

        expected_keys = ("price", "profit", "value", "capital", "wealth")
        for key in expected_keys:
            self.assertIn(key, report, f"季報缺少必要排行榜鍵值: {key}")
            self.assertIsInstance(report[key], list, f"季報 {key} 應為 list")

        if not any(report[key] for key in expected_keys):
            if not _has_settled_season(seasons, int(time.time() * 1000)):
                self.skipTest("目前處於新賽季首週（尚無已結算商業季度），略過季報排行榜非空斷言")
            self.fail("正式服已有已結算商業季度，但五張季報排行榜皆為空")

        for key in ("price", "profit", "value", "capital"):
            for row in report[key][:5]:
                self.assertIsInstance(row, dict)
                self.assertTrue(
                    str(row.get("companyId") or "").strip(),
                    f"季報 {key} 項目缺少 companyId: {row!r}",
                )

        for row in report["wealth"][:5]:
            self.assertIsInstance(row, dict)
            self.assertTrue(
                str(row.get("userId") or "").strip(),
                f"季報 wealth 項目缺少 userId: {row!r}",
            )

    async def test_live_museum_contract(self) -> None:
        rounds = await self.client.get_museum_rounds(use_cache=False)
        self.assertIsInstance(rounds, list)
        self.assertGreater(len(rounds), 0, "歷史博物館 sites.ts 未解析出任何有效賽季")

        latest = rounds[0]
        self.assertIsInstance(latest, dict)
        round_key = str(latest.get("round") or "")
        self.assertRegex(round_key, r"^round\d+$", f"異常的博物館賽季鍵值: {latest!r}")
        self.assertGreater(int(latest.get("num") or 0), 0)
        self.assertTrue(str(latest.get("title") or "").strip())

        companies = await self.client.get_museum_round_companies(round_key, use_cache=False)
        self.assertIsInstance(companies, list)
        self.assertGreater(len(companies), 0, f"歷史博物館 {round_key} 未回傳任何公司資料")
        for item in companies[:5]:
            self.assertIsInstance(item, dict)
            cid = str(item.get("_id") or item.get("companyId") or "").strip()
            self.assertTrue(cid, f"歷史博物館公司缺少 _id / companyId: {item!r}")
            self.assertTrue(
                str(item.get("companyName") or "").strip(),
                f"歷史博物館公司缺少 companyName: {item!r}",
            )


if __name__ == "__main__":
    unittest.main()
