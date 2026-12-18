"""歷史博物館趣味功能模組（/museum_history、/museum_career、/museum_gacha）單元測試。"""

from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tests.test_reliability import _install_minimal_stubs

_install_minimal_stubs()

import acgnbot.museum_fun as museum_fun_mod  # noqa: E402
from acgnbot.museum_fun import (  # noqa: E402
    GACHA_MODE_ALL,
    GACHA_MODE_TOP3,
    MuseumGachaView,
    build_museum_career_message,
    build_museum_history_message,
    collect_museum_company_chronicle,
    collect_museum_company_chronicle_with_status,
    collect_museum_player_career,
    draw_museum_gacha,
)


def _make_sample_rounds() -> list[dict]:
    return [
        {"round": "round02", "num": 2, "title": "第 2 期（2018）"},
        {"round": "round01", "num": 1, "title": "第 1 期（2017）"},
    ]


def _make_fake_api() -> SimpleNamespace:
    companies_by_round = {
        "round01": [
            {
                "_id": "c_miku_1",
                "companyName": "初音未來",
                "lastPrice": 2000,
                "totalRelease": 1000,
                "totalValue": 2_000_000,
                "profit": 500_000,
                "capital": 1_000_000,
                "chairman": "u_alice",
                "manager": "u_bob",
                "founder": "u_alice",
                "pictureSmall": "https://img.example/miku1.png",
                "isSeal": False,
            },
            {
                "_id": "c_rem_1",
                "companyName": "雷姆",
                "lastPrice": 1500,
                "totalRelease": 1000,
                "totalValue": 1_500_000,
                "profit": 800_000,
                "capital": 900_000,
                "chairman": "u_bob",
                "manager": "u_alice",
                "founder": "u_bob",
                "isSeal": False,
            },
            {
                "_id": "c_seal_1",
                "companyName": "被查封角",
                "lastPrice": 9999,
                "totalRelease": 1000,
                "totalValue": 9_999_000,
                "profit": 100,
                "capital": 100,
                "isSeal": True,
            },
            {
                "_id": "c_c1",
                "companyName": "路人甲",
                "lastPrice": 300,
                "totalRelease": 500,
                "totalValue": 150_000,
                "profit": 50_000,
                "capital": 200_000,
                "isSeal": False,
            },
            {
                "_id": "c_c2",
                "companyName": "路人乙",
                "lastPrice": 100,
                "totalRelease": 500,
                "totalValue": 50_000,
                "profit": 10_000,
                "capital": 100_000,
                "isSeal": False,
            },
        ],
        "round02": [
            {
                "_id": "c_miku_2",
                "companyName": "初音未來",
                "lastPrice": 3500,
                "totalRelease": 1200,
                "totalValue": 4_200_000,
                "profit": 900_000,
                "capital": 1_500_000,
                "chairman": "u_alice",
                "manager": "u_alice",
                "founder": "u_alice",
                "pictureBig": "https://img.example/miku2.png",
                "isSeal": False,
            },
            {
                "_id": "c_rem_2",
                "companyName": "雷姆",
                "lastPrice": 1800,
                "totalRelease": 1000,
                "totalValue": 1_800_000,
                "profit": 600_000,
                "capital": 1_000_000,
                "chairman": "u_charlie",
                "manager": "u_bob",
                "founder": "u_charlie",
                "isSeal": False,
            },
        ],
    }

    users_by_round = {
        "round01": {"u_alice": "Alice", "u_bob": "Bob", "u_officer_only": "OfficerOnly"},
        "round02": {"u_alice": "Alice", "u_bob": "Bob", "u_charlie": "Charlie"},
    }

    wealth_by_round = {
        "round01": {
            "seasonId": "s1",
            "url": "https://museum.acgn-stock.com/round01/seasonalReport/",
            "rows": [
                {"userId": "u_alice", "name": "Alice", "totalWealth": 5_000_000, "stocksValue": 4_000_000, "money": 1_000_000},
                {"userId": "u_bob", "name": "Bob", "totalWealth": 2_000_000, "stocksValue": 1_500_000, "money": 500_000},
            ],
        },
        "round02": {
            "seasonId": "s2",
            "url": "https://museum.acgn-stock.com/round02/seasonalReport/",
            "rows": [
                {"userId": "u_bob", "name": "Bob", "totalWealth": 8_000_000, "stocksValue": 6_000_000, "money": 2_000_000},
                {"userId": "u_alice", "name": "Alice", "totalWealth": 7_200_000, "stocksValue": 6_200_000, "money": 1_000_000},
            ],
        },
    }

    details_by_key = {
        ("round01", "u_alice"): {
            "wealth": {"money": 1_000_000, "isInVacation": False},
            "stocks": [
                {"companyId": "c_miku_1", "companyName": "初音未來", "stocks": 800, "isSeal": False},
                {"companyId": "c_rem_1", "companyName": "雷姆", "stocks": 200, "isSeal": False},
            ],
        },
        ("round02", "u_alice"): {
            "wealth": {"money": 1_000_000, "isInVacation": False},
            "stocks": [
                {"companyId": "c_miku_2", "companyName": "初音未來", "stocks": 1200, "isSeal": False},
            ],
        },
    }

    async def get_museum_round_companies(rkey: str, use_cache: bool = True):
        return companies_by_round.get(rkey, [])

    async def get_museum_round_users(rkey: str, use_cache: bool = True):
        return users_by_round.get(rkey, {})

    async def get_museum_round_wealth_rank(rkey: str, use_cache: bool = True):
        return wealth_by_round.get(rkey, {"rows": []})

    async def get_museum_player_detail(rkey: str, uid: str, use_cache: bool = True):
        return details_by_key.get((rkey, uid), {"wealth": {}, "stocks": []})

    return SimpleNamespace(
        get_museum_round_companies=get_museum_round_companies,
        get_museum_round_users=get_museum_round_users,
        get_museum_round_wealth_rank=get_museum_round_wealth_rank,
        get_museum_player_detail=get_museum_player_detail,
    )


class TestMuseumFunFeatures(unittest.IsolatedAsyncioTestCase):
    async def test_company_chronicle_collect_and_build(self) -> None:
        api = _make_fake_api()
        rounds = _make_sample_rounds()

        hist = await collect_museum_company_chronicle(api, rounds, "初音未來")
        self.assertEqual([h["round"] for h in hist], ["round01", "round02"])
        self.assertEqual(hist[0]["value_rank"], 1)
        self.assertEqual(hist[0]["price_rank"], 1)
        self.assertEqual(hist[0]["profit_rank"], 2)
        self.assertEqual(hist[1]["value_rank"], 1)

        embed, file = await build_museum_history_message(api, rounds, "初音未來")
        self.assertIn("初音未來", embed.title)
        self.assertIn("歷屆身價編年史", embed.title)
        self.assertIn("跨季傳奇霸主", embed.description)
        self.assertEqual(file.filename, "museum_history.png")
        thumb_url = embed.thumbnail.url if hasattr(embed, "thumbnail") else getattr(embed, "thumbnail_url", None)
        if thumb_url is not None:
            self.assertEqual(thumb_url, "https://img.example/miku2.png")

    async def test_company_chronicle_missing_raises(self) -> None:
        api = _make_fake_api()
        with self.assertRaises(ValueError):
            await build_museum_history_message(api, _make_sample_rounds(), "不存在的角色")

    async def test_player_career_collect_and_build(self) -> None:
        api = _make_fake_api()
        rounds = _make_sample_rounds()

        career = await collect_museum_player_career(api, rounds, "u_alice", player_name="Alice")
        self.assertEqual(career["seasons_count"], 2)
        self.assertEqual(career["ranked_count"], 2)
        self.assertEqual(career["best_rank"], 1)
        self.assertEqual(career["top1_count"], 1)
        self.assertEqual(career["top3_count"], 2)
        self.assertEqual(career["chairman_count"], 2)
        self.assertEqual(career["manager_count"], 2)
        self.assertEqual(career["founder_count"], 2)
        self.assertEqual(career["favorite_stocks"][0][0], "初音未來")
        self.assertEqual(career["favorite_stocks"][0][1], 2)
        self.assertEqual(career["favorite_stocks"][0][2], 1200)

        embed, file = await build_museum_career_message(api, rounds, "u_alice", player_name="Alice")
        self.assertIn("Alice", embed.title)
        self.assertIn("歷屆生涯戰績牆", embed.title)
        self.assertIsNotNone(file)
        assert file is not None
        self.assertEqual(file.filename, "museum_career.png")
        fields_text = "\n".join(
            f"{f['name']}\n{f['value']}" if isinstance(f, dict) else f"{f.name}\n{f.value}"
            for f in embed.fields
        )
        self.assertIn("初音未來", fields_text)
        self.assertIn("董事長", fields_text)

    async def test_player_career_officer_only_without_wealth_rank(self) -> None:
        api = _make_fake_api()
        rounds = _make_sample_rounds()
        embed, file = await build_museum_career_message(api, rounds, "u_charlie", player_name="Charlie")
        self.assertIn("Charlie", embed.title)
        self.assertIsNone(file)

    async def test_player_career_missing_raises(self) -> None:
        api = _make_fake_api()
        with self.assertRaises(ValueError):
            await build_museum_career_message(api, _make_sample_rounds(), "u_nobody", player_name="Nobody")

    async def test_gacha_draw_all_and_top3_modes(self) -> None:
        api = _make_fake_api()
        rounds = _make_sample_rounds()

        # 驗證多次抽卡絕不抽到被查封公司
        rng = random.Random(42)
        for _ in range(15):
            embed, meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=rng)
            self.assertNotEqual(meta["company_name"], "被查封角")
            self.assertIn(meta["company_name"], embed.title)
            self.assertEqual(meta["mode"], GACHA_MODE_ALL)

        # 驗證 top3 模式必為該屆前 3 名（市值／股價／營利任一 <= 3）
        rng_top3 = random.Random(7)
        for _ in range(15):
            embed, meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_TOP3, rng=rng_top3)
            self.assertLessEqual(
                min(meta["value_rank"], meta["price_rank"], meta["profit_rank"]),
                3,
            )
            self.assertEqual(meta["mode"], GACHA_MODE_TOP3)
            self.assertIn("隨機賽季三強池（先抽賽季再抽三強）", embed.description)

    async def test_gacha_view_owner_guard_and_buttons(self) -> None:
        api = _make_fake_api()
        fake_bot = SimpleNamespace(api=api)
        old_bot = museum_fun_mod.bot
        museum_fun_mod.install(bot=fake_bot)  # type: ignore[arg-type]
        try:
            view = MuseumGachaView(
                owner_id=12345,
                rounds=_make_sample_rounds(),
                mode=GACHA_MODE_ALL,
                last_company_name="初音未來",
            )
            self.assertEqual(view.toggle_mode_btn.label, "🏆 切換：僅抽三強")

            # 非發起者被拒絕
            other_inter = SimpleNamespace(
                user=SimpleNamespace(id=99999),
                response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
                edit_original_response=AsyncMock(),
            )
            await view.redraw_btn.callback(other_inter)
            other_inter.response.send_message.assert_awaited_once()
            self.assertTrue(other_inter.response.send_message.call_args.kwargs.get("ephemeral"))

            # 發起者切換卡池成功
            owner_inter = SimpleNamespace(
                user=SimpleNamespace(id=12345),
                response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
                edit_original_response=AsyncMock(),
            )
            await view.toggle_mode_btn.callback(owner_inter)
            self.assertEqual(view.mode, GACHA_MODE_TOP3)
            self.assertEqual(view.toggle_mode_btn.label, "🎲 切換：全角色池")
            owner_inter.edit_original_response.assert_awaited_once()

            # 重設冷卻後點「歷屆身價走勢」會私密送出編年史圖表
            view._last_click_ts = 0.0
            view.last_company_name = "初音未來"
            hist_inter = SimpleNamespace(
                user=SimpleNamespace(id=12345),
                response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
                followup=SimpleNamespace(send=AsyncMock()),
            )
            await view.history_btn.callback(hist_inter)
            hist_inter.followup.send.assert_awaited_once()
            sent_kwargs = hist_inter.followup.send.call_args.kwargs
            self.assertTrue(sent_kwargs.get("ephemeral"))
            self.assertEqual(sent_kwargs["file"].filename, "museum_history.png")
        finally:
            museum_fun_mod.install(bot=old_bot)


    async def test_player_career_favorite_stocks_scans_all_seasons(self) -> None:
        rounds = [{"round": f"round{i:02d}", "num": i, "title": f"第 {i} 期"} for i in range(8, 0, -1)]

        async def get_companies(rkey: str, use_cache: bool = True):
            return []

        async def get_wealth(rkey: str, use_cache: bool = True):
            return {
                "rows": [
                    {"userId": "u_veteran", "name": "Veteran", "totalWealth": 1_000_000, "stocksValue": 800_000, "money": 200_000}
                ]
            }

        async def get_detail(rkey: str, uid: str, use_cache: bool = True):
            return {
                "wealth": {"money": 200_000, "isInVacation": False},
                "stocks": [{"companyId": "c_miku", "companyName": "初音未來", "stocks": 100, "isSeal": False}],
            }

        api = SimpleNamespace(
            get_museum_round_companies=get_companies,
            get_museum_round_wealth_rank=get_wealth,
            get_museum_player_detail=get_detail,
        )
        career = await collect_museum_player_career(api, rounds, "u_veteran", player_name="Veteran")
        self.assertEqual(career["sampled_stock_rounds"], 8)
        self.assertEqual(career["favorite_stocks"][0][0], "初音未來")
        self.assertEqual(career["favorite_stocks"][0][1], 8)
        embed, _ = await build_museum_career_message(api, rounds, "u_veteran", player_name="Veteran")
        fields_text = "\n".join(
            f"{f['name']}\n{f['value']}" if isinstance(f, dict) else f"{f.name}\n{f.value}"
            for f in embed.fields
        )
        self.assertIn("全 8 屆持股統計", fields_text)

    async def test_company_chronicle_partial_and_total_failure(self) -> None:
        rounds = _make_sample_rounds()

        async def flaky_companies(rkey: str, use_cache: bool = True):
            if rkey == "round02":
                raise RuntimeError("museum timeout")
            return [
                {
                    "_id": "c_miku_1",
                    "companyName": "初音未來",
                    "lastPrice": 2000,
                    "totalRelease": 1000,
                    "totalValue": 2_000_000,
                    "profit": 500_000,
                    "isSeal": False,
                }
            ]

        api_partial = SimpleNamespace(get_museum_round_companies=flaky_companies)
        res = await collect_museum_company_chronicle_with_status(api_partial, rounds, "初音未來")
        self.assertEqual(res["status"], "partial")
        self.assertEqual(res["total_rounds"], 2)
        self.assertEqual(res["succeeded_rounds"], 1)
        self.assertEqual(res["failed_rounds"], ["R2"])

        embed, file = await build_museum_history_message(api_partial, rounds, "初音未來")
        self.assertEqual(file.filename, "museum_history.png")
        self.assertIn("部分賽季資料請求失敗", embed.description)
        self.assertIn("R2", embed.description)

        async def all_fail_companies(rkey: str, use_cache: bool = True):
            raise RuntimeError("museum down")

        api_fail = SimpleNamespace(get_museum_round_companies=all_fail_companies)
        with self.assertRaisesRegex(ValueError, "資料請求失敗"):
            await build_museum_history_message(api_fail, rounds, "初音未來")

    async def test_player_career_partial_and_total_failure(self) -> None:
        rounds = _make_sample_rounds()

        async def flaky_wealth(rkey: str, use_cache: bool = True):
            if rkey == "round02":
                raise RuntimeError("wealth timeout")
            return {
                "rows": [
                    {"userId": "u_alice", "name": "Alice", "totalWealth": 5_000_000, "stocksValue": 4_000_000, "money": 1_000_000}
                ]
            }

        async def ok_companies(rkey: str, use_cache: bool = True):
            return []

        async def ok_detail(rkey: str, uid: str, use_cache: bool = True):
            return {"wealth": {}, "stocks": []}

        api_partial = SimpleNamespace(
            get_museum_round_wealth_rank=flaky_wealth,
            get_museum_round_companies=ok_companies,
            get_museum_player_detail=ok_detail,
        )
        career = await collect_museum_player_career(api_partial, rounds, "u_alice", player_name="Alice")
        self.assertEqual(career["status"], "partial")
        self.assertEqual(career["failed_rounds"], ["R2"])
        self.assertEqual(career["succeeded_rounds"], 1)

        embed, _ = await build_museum_career_message(api_partial, rounds, "u_alice", player_name="Alice")
        self.assertIn("部分賽季資料請求失敗", embed.description)

        async def all_fail_wealth(rkey: str, use_cache: bool = True):
            raise RuntimeError("wealth down")

        async def all_fail_companies(rkey: str, use_cache: bool = True):
            raise RuntimeError("companies down")

        api_fail = SimpleNamespace(
            get_museum_round_wealth_rank=all_fail_wealth,
            get_museum_round_companies=all_fail_companies,
        )
        with self.assertRaisesRegex(ValueError, "資料請求失敗"):
            await build_museum_career_message(api_fail, rounds, "u_alice", player_name="Alice")

    async def test_effective_total_value_fallback_consistent_in_chronicle_and_gacha(self) -> None:
        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]
        companies = [
            # totalValue 缺漏（0），但 lastPrice * totalRelease = 5,000,000，應為市值 #1
            {
                "_id": "c_fallback",
                "companyName": "無市值欄位王者",
                "lastPrice": 5000,
                "totalRelease": 1000,
                "totalValue": 0,
                "profit": 100,
                "isSeal": False,
            },
            {
                "_id": "c_other1",
                "companyName": "一般公司一",
                "lastPrice": 1000,
                "totalRelease": 1000,
                "totalValue": 1_000_000,
                "profit": 900,
                "isSeal": False,
            },
            {
                "_id": "c_other2",
                "companyName": "一般公司二",
                "lastPrice": 800,
                "totalRelease": 1000,
                "totalValue": 800_000,
                "profit": 800,
                "isSeal": False,
            },
            {
                "_id": "c_other3",
                "companyName": "一般公司三",
                "lastPrice": 700,
                "totalRelease": 1000,
                "totalValue": 700_000,
                "profit": 700,
                "isSeal": False,
            },
        ]

        async def get_companies(rkey: str, use_cache: bool = True):
            return companies

        api = SimpleNamespace(get_museum_round_companies=get_companies)
        chronicle = await collect_museum_company_chronicle_with_status(api, rounds, "無市值欄位王者")
        self.assertEqual(chronicle["history"][0]["value_rank"], 1)
        self.assertEqual(chronicle["history"][0]["total_value"], 5_000_000.0)

        rng = random.Random(1)
        seen_fallback = False
        for _ in range(25):
            _, meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_TOP3, rng=rng)
            if meta["company_name"] == "無市值欄位王者":
                self.assertEqual(meta["value_rank"], 1)
                seen_fallback = True
                break
        self.assertTrue(seen_fallback)

    async def test_gacha_fallback_past_8_empty_or_failing_rounds(self) -> None:
        rounds = [{"round": f"round{i:02d}", "num": i, "title": f"第 {i} 期"} for i in range(1, 11)]

        async def sparse_companies(rkey: str, use_cache: bool = True):
            if rkey == "round10":
                return [
                    {
                        "_id": "c_last",
                        "companyName": "第十屆倖存者",
                        "lastPrice": 1200,
                        "totalRelease": 500,
                        "totalValue": 600_000,
                        "profit": 100_000,
                        "isSeal": False,
                    }
                ]
            if rkey in ("round01", "round02", "round03"):
                raise RuntimeError("transient error")
            return []

        api_sparse = SimpleNamespace(get_museum_round_companies=sparse_companies)
        # 即使前 9 個被抽到的賽季全空或失敗，仍應後備查到第 10 個有效賽季
        embed, meta = await draw_museum_gacha(api_sparse, rounds, mode=GACHA_MODE_ALL, rng=random.Random(3))
        self.assertEqual(meta["company_name"], "第十屆倖存者")
        self.assertIn("第十屆倖存者", embed.title)

        async def all_fail(rkey: str, use_cache: bool = True):
            raise RuntimeError("all down")

        api_fail = SimpleNamespace(get_museum_round_companies=all_fail)
        with self.assertRaisesRegex(ValueError, "資料請求失敗"):
            await draw_museum_gacha(api_fail, rounds, mode=GACHA_MODE_ALL, rng=random.Random(3))

    async def test_real_ddp_client_strict_museum_getters_detect_http_failure(self) -> None:
        import html as _html
        import json as _json
        from ddp_client import ACGNStockClient, MUSEUM_BASE_URL

        client = ACGNStockClient(cache_ttl=0)
        try:
            async def fake_get_http():
                return object()

            client._get_http = fake_get_http  # type: ignore[method-assign]

            wealth_props = _html.escape(
                _json.dumps(
                    {
                        "rankUserWealthData": [
                            1,
                            [
                                [
                                    0,
                                    {
                                        "seasonId": [0, "s1"],
                                        "userId": [0, "u_alice"],
                                        "name": [0, "Alice"],
                                        "totalWealth": [0, 5_000_000],
                                        "stocksValue": [0, 4_000_000],
                                        "money": [0, 1_000_000],
                                    },
                                ]
                            ],
                        ]
                    }
                ),
                quote=True,
            )
            detail_html = (
                "<div>上季度財富統計：$5,000,000</div>"
                "<div>帳號當前餘額：$1,000,000</div>"
                f'<astro-island component-url="/_astro/StockList.js" props="{_html.escape(_json.dumps({"data": [1, [[0, {"companyId": [0, "c1"], "companyName": [0, "初音未來"], "stocks": [0, 100], "isSeal": [0, False]}]]]}), quote=True)}"></astro-island>'
            )

            fail_modes: dict[str, bool] = {"r2_wealth": True, "r2_users": False, "r1_detail": False}

            async def fake_fetch(session, url, **kwargs):
                if "/round02/seasonalReport/" in url and fail_modes["r2_wealth"]:
                    return (None, None)
                if "/round02/json/user-data.js" in url and fail_modes["r2_users"]:
                    return (None, None)
                if "/round01/accountInfo/u_alice/" in url and fail_modes["r1_detail"]:
                    return (None, None)
                if url.endswith("/round01/seasonalReport/"):
                    return ('<meta http-equiv="refresh" content="0;url=/round01/seasonalReport/s1/">', url)
                if url.endswith("/round01/seasonalReport/s1/"):
                    return (f'<astro-island props="{wealth_props}"></astro-island>', url)
                if url.endswith("/round02/seasonalReport/"):
                    return ('<meta http-equiv="refresh" content="0;url=/round02/seasonalReport/s2/">', url)
                if url.endswith("/round02/seasonalReport/s2/"):
                    return ('<astro-island props="{}"></astro-island>', url)
                if "/json/user-data.js" in url:
                    return ('export const data = [{"i": "u_alice", "n": "Alice"}];', url)
                if "/json/company-list-data.js" in url:
                    return ("export const data = [];", url)
                if "/accountInfo/u_alice/" in url:
                    return (detail_html, url)
                return (None, None)

            client._fetch_museum_text_safe = fake_fetch  # type: ignore[method-assign]

            # 1) 預設介面維持向後相容：失敗回傳空哨兵
            w_empty = await client.get_museum_round_wealth_rank("round02", use_cache=False)
            self.assertEqual(w_empty["rows"], [])
            self.assertEqual(w_empty["seasonId"], "")
            self.assertEqual(w_empty["url"], f"{MUSEUM_BASE_URL}/round02/seasonalReport/")

            # 2) 嚴格介面在 HTTP 失敗（_fetch_museum_text_safe 回傳 None）時拋出 RuntimeError
            with self.assertRaises(RuntimeError):
                await client.get_museum_round_wealth_rank_strict("round02", use_cache=False)

            # 3) 玩家生涯透過真實 ACGNStockClient 偵測 R2 財富榜請求失敗，不再靜默回報 complete
            rounds = _make_sample_rounds()
            career = await collect_museum_player_career(client, rounds, "u_alice", player_name="Alice")
            self.assertEqual(career["status"], "partial")
            self.assertEqual(career["failed_rounds"], ["R2"])
            self.assertEqual(career["succeeded_rounds"], 1)

            embed, _ = await build_museum_career_message(client, rounds, "u_alice", player_name="Alice")
            self.assertIn("部分賽季資料請求失敗", embed.description)
            self.assertIn("R2", embed.description)

            # 4) R2 財富榜無名次時，改查 user-data.js 失敗也要標記 partial
            fail_modes["r2_wealth"] = False
            fail_modes["r2_users"] = True
            client.clear_museum_cache(include_disk=False)
            self.assertEqual(await client.get_museum_round_users("round02", use_cache=False), {})
            with self.assertRaises(RuntimeError):
                await client.get_museum_round_users_strict("round02", use_cache=False)
            career_u = await collect_museum_player_career(client, rounds, "u_alice", player_name="Alice")
            self.assertEqual(career_u["status"], "partial")
            self.assertEqual(career_u["failed_rounds"], ["R2"])

            # 5) 玩家詳情頁在抓取常駐愛股時失敗，也要標記 partial 且記錄 failed_stock_rounds
            fail_modes["r2_users"] = False
            fail_modes["r1_detail"] = True
            client.clear_museum_cache(include_disk=False)
            self.assertEqual(
                await client.get_museum_player_detail("round01", "u_alice", use_cache=False),
                {"stocks": [], "wealth": {}},
            )
            with self.assertRaises(RuntimeError):
                await client.get_museum_player_detail_strict("round01", "u_alice", use_cache=False)
            career_d = await collect_museum_player_career(client, rounds, "u_alice", player_name="Alice")
            self.assertEqual(career_d["status"], "partial")
            self.assertIn("R1", career_d["failed_stock_rounds"])
            self.assertIn("R1", career_d["failed_rounds"])
        finally:
            await client.close()

    async def test_corrupted_non_dict_company_entry_marks_partial(self) -> None:
        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def corrupted_companies(rkey: str, use_cache: bool = True):
            return [
                "corrupted-entry",
                {
                    "_id": "c_miku",
                    "companyName": "初音未來",
                    "lastPrice": 2000,
                    "totalRelease": 1000,
                    "totalValue": 2_000_000,
                    "profit": 500_000,
                    "isSeal": False,
                    "chairman": "u_alice",
                },
            ]

        async def ok_wealth(rkey: str, use_cache: bool = True):
            return {
                "rows": [
                    {"userId": "u_alice", "name": "Alice", "totalWealth": 5_000_000, "stocksValue": 4_000_000, "money": 1_000_000}
                ]
            }

        async def ok_detail(rkey: str, uid: str, use_cache: bool = True):
            return {"wealth": {}, "stocks": []}

        api = SimpleNamespace(
            get_museum_round_companies=corrupted_companies,
            get_museum_round_wealth_rank=ok_wealth,
            get_museum_player_detail=ok_detail,
        )
        chronicle = await collect_museum_company_chronicle_with_status(api, rounds, "初音未來")
        self.assertEqual(len(chronicle["history"]), 1)
        self.assertEqual(chronicle["status"], "partial")
        self.assertEqual(chronicle["failed_rounds"], ["R1"])

        career = await collect_museum_player_career(api, rounds, "u_alice", player_name="Alice")
        self.assertEqual(career["chairman_count"], 1)
        self.assertEqual(career["status"], "partial")
        self.assertEqual(career["failed_rounds"], ["R1"])

    async def test_gacha_embed_discloses_two_stage_sampling_rule(self) -> None:
        rounds = _make_sample_rounds()
        api = _make_fake_api()
        embed, _ = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=random.Random(1))
        self.assertIn("先抽賽季再抽角色", embed.description)
        footer_text = embed.footer.get("text", "") if isinstance(embed.footer, dict) else (embed.footer.text or "")
        self.assertIn("先隨機選賽季", footer_text)

if __name__ == "__main__":
    unittest.main()
