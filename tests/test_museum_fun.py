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
    MuseumCareerSelectView,
    MuseumGachaView,
    resolve_museum_career_candidates,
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
                    empty_w_props = _html.escape(_json.dumps({"rankUserWealthData": [1, []]}), quote=True)
                    return (f'<astro-island props="{empty_w_props}"></astro-island>', url)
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

    async def test_real_ddp_client_http_200_malformed_and_missing_structures_not_cached(self) -> None:
        import html as _html
        import json as _json
        from ddp_client import ACGNStockClient

        client = ACGNStockClient(cache_ttl=0)
        try:
            async def fake_get_http():
                return object()

            client._get_http = fake_get_http  # type: ignore[method-assign]

            empty_stocklist_props = _html.escape(_json.dumps({"data": [1, []]}), quote=True)
            valid_empty_detail_html = (
                "<div>上季度財富統計：$0</div>"
                f'<astro-island component-url="/_astro/StockList.js" props="{empty_stocklist_props}"></astro-island>'
            )

            responses: dict[str, tuple[str | None, str | None]] = {
                "users_bad": ('export const data = [{"i": "u1", "n": "Alice"}, {"bad": 1}];', "https://museum.acgn-stock.com/round01/json/user-data.js"),
                "wealth_index": ('<meta http-equiv="refresh" content="0;url=/round01/seasonalReport/s1/">', "https://museum.acgn-stock.com/round01/seasonalReport/"),
                "wealth_missing": ('<astro-island props="{}"></astro-island>', "https://museum.acgn-stock.com/round01/seasonalReport/s1/"),
                "detail_empty": ("   ", "https://museum.acgn-stock.com/round01/accountInfo/u_empty/"),
                "detail_missing_island": ("<div>維護中頁面</div>", "https://museum.acgn-stock.com/round01/accountInfo/u_noisland/"),
                "detail_valid_empty": (valid_empty_detail_html, "https://museum.acgn-stock.com/round01/accountInfo/u_zero/"),
            }

            async def fake_fetch(session, url, **kwargs):
                if "/json/user-data.js" in url:
                    return responses["users_bad"]
                if url.endswith("/round01/seasonalReport/"):
                    return responses["wealth_index"]
                if url.endswith("/round01/seasonalReport/s1/"):
                    return responses["wealth_missing"]
                if "/accountInfo/u_empty/" in url:
                    return responses["detail_empty"]
                if "/accountInfo/u_noisland/" in url:
                    return responses["detail_missing_island"]
                if "/accountInfo/u_zero/" in url:
                    return responses["detail_valid_empty"]
                return (None, None)

            client._fetch_museum_text_safe = fake_fetch  # type: ignore[method-assign]

            # 1) 部分損壞名冊：非嚴格不快取，嚴格拋出 RuntimeError
            non_strict_users = await client.get_museum_round_users("round01", use_cache=True)
            self.assertEqual(non_strict_users, {"u1": "Alice"})
            with self.assertRaisesRegex(RuntimeError, "格式異常"):
                await client.get_museum_round_users_strict("round01", use_cache=True)

            # 2) HTTP 200 缺少 rankUserWealthData：非嚴格回傳空哨兵且不快取，嚴格拋出 RuntimeError
            non_strict_w = await client.get_museum_round_wealth_rank("round01", use_cache=True)
            self.assertEqual(non_strict_w["rows"], [])
            with self.assertRaisesRegex(RuntimeError, "rankUserWealthData"):
                await client.get_museum_round_wealth_rank_strict("round01", use_cache=True)

            # 3) HTTP 200 空內容與缺少 StockList Astro island：不快取，嚴格拋出 RuntimeError
            self.assertEqual(await client.get_museum_player_detail("round01", "u_empty", use_cache=True), {"stocks": [], "wealth": {}})
            with self.assertRaises(RuntimeError):
                await client.get_museum_player_detail_strict("round01", "u_empty", use_cache=True)

            self.assertEqual(await client.get_museum_player_detail("round01", "u_noisland", use_cache=True), {"stocks": [], "wealth": {}})
            with self.assertRaisesRegex(RuntimeError, "StockList"):
                await client.get_museum_player_detail_strict("round01", "u_noisland", use_cache=True)

            # 4) 合法空持股（StockList 存在且 data=[]）：嚴格模式成功回傳空清單
            zero_detail = await client.get_museum_player_detail_strict("round01", "u_zero", use_cache=True)
            self.assertEqual(zero_detail["stocks"], [])
            self.assertEqual(zero_detail["wealth"].get("lastSeasonTotalWealth"), 0)
        finally:
            await client.close()

    async def test_gacha_corrupted_entries_mark_partial_and_toggle_failure_preserves_state(self) -> None:
        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def corrupted_companies(rkey: str, use_cache: bool = True):
            return [
                "bad-entry",
                {
                    "_id": "c_ok",
                    "companyName": "完整角色",
                    "lastPrice": 1500,
                    "totalRelease": 1000,
                    "totalValue": 1_500_000,
                    "profit": 300_000,
                    "isSeal": False,
                },
            ]

        api = SimpleNamespace(get_museum_round_companies=corrupted_companies)
        embed, meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=random.Random(1))
        self.assertEqual(meta["status"], "partial")
        self.assertEqual(meta["malformed_entries"], 1)
        self.assertIn("部分資料池", embed.description)
        footer_text = embed.footer.get("text", "") if isinstance(embed.footer, dict) else (embed.footer.text or "")
        self.assertIn("部分資料池", footer_text)

        # 切換卡池若抽卡失敗，不應提前改壞 self.mode 與按鈕文字
        async def failing_companies(rkey: str, use_cache: bool = True):
            raise RuntimeError("draw failed")

        import acgnbot.museum_fun as mf_mod

        prev_bot = mf_mod.bot
        try:
            mf_mod.install(bot=SimpleNamespace(api=SimpleNamespace(get_museum_round_companies=failing_companies)))  # type: ignore[arg-type]
            view = MuseumGachaView(owner_id=42, rounds=rounds, mode=GACHA_MODE_ALL, last_company_name="舊角色")
            orig_label = view.toggle_mode_btn.label

            sent_errors: list[str] = []

            class _FakeResp:
                async def defer(self, **kwargs):
                    return None

                async def send_message(self, msg, **kwargs):
                    sent_errors.append(str(msg))

            class _FakeFollowup:
                async def send(self, msg, **kwargs):
                    sent_errors.append(str(msg))

            fake_interaction = SimpleNamespace(
                user=SimpleNamespace(id=42),
                response=_FakeResp(),
                followup=_FakeFollowup(),
            )
            await view._on_toggle_mode(fake_interaction)  # type: ignore[arg-type]
            self.assertEqual(view.mode, GACHA_MODE_ALL)
            self.assertEqual(view.toggle_mode_btn.label, orig_label)
            self.assertEqual(view.last_company_name, "舊角色")
            self.assertTrue(sent_errors)
        finally:
            mf_mod.install(bot=prev_bot)

    async def test_career_candidate_disambiguation(self) -> None:
        r1 = {"round": "round01", "num": 1, "title": "第 1 期"}
        r2 = {"round": "round02", "num": 2, "title": "第 2 期"}

        # 1) 同一 uid 跨多屆出現：去重後直接解析成功
        resolved, cands = resolve_museum_career_candidates(
            [(r2, "u_same", "Alice"), (r1, "u_same", "Alice")],
            "Alice",
        )
        self.assertEqual(resolved, ("u_same", "Alice"))
        self.assertEqual(len(cands), 1)

        # 2) 多位不同 uid 同名或模糊命中：回傳 None + 去重候選清單供使用者確認
        resolved2, cands2 = resolve_museum_career_candidates(
            [(r2, "u_1", "Alice"), (r1, "u_2", "Alice")],
            "Alice",
        )
        self.assertIsNone(resolved2)
        self.assertEqual([u for _, u, _ in cands2], ["u_1", "u_2"])

        # 3) 精確 User ID 命中：直接鎖定該 uid
        resolved3, _ = resolve_museum_career_candidates(
            [(r2, "u_1", "Alice"), (r1, "u_2", "Alice")],
            "u_2",
        )
        self.assertEqual(resolved3, ("u_2", "Alice"))

    async def test_strict_getters_ignore_legacy_unversioned_disk_cache(self) -> None:
        import html as _html
        import json as _json
        import tempfile
        from ddp_client import ACGNStockClient

        with tempfile.TemporaryDirectory() as tmpdir:
            # 1) 模擬舊版 main 寫入未版本化且不完整的磁碟快取
            legacy_client = ACGNStockClient(cache_ttl=0, museum_cache_dir=tmpdir)
            try:
                await legacy_client._set_museum_cached("museum:users:round01", {}, ttl=21600.0)
                await legacy_client._set_museum_cached(
                    "museum:wealth:round01",
                    {"seasonId": "", "url": "https://museum.acgn-stock.com/round01/seasonalReport/", "rows": []},
                    ttl=21600.0,
                )
                await legacy_client._set_museum_cached(
                    "museum:player_stocks:round01:u_alice",
                    {"stocks": [], "wealth": {"isInVacation": False, "isEndingVacation": False}},
                    ttl=10800.0,
                )
            finally:
                await legacy_client.close()

            # 2) 新版 client 載入同一快取目錄時，strict 查詢不得信任舊版快取，必須重抓並驗證
            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=tmpdir)
            try:
                async def fake_get_http():
                    return object()

                client._get_http = fake_get_http  # type: ignore[method-assign]

                fetched_urls: list[str] = []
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
                                            "totalWealth": [0, 3_000_000],
                                        },
                                    ]
                                ],
                            ]
                        }
                    ),
                    quote=True,
                )
                detail_props = _html.escape(
                    _json.dumps(
                        {
                            "data": [
                                1,
                                [
                                    [
                                        0,
                                        {
                                            "companyId": [0, "c1"],
                                            "companyName": [0, "初音未來"],
                                            "stocks": [0, 50],
                                            "isSeal": [0, False],
                                        },
                                    ]
                                ],
                            ]
                        }
                    ),
                    quote=True,
                )

                async def fake_fetch(session, url, **kwargs):
                    fetched_urls.append(url)
                    if "/json/user-data.js" in url:
                        return ('export const data = [{"i": "u_alice", "n": "Alice"}];', url)
                    if url.endswith("/round01/seasonalReport/"):
                        return ('<meta http-equiv="refresh" content="0;url=/round01/seasonalReport/s1/">', url)
                    if url.endswith("/round01/seasonalReport/s1/"):
                        return (f'<astro-island props="{wealth_props}"></astro-island>', url)
                    if "/accountInfo/u_alice/" in url:
                        return (
                            f'<div>帳號當前餘額：$500,000</div><astro-island component-url="/_astro/StockList.js" props="{detail_props}"></astro-island>',
                            url,
                        )
                    return (None, None)

                client._fetch_museum_text_safe = fake_fetch  # type: ignore[method-assign]

                users = await client.get_museum_round_users_strict("round01", use_cache=True)
                self.assertEqual(users, {"u_alice": "Alice"})

                wealth = await client.get_museum_round_wealth_rank_strict("round01", use_cache=True)
                self.assertEqual(len(wealth["rows"]), 1)
                self.assertEqual(wealth["rows"][0]["userId"], "u_alice")

                detail = await client.get_museum_player_detail_strict("round01", "u_alice", use_cache=True)
                self.assertEqual(detail["wealth"]["money"], 500_000)
                self.assertEqual(len(detail["stocks"]), 1)
                self.assertGreaterEqual(len(fetched_urls), 4)
            finally:
                await client.close()

    async def test_player_detail_requires_basic_info_wealth_and_allows_zero(self) -> None:
        import html as _html
        import json as _json
        from ddp_client import ACGNStockClient

        client = ACGNStockClient(cache_ttl=0)
        try:
            async def fake_get_http():
                return object()

            client._get_http = fake_get_http  # type: ignore[method-assign]

            stock_props = _html.escape(_json.dumps({"data": [1, []]}), quote=True)
            no_basic_html = f'<astro-island component-url="/_astro/StockList.js" props="{stock_props}"></astro-island>'
            zero_money_html = (
                f'<div>帳號當前餘額：$0</div><astro-island component-url="/_astro/StockList.js" props="{stock_props}"></astro-island>'
            )

            async def fake_fetch(session, url, **kwargs):
                if "/accountInfo/u_nobasic/" in url:
                    return (no_basic_html, url)
                if "/accountInfo/u_zero/" in url:
                    return (zero_money_html, url)
                return (None, None)

            client._fetch_museum_text_safe = fake_fetch  # type: ignore[method-assign]

            # StockList 存在但 BasicInfo 財富欄位全缺失 -> strict 必須失敗且不快取
            await client.get_museum_player_detail("round01", "u_nobasic", use_cache=True)
            with self.assertRaisesRegex(RuntimeError, "BasicInfo"):
                await client.get_museum_player_detail_strict("round01", "u_nobasic", use_cache=True)

            # 現金為 0 屬於合法值 -> strict 應成功
            zero_res = await client.get_museum_player_detail_strict("round01", "u_zero", use_cache=True)
            self.assertEqual(zero_res["wealth"]["money"], 0)
            self.assertEqual(zero_res["stocks"], [])
        finally:
            await client.close()

    async def test_search_players_dedupes_uid_before_limit(self) -> None:
        import acgnbot.museum as museum_mod

        rounds = [{"round": f"round{i:02d}", "num": i, "title": f"第 {i} 期"} for i in range(12, 0, -1)]

        async def fake_users(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                return {"u_older": "Alice"}
            return {"u_newer": "Alice"}

        prev_bot = museum_mod.bot
        try:
            museum_mod.bot = SimpleNamespace(api=SimpleNamespace(get_museum_round_users=fake_users))  # type: ignore[assignment]
            matches = await museum_mod.search_museum_players_across_rounds(
                rounds,
                "Alice",
                limit=10,
                dedupe_by_uid=True,
            )
            uids = [uid for _, uid, _ in matches]
            self.assertEqual(uids, ["u_newer", "u_older"])

            resolved, cands = resolve_museum_career_candidates(matches, "Alice")
            self.assertIsNone(resolved)
            self.assertEqual([u for _, u, _ in cands], ["u_newer", "u_older"])
        finally:
            museum_mod.bot = prev_bot

    async def test_gacha_partial_on_failed_rounds_and_dict_schema_validation(self) -> None:
        import html as _html
        import json as _json
        from ddp_client import ACGNStockClient

        # 1) Gacha 抽中有效賽季前若有失敗賽季，應標記 partial 並回報 failed_rounds
        rounds = [
            {"round": "round01", "num": 1, "title": "第 1 期"},
            {"round": "round02", "num": 2, "title": "第 2 期"},
        ]

        async def one_fail_companies(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                raise RuntimeError("r1 timeout")
            return [
                {
                    "_id": "c_ok",
                    "companyName": "有效角色",
                    "lastPrice": 1000,
                    "totalRelease": 1000,
                    "totalValue": 1_000_000,
                    "profit": 100_000,
                    "isSeal": False,
                }
            ]

        class _NoShuffleRng(random.Random):
            def shuffle(self, x):
                return None

        api = SimpleNamespace(get_museum_round_companies=one_fail_companies)
        embed, meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=_NoShuffleRng(0))
        self.assertEqual(meta["status"], "partial")
        self.assertEqual(meta["failed_rounds"], 1)
        self.assertIn("部分資料池", embed.description)

        # 2) dict 缺少必要欄位或數值型別異常 -> 編年史與 Gacha 皆應標記 partial
        async def bad_schema_companies(rkey: str, use_cache: bool = True):
            return [
                {"_id": "", "companyName": "無ID角色", "lastPrice": 100},
                {"_id": "c_badnum", "companyName": "壞數值", "lastPrice": "not-a-number"},
                {
                    "_id": "c_valid",
                    "companyName": "正常角色",
                    "lastPrice": 1000,
                    "totalRelease": 1000,
                    "totalValue": 1_000_000,
                    "profit": 100_000,
                    "isSeal": False,
                },
            ]

        api_schema = SimpleNamespace(get_museum_round_companies=bad_schema_companies)
        chron = await collect_museum_company_chronicle_with_status(api_schema, [rounds[0]], "正常角色")
        self.assertEqual(chron["status"], "partial")
        self.assertEqual(chron["failed_rounds"], ["R1"])
        _, g_meta = await draw_museum_gacha(api_schema, [rounds[0]], mode=GACHA_MODE_ALL, rng=_NoShuffleRng(0))
        self.assertEqual(g_meta["status"], "partial")
        self.assertEqual(g_meta["malformed_entries"], 2)

        # 3) 財富排行 row 缺少 userId 或數值異常 -> strict 拋出 RuntimeError 且不快取
        client = ACGNStockClient(cache_ttl=0)
        try:
            async def fake_get_http():
                return object()

            client._get_http = fake_get_http  # type: ignore[method-assign]
            bad_w_props = _html.escape(
                _json.dumps({"rankUserWealthData": [1, [[0, {"name": [0, "NoId"], "totalWealth": [0, 100]}]]]}),
                quote=True,
            )

            async def fake_fetch(session, url, **kwargs):
                if url.endswith("/round01/seasonalReport/"):
                    return ('<meta http-equiv="refresh" content="0;url=/round01/seasonalReport/s1/">', url)
                if url.endswith("/round01/seasonalReport/s1/"):
                    return (f'<astro-island props="{bad_w_props}"></astro-island>', url)
                return (None, None)

            client._fetch_museum_text_safe = fake_fetch  # type: ignore[method-assign]
            await client.get_museum_round_wealth_rank("round01", use_cache=True)
            with self.assertRaisesRegex(RuntimeError, "格式異常"):
                await client.get_museum_round_wealth_rank_strict("round01", use_cache=True)
        finally:
            await client.close()

    async def test_v2_users_wealth_and_detail_persist_and_reload_from_disk_cache(self) -> None:
        import html as _html
        import json as _json
        import tempfile
        from pathlib import Path as _Path
        from ddp_client import ACGNStockClient

        with tempfile.TemporaryDirectory() as tmpdir:
            wealth_props = _html.escape(
                _json.dumps(
                    {
                        "rankUserWealthData": [
                            1,
                            [[0, {"seasonId": [0, "s1"], "userId": [0, "u_alice"], "name": [0, "Alice"], "totalWealth": [0, 4_000_000]}]],
                        ]
                    }
                ),
                quote=True,
            )
            detail_props = _html.escape(
                _json.dumps(
                    {
                        "data": [
                            1,
                            [[0, {"companyId": [0, "c1"], "companyName": [0, "初音未來"], "stocks": [0, 20], "isSeal": [0, False]}]],
                        ]
                    }
                ),
                quote=True,
            )

            # 1) 第一個 client 抓資料並寫入 v2 磁碟快取
            c1 = ACGNStockClient(cache_ttl=0, museum_cache_dir=tmpdir)
            try:
                async def fake_get_http():
                    return object()

                c1._get_http = fake_get_http  # type: ignore[method-assign]

                async def fake_fetch(session, url, **kwargs):
                    if "/json/user-data.js" in url:
                        return ('export const data = [{"i": "u_alice", "n": "Alice"}];', url)
                    if url.endswith("/round01/seasonalReport/"):
                        return ('<meta http-equiv="refresh" content="0;url=/round01/seasonalReport/s1/">', url)
                    if url.endswith("/round01/seasonalReport/s1/"):
                        return (f'<astro-island props="{wealth_props}"></astro-island>', url)
                    if "/accountInfo/u_alice/" in url:
                        return (
                            f'<div>帳號當前餘額：$100,000</div><astro-island component-url="/_astro/StockList.js" props="{detail_props}"></astro-island>',
                            url,
                        )
                    return (None, None)

                c1._fetch_museum_text_safe = fake_fetch  # type: ignore[method-assign]
                self.assertEqual(await c1.get_museum_round_users_strict("round01", use_cache=True), {"u_alice": "Alice"})
                self.assertEqual(len((await c1.get_museum_round_wealth_rank_strict("round01", use_cache=True))["rows"]), 1)
                self.assertEqual((await c1.get_museum_player_detail_strict("round01", "u_alice", use_cache=True))["wealth"]["money"], 100_000)

                # 確認實體 .json.gz 檔已寫入 v2 目錄
                self.assertTrue((_Path(tmpdir) / "users" / "v2" / "round01.json.gz").is_file())
                self.assertTrue((_Path(tmpdir) / "wealth" / "v2" / "round01.json.gz").is_file())
                self.assertTrue((_Path(tmpdir) / "player_stocks" / "v2" / "round01" / "u_alice.json.gz").is_file())
                self.assertTrue(c1.has_museum_disk_cache("museum:users:v2:round01"))
                self.assertTrue(c1.has_museum_disk_cache("museum:wealth:v2:round01"))
            finally:
                await c1.close()

            # 2) 全新 client 從同一磁碟目錄讀回 v2 資料，不觸發任何 HTTP 請求
            c2 = ACGNStockClient(cache_ttl=0, museum_cache_dir=tmpdir)
            try:
                async def fail_if_called(*args, **kwargs):
                    raise AssertionError("不應重新發起 HTTP 請求，應命中 v2 磁碟快取")

                c2._fetch_museum_text_safe = fail_if_called  # type: ignore[method-assign]
                self.assertEqual(await c2.get_museum_round_users_strict("round01", use_cache=True), {"u_alice": "Alice"})
                w2 = await c2.get_museum_round_wealth_rank_strict("round01", use_cache=True)
                self.assertEqual(w2["rows"][0]["userId"], "u_alice")
                d2 = await c2.get_museum_player_detail_strict("round01", "u_alice", use_cache=True)
                self.assertEqual(d2["wealth"]["money"], 100_000)
                self.assertEqual(d2["stocks"][0]["companyId"], "c1")
            finally:
                await c2.close()

    async def test_wealth_rank_sorting_uses_money_plus_stocks_fallback_when_total_wealth_missing(self) -> None:
        import html as _html
        import json as _json
        from ddp_client import ACGNStockClient

        client = ACGNStockClient(cache_ttl=0)
        try:
            async def fake_get_http():
                return object()

            client._get_http = fake_get_http  # type: ignore[method-assign]

            # u_fallback 沒有 totalWealth，但 money + stocksValue = 5,000；u_explicit 的 totalWealth = 1,000
            wealth_props = _html.escape(
                _json.dumps(
                    {
                        "rankUserWealthData": [
                            1,
                            [
                                [0, {"seasonId": [0, "s1"], "userId": [0, "u_explicit"], "name": [0, "Bob"], "totalWealth": [0, 1000]}],
                                [0, {"seasonId": [0, "s1"], "userId": [0, "u_fallback"], "name": [0, "Alice"], "money": [0, 2000], "stocksValue": [0, 3000]}],
                            ],
                        ]
                    }
                ),
                quote=True,
            )
            detail_props = _html.escape(_json.dumps({"data": [1, []]}), quote=True)

            async def fake_fetch(session, url, **kwargs):
                if url.endswith("/round01/seasonalReport/"):
                    return ('<meta http-equiv="refresh" content="0;url=/round01/seasonalReport/s1/">', url)
                if url.endswith("/round01/seasonalReport/s1/"):
                    return (f'<astro-island props="{wealth_props}"></astro-island>', url)
                if "/json/company-list-data.js" in url:
                    return ("export const data = [];", url)
                if "/accountInfo/u_fallback/" in url:
                    return (
                        f'<div>帳號當前餘額：$2,000</div><astro-island component-url="/_astro/StockList.js" props="{detail_props}"></astro-island>',
                        url,
                    )
                return (None, None)

            client._fetch_museum_text_safe = fake_fetch  # type: ignore[method-assign]
            ranked = await client.get_museum_round_wealth_rank_strict("round01", use_cache=False)
            self.assertEqual([r["userId"] for r in ranked["rows"]], ["u_fallback", "u_explicit"])

            career = await collect_museum_player_career(
                client,
                [{"round": "round01", "num": 1, "title": "第 1 期"}],
                "u_fallback",
                player_name="Alice",
            )
            self.assertEqual(career["status"], "complete")
            self.assertEqual(career["best_rank"], 1)
            self.assertEqual(career["top1_count"], 1)
        finally:
            await client.close()

    async def test_company_schema_requires_core_metric_and_bool_is_seal(self) -> None:
        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def incomplete_companies(rkey: str, use_cache: bool = True):
            return [
                {"_id": "c_shell", "companyName": "無數值空殼"},
                {"_id": "c_badseal", "companyName": "壞封存型別", "lastPrice": 500, "isSeal": "false"},
                {
                    "_id": "c_ok",
                    "companyName": "正常公司",
                    "lastPrice": 1000,
                    "totalRelease": 1000,
                    "totalValue": 1_000_000,
                    "profit": 100_000,
                    "isSeal": False,
                },
            ]

        api = SimpleNamespace(get_museum_round_companies=incomplete_companies)
        chron = await collect_museum_company_chronicle_with_status(api, rounds, "正常公司")
        self.assertEqual(chron["status"], "partial")
        self.assertEqual(chron["failed_rounds"], ["R1"])

        _, g_meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=random.Random(1))
        self.assertEqual(g_meta["status"], "partial")
        self.assertEqual(g_meta["malformed_entries"], 2)

    async def test_same_round_more_than_five_same_name_distinct_uids_preserved(self) -> None:
        import acgnbot.museum as museum_mod

        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def fake_users(rkey: str, use_cache: bool = True):
            return {f"u_{i}": "Alice" for i in range(1, 8)}

        prev_bot = museum_mod.bot
        try:
            museum_mod.bot = SimpleNamespace(api=SimpleNamespace(get_museum_round_users=fake_users))  # type: ignore[assignment]
            matches = await museum_mod.search_museum_players_across_rounds(
                rounds,
                "Alice",
                limit=10,
                dedupe_by_uid=True,
            )
            self.assertEqual(len(matches), 7)
            self.assertEqual(len({uid for _, uid, _ in matches}), 7)
        finally:
            museum_mod.bot = prev_bot

    async def test_career_with_explicit_uid_never_merges_same_name_other_uid(self) -> None:
        from acgnbot.charts import collect_museum_player_history

        rounds = [
            {"round": "round01", "num": 1, "title": "第 1 期"},
            {"round": "round02", "num": 2, "title": "第 2 期"},
            {"round": "round03", "num": 3, "title": "第 3 期"},
        ]

        async def get_wealth(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                return {
                    "rows": [
                        {"userId": "u_other", "name": "Other", "totalWealth": 5_000_000},
                        {"userId": "u_alice_1", "name": "Alice", "totalWealth": 2_000_000},
                    ]
                }
            if rkey == "round02":
                # 只有同名的 u_alice_2 上榜，u_alice_1 沒參賽
                return {
                    "rows": [
                        {"userId": "u_alice_2", "name": "Alice", "totalWealth": 9_000_000},
                    ]
                }
            return {"rows": []}

        async def get_users(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                return {"u_alice_1": "Alice", "u_other": "Other"}
            if rkey == "round02":
                return {"u_alice_2": "Alice"}
            # Round 3 未入榜路徑也只有同名 u_alice_2
            return {"u_alice_2": "Alice"}

        async def get_detail(rkey: str, uid: str, use_cache: bool = True):
            if rkey == "round03" and uid == "u_alice_2":
                return {"wealth": {"money": 3_000_000, "isInVacation": False}, "stocks": []}
            return {"wealth": {"money": 100_000, "isInVacation": False}, "stocks": []}

        async def get_companies(rkey: str, use_cache: bool = True):
            return []

        api = SimpleNamespace(
            get_museum_round_wealth_rank=get_wealth,
            get_museum_round_users=get_users,
            get_museum_player_detail=get_detail,
            get_museum_round_companies=get_companies,
        )

        # 指定 u_alice_1 時，絕不可把同名 u_alice_2 的第 2 屆 #1 或第 3 屆補查資產混入
        career = await collect_museum_player_career(api, rounds, "u_alice_1", player_name="Alice")
        self.assertEqual(career["status"], "complete")
        self.assertEqual(career["seasons_count"], 1)
        self.assertEqual(career["best_rank"], 2)
        self.assertEqual(career["top1_count"], 0)
        self.assertEqual(career["peak_wealth"], 2_000_000.0)
        self.assertEqual([h["round"] for h in career["history"]], ["round01"])

        # 未指定 UID 時，才允許依名稱 fallback
        by_name_only = await collect_museum_player_history(api, rounds, "", player_name="Alice")
        self.assertEqual([h["round"] for h in by_name_only], ["round01", "round02", "round03"])

    async def test_gacha_all_malformed_earlier_round_marks_partial(self) -> None:
        rounds = [
            {"round": "round01", "num": 1, "title": "第 1 期"},
            {"round": "round02", "num": 2, "title": "第 2 期"},
        ]

        async def companies_with_all_bad_r1(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                return [
                    "not-a-dict",
                    {"_id": "c_incomplete", "companyName": "缺營利欄位", "lastPrice": 500, "totalRelease": 100},
                ]
            return [
                {
                    "_id": "c_valid",
                    "companyName": "正常角色",
                    "lastPrice": 1200,
                    "totalRelease": 1000,
                    "totalValue": 1_200_000,
                    "profit": 200_000,
                    "isSeal": False,
                }
            ]

        class _NoShuffleRng(random.Random):
            def shuffle(self, x):
                return None

        api = SimpleNamespace(get_museum_round_companies=companies_with_all_bad_r1)
        embed, meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=_NoShuffleRng(0))
        self.assertEqual(meta["round"], "round02")
        self.assertEqual(meta["status"], "partial")
        self.assertEqual(meta["malformed_skipped_rounds"], 1)
        self.assertEqual(meta["malformed_entries"], 2)
        self.assertIn("部分資料池", embed.description)
        self.assertIn("全數異常已略過", embed.description)

    async def test_company_schema_requires_price_value_and_profit_metrics(self) -> None:
        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def missing_metrics_companies(rkey: str, use_cache: bool = True):
            return [
                {"_id": "c_no_val_profit", "companyName": "只有股價", "lastPrice": 1000},
                {"_id": "c_no_profit", "companyName": "缺營利", "lastPrice": 1000, "totalRelease": 500},
                {
                    "_id": "c_ok",
                    "companyName": "完整角色",
                    "lastPrice": 1000,
                    "totalRelease": 500,
                    "totalValue": 500_000,
                    "profit": 50_000,
                    "isSeal": False,
                },
            ]

        api = SimpleNamespace(get_museum_round_companies=missing_metrics_companies)
        chron = await collect_museum_company_chronicle_with_status(api, rounds, "完整角色")
        self.assertEqual(chron["status"], "partial")
        self.assertEqual(chron["failed_rounds"], ["R1"])
        _, g_meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=random.Random(1))
        self.assertEqual(g_meta["status"], "partial")
        self.assertEqual(g_meta["malformed_entries"], 2)

    def test_resolve_career_candidates_require_exact_uid_rejects_single_other_uid(self) -> None:
        r1 = {"round": "round01", "num": 1, "title": "第 1 期"}
        resolved, candidates = resolve_museum_career_candidates(
            [(r1, "u_alice_B", "Alice")],
            "u_alice_A",
            require_exact_uid=True,
        )
        self.assertIsNone(resolved)
        self.assertEqual(candidates, [(r1, "u_alice_B", "Alice")])

        resolved_ok, candidates_ok = resolve_museum_career_candidates(
            [(r1, "u_alice_A", "Alice")],
            "u_alice_A",
            require_exact_uid=True,
        )
        self.assertEqual(resolved_ok, ("u_alice_A", "Alice"))
        self.assertEqual(candidates_ok, [(r1, "u_alice_A", "Alice")])

    async def test_bound_museum_player_and_career_never_substitute_same_name_other_uid(self) -> None:
        import bot as bot_mod
        import acgnbot.museum as museum_mod

        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def get_rounds():
            return rounds

        async def get_users(rkey: str, use_cache: bool = True):
            return {"u_alice_B": "Alice"}

        async def get_wealth(rkey: str, use_cache: bool = True):
            return {"rows": [{"userId": "u_alice_B", "name": "Alice", "totalWealth": 9_000_000}]}

        async def get_detail(rkey: str, uid: str, use_cache: bool = True):
            if uid == "u_alice_B":
                return {"wealth": {"money": 9_000_000, "isInVacation": False}, "stocks": []}
            return None

        async def get_companies(rkey: str, use_cache: bool = True):
            return []

        fake_api = SimpleNamespace(
            get_museum_round_users=get_users,
            get_museum_round_wealth_rank=get_wealth,
            get_museum_player_detail=get_detail,
            get_museum_round_companies=get_companies,
        )
        fake_bound = SimpleNamespace(acgn_user_id="u_alice_A", acgn_user_name="Alice")
        fake_store = SimpleNamespace(get_bound_account=lambda uid: fake_bound)

        async def _run_db(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        def _make_interaction():
            sent: list[dict] = []

            async def _defer(**kwargs):
                return None

            async def _send_followup(content=None, **kwargs):
                sent.append({"content": content, **kwargs})

            async def _send_resp(content=None, **kwargs):
                sent.append({"content": content, **kwargs})

            return (
                SimpleNamespace(
                    user=SimpleNamespace(id=123456),
                    response=SimpleNamespace(defer=_defer, send_message=_send_resp),
                    followup=SimpleNamespace(send=_send_followup),
                ),
                sent,
            )

        orig_api = bot_mod.bot.api
        orig_store = bot_mod.bot.store
        orig_run_db = bot_mod.bot._run_db
        orig_get_rounds = bot_mod.bot.get_verified_museum_rounds
        orig_museum_bot = museum_mod.bot
        try:
            bot_mod.bot.api = fake_api
            bot_mod.bot.store = fake_store
            bot_mod.bot._run_db = _run_db
            bot_mod.bot.get_verified_museum_rounds = get_rounds
            museum_mod.bot = bot_mod.bot

            cmd_player_fn = getattr(bot_mod.cmd_museum_player, "callback", bot_mod.cmd_museum_player)
            cmd_career_fn = getattr(bot_mod.cmd_museum_career, "callback", bot_mod.cmd_museum_career)

            # 1. /museum_player 跨賽季查詢：不可自動改查同名 u_alice_B
            inter_cross, sent_cross = _make_interaction()
            await cmd_player_fn(inter_cross, player=None, round=None)
            self.assertEqual(len(sent_cross), 1)
            self.assertIsNone(sent_cross[0].get("embed"))
            self.assertIn("u_alice_A", sent_cross[0]["content"])
            self.assertNotIn("u_alice_B", sent_cross[0]["content"])

            # 2. /museum_player 單賽季查詢：不可自動改查同名 u_alice_B
            inter_single, sent_single = _make_interaction()
            await cmd_player_fn(inter_single, player=None, round="1")
            self.assertEqual(len(sent_single), 1)
            self.assertIsNone(sent_single[0].get("embed"))
            self.assertIn("u_alice_A", sent_single[0]["content"])
            self.assertNotIn("u_alice_B", sent_single[0]["content"])

            # 3. /museum_career 查詢：不可自動改查同名 u_alice_B
            inter_career, sent_career = _make_interaction()
            await cmd_career_fn(inter_career, player=None)
            self.assertEqual(len(sent_career), 1)
            self.assertIsNone(sent_career[0].get("embed"))
            self.assertNotIn("u_alice_B", sent_career[0]["content"])
            self.assertIn("找不到", sent_career[0]["content"])
        finally:
            bot_mod.bot.api = orig_api
            bot_mod.bot.store = orig_store
            bot_mod.bot._run_db = orig_run_db
            bot_mod.bot.get_verified_museum_rounds = orig_get_rounds
            museum_mod.bot = orig_museum_bot

    async def test_company_schema_requires_explicit_bool_is_seal_and_positive_value_or_release(self) -> None:
        from acgnbot.museum_fun import _is_valid_museum_company

        # 真實 museum.acgn-stock.com company-list-data.js 對未查封公司會省略 isSeal（或為 None），應視為有效未查封
        self.assertTrue(
            _is_valid_museum_company(
                {"_id": "c1", "companyName": "缺isSeal", "lastPrice": 100, "totalValue": 10_000, "profit": 500}
            )
        )
        self.assertTrue(
            _is_valid_museum_company(
                {
                    "_id": "c2",
                    "companyName": "NoneIsSeal",
                    "lastPrice": 100,
                    "totalValue": 10_000,
                    "profit": 500,
                    "isSeal": None,
                }
            )
        )
        # 若 isSeal 存在但非布林（如字串／數字），仍須拒絕
        self.assertFalse(
            _is_valid_museum_company(
                {
                    "_id": "c2_bad",
                    "companyName": "非布林isSeal",
                    "lastPrice": 100,
                    "totalValue": 10_000,
                    "profit": 500,
                    "isSeal": "false",
                }
            )
        )
        self.assertFalse(
            _is_valid_museum_company(
                {
                    "_id": "c3",
                    "companyName": "零市值缺釋股",
                    "lastPrice": 100,
                    "totalValue": 0,
                    "profit": 500,
                    "isSeal": False,
                }
            )
        )
        self.assertTrue(
            _is_valid_museum_company(
                {
                    "_id": "c4",
                    "companyName": "零市值有釋股",
                    "lastPrice": 100,
                    "totalValue": 0,
                    "totalRelease": 500,
                    "profit": 500,
                    "isSeal": False,
                }
            )
        )
        self.assertTrue(
            _is_valid_museum_company(
                {
                    "_id": "c5",
                    "companyName": "正市值無釋股",
                    "lastPrice": 100,
                    "totalValue": 50_000,
                    "profit": 500,
                    "isSeal": False,
                }
            )
        )

        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def edge_companies(rkey: str, use_cache: bool = True):
            return [
                {"_id": "c_bad_seal", "companyName": "壞isSeal", "lastPrice": 100, "totalValue": 10_000, "profit": 500, "isSeal": 1},
                {
                    "_id": "c_zero_tv",
                    "companyName": "零市值缺釋股",
                    "lastPrice": 100,
                    "totalValue": 0,
                    "profit": 500,
                    "isSeal": False,
                },
                {
                    "_id": "c_ok",
                    "companyName": "完整角色",
                    "lastPrice": 1000,
                    "totalRelease": 500,
                    "totalValue": 500_000,
                    "profit": 50_000,
                    "isSeal": False,
                },
            ]

        api = SimpleNamespace(get_museum_round_companies=edge_companies)
        chron = await collect_museum_company_chronicle_with_status(api, rounds, "完整角色")
        self.assertEqual(chron["status"], "partial")
        self.assertEqual(chron["failed_rounds"], ["R1"])
        _, g_meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=random.Random(1))
        self.assertEqual(g_meta["status"], "partial")
        self.assertEqual(g_meta["malformed_entries"], 2)

    async def test_cross_round_player_search_and_cmd_museum_player_distinguish_fetch_failure_from_not_found(self) -> None:
        import bot as bot_mod
        import acgnbot.museum as museum_mod

        rounds = [
            {"round": "round01", "num": 1, "title": "第 1 期"},
            {"round": "round02", "num": 2, "title": "第 2 期"},
        ]

        async def get_rounds():
            return rounds

        async def get_users_strict(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                raise RuntimeError("HTTP 503")
            return {"u_other": "Other"}

        async def get_users_lenient(rkey: str, use_cache: bool = True):
            # 非嚴格版在失敗時會回傳空 dict，驗證搜尋路徑確實改呼叫 strict 版本
            return {} if rkey == "round01" else {"u_other": "Other"}

        fake_api = SimpleNamespace(
            get_museum_round_users_strict=get_users_strict,
            get_museum_round_users=get_users_lenient,
            get_museum_round_companies=lambda rk, use_cache=True: [],
            get_museum_round_wealth_rank=lambda rk, use_cache=True: {"rows": []},
        )
        fake_bound = SimpleNamespace(acgn_user_id="u_alice_A", acgn_user_name="Alice")
        fake_store = SimpleNamespace(get_bound_account=lambda uid: fake_bound)

        async def _run_db(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        def _make_interaction():
            sent: list[dict] = []

            async def _defer(**kwargs):
                return None

            async def _send_followup(content=None, **kwargs):
                sent.append({"content": content, **kwargs})

            return (
                SimpleNamespace(
                    user=SimpleNamespace(id=123456),
                    response=SimpleNamespace(defer=_defer),
                    followup=SimpleNamespace(send=_send_followup),
                ),
                sent,
            )

        orig_api = bot_mod.bot.api
        orig_store = bot_mod.bot.store
        orig_run_db = bot_mod.bot._run_db
        orig_get_rounds = bot_mod.bot.get_verified_museum_rounds
        orig_museum_bot = museum_mod.bot
        try:
            bot_mod.bot.api = fake_api
            bot_mod.bot.store = fake_store
            bot_mod.bot._run_db = _run_db
            bot_mod.bot.get_verified_museum_rounds = get_rounds
            museum_mod.bot = bot_mod.bot

            # 1. search_museum_players_across_rounds_with_status 應回報 partial 與失敗賽季 R1
            res = await museum_mod.search_museum_players_across_rounds_with_status(
                rounds,
                "u_alice_A",
                exact_id_only=True,
            )
            self.assertEqual(res["matches"], [])
            self.assertEqual(res["status"], "partial")
            self.assertEqual(res["failed_rounds"], ["R1"])
            self.assertEqual(res["succeeded_rounds"], 1)

            cmd_player_fn = getattr(bot_mod.cmd_museum_player, "callback", bot_mod.cmd_museum_player)

            # 2. /museum_player 跨賽季：不可斷言「找不到」，必須回報部分名冊讀取失敗
            inter_cross, sent_cross = _make_interaction()
            await cmd_player_fn(inter_cross, player=None, round=None)
            self.assertEqual(len(sent_cross), 1)
            self.assertIn("名冊讀取失敗", sent_cross[0]["content"])
            self.assertIn("R1", sent_cross[0]["content"])
            self.assertNotIn("皆找不到", sent_cross[0]["content"])

            # 3. /museum_player 單賽季：round01 名冊失敗時不可回報「找不到」
            inter_single, sent_single = _make_interaction()
            await cmd_player_fn(inter_single, player=None, round="1")
            self.assertEqual(len(sent_single), 1)
            self.assertIn("名冊讀取失敗", sent_single[0]["content"])
            self.assertNotIn("找不到你綁定的帳號", sent_single[0]["content"])
        finally:
            bot_mod.bot.api = orig_api
            bot_mod.bot.store = orig_store
            bot_mod.bot._run_db = orig_run_db
            bot_mod.bot.get_verified_museum_rounds = orig_get_rounds
            museum_mod.bot = orig_museum_bot

    async def test_company_schema_rejects_negative_total_release_and_prices(self) -> None:
        from acgnbot.museum_fun import _is_valid_museum_company

        # 負數 totalRelease（無論 totalValue 為 0 或正數）皆須拒絕
        self.assertFalse(
            _is_valid_museum_company(
                {
                    "_id": "c_neg_rel_zero_tv",
                    "companyName": "負釋股零市值",
                    "lastPrice": 100,
                    "totalRelease": -50,
                    "totalValue": 0,
                    "profit": 100,
                    "isSeal": False,
                }
            )
        )
        self.assertFalse(
            _is_valid_museum_company(
                {
                    "_id": "c_neg_rel_pos_tv",
                    "companyName": "負釋股正市值",
                    "lastPrice": 100,
                    "totalRelease": -10,
                    "totalValue": 10_000,
                    "profit": 100,
                    "isSeal": False,
                }
            )
        )
        self.assertFalse(
            _is_valid_museum_company(
                {
                    "_id": "c_neg_price",
                    "companyName": "負股價",
                    "lastPrice": -10,
                    "totalRelease": 100,
                    "totalValue": 1_000,
                    "profit": 100,
                    "isSeal": False,
                }
            )
        )
        # 允許負營利與 0 釋股（非負）
        self.assertTrue(
            _is_valid_museum_company(
                {
                    "_id": "c_neg_profit_ok",
                    "companyName": "虧損公司",
                    "lastPrice": 100,
                    "totalRelease": 0,
                    "totalValue": 0,
                    "profit": -5_000,
                    "isSeal": False,
                }
            )
        )

        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def companies_with_negative_release(rkey: str, use_cache: bool = True):
            return [
                {
                    "_id": "c_bad",
                    "companyName": "負釋股角色",
                    "lastPrice": 100,
                    "totalRelease": -50,
                    "totalValue": 0,
                    "profit": 100,
                    "isSeal": False,
                },
                {
                    "_id": "c_ok",
                    "companyName": "正常角色",
                    "lastPrice": 1000,
                    "totalRelease": 500,
                    "totalValue": 500_000,
                    "profit": 50_000,
                    "isSeal": False,
                },
            ]

        api = SimpleNamespace(get_museum_round_companies=companies_with_negative_release)
        chron = await collect_museum_company_chronicle_with_status(api, rounds, "正常角色")
        self.assertEqual(chron["status"], "partial")
        self.assertEqual(chron["failed_rounds"], ["R1"])
        _, g_meta = await draw_museum_gacha(api, rounds, mode=GACHA_MODE_ALL, rng=random.Random(1))
        self.assertEqual(g_meta["status"], "partial")
        self.assertEqual(g_meta["malformed_entries"], 1)
        self.assertEqual(g_meta["company_name"], "正常角色")

    async def test_career_separates_officer_seasons_from_company_tenures_and_title(self) -> None:
        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def get_wealth(rkey: str, use_cache: bool = True):
            return {"rows": [{"userId": "u_boss", "name": "Boss", "totalWealth": 1_000_000}]}

        async def get_users(rkey: str, use_cache: bool = True):
            return {"u_boss": "Boss"}

        async def get_detail(rkey: str, uid: str, use_cache: bool = True):
            return {"wealth": {"money": 1_000_000, "isInVacation": False}, "stocks": []}

        async def get_companies(rkey: str, use_cache: bool = True):
            # 同一賽季內同時擔任 5 家董事長、2 家經理
            return [
                {
                    "_id": f"c_{i}",
                    "companyName": f"公司{i}",
                    "lastPrice": 100,
                    "totalRelease": 100,
                    "totalValue": 10_000,
                    "profit": 500,
                    "isSeal": False,
                    "chairman": "u_boss",
                    "manager": "u_boss" if i < 2 else "u_other",
                    "founder": "u_other",
                }
                for i in range(5)
            ]

        api = SimpleNamespace(
            get_museum_round_wealth_rank=get_wealth,
            get_museum_round_users=get_users,
            get_museum_player_detail=get_detail,
            get_museum_round_companies=get_companies,
        )

        career = await collect_museum_player_career(api, rounds, "u_boss", player_name="Boss")
        self.assertEqual(career["chairman_seasons"], 1)
        self.assertEqual(career["chairman_count"], 5)
        self.assertEqual(career["manager_seasons"], 1)
        self.assertEqual(career["manager_count"], 2)

        # 用 top1_count=0 的情況測試稱號：同一屆 5 家董事長不應提前觸發「企業經營教父」
        async def get_wealth_no_top1(rkey: str, use_cache: bool = True):
            return {
                "rows": [
                    {"userId": f"u_top_{i}", "name": f"Top{i}", "totalWealth": 9_000_000 - i * 1000}
                    for i in range(15)
                ]
                + [{"userId": "u_boss", "name": "Boss", "totalWealth": 1_000_000}]
            }

        api2 = SimpleNamespace(
            get_museum_round_wealth_rank=get_wealth_no_top1,
            get_museum_round_users=get_users,
            get_museum_player_detail=get_detail,
            get_museum_round_companies=get_companies,
        )
        embed, _ = await build_museum_career_message(api2, rounds, "u_boss", player_name="Boss")
        self.assertNotIn("企業經營教父", embed.description)
        officer_field = next(
            f for f in embed.fields if "經營與創辦履歷" in (f["name"] if isinstance(f, dict) else f.name)
        )
        officer_val = officer_field["value"] if isinstance(officer_field, dict) else officer_field.value
        self.assertIn("`1`** 屆（`5` 家次）", officer_val)
        self.assertIn("`1`** 屆（`2` 家次）", officer_val)

    async def test_museum_career_partial_roster_failure_requires_confirmation_for_single_name_candidate_but_allows_exact_uid(
        self,
    ) -> None:
        import bot as bot_mod
        import acgnbot.museum as museum_mod

        rounds = [
            {"round": "round01", "num": 1, "title": "第 1 期"},
            {"round": "round02", "num": 2, "title": "第 2 期"},
        ]

        async def get_rounds():
            return rounds

        async def get_users_strict(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                raise RuntimeError("HTTP 503")
            return {"u_alice_B": "Alice"}

        async def get_wealth_strict(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                raise RuntimeError("HTTP 503")
            return {"rows": [{"userId": "u_alice_B", "name": "Alice", "totalWealth": 2_000_000}]}

        async def get_detail_strict(rkey: str, uid: str, use_cache: bool = True):
            if rkey == "round01":
                raise RuntimeError("HTTP 503")
            return {"wealth": {"money": 2_000_000, "isInVacation": False}, "stocks": []}

        async def get_companies(rkey: str, use_cache: bool = True):
            return []

        fake_api = SimpleNamespace(
            get_museum_round_users_strict=get_users_strict,
            get_museum_round_users=get_users_strict,
            get_museum_round_wealth_rank_strict=get_wealth_strict,
            get_museum_round_wealth_rank=get_wealth_strict,
            get_museum_player_detail_strict=get_detail_strict,
            get_museum_player_detail=get_detail_strict,
            get_museum_round_companies=get_companies,
        )

        def _make_interaction():
            sent: list[dict] = []

            async def _defer(**kwargs):
                return None

            async def _send_followup(content=None, **kwargs):
                sent.append({"content": content, **kwargs})

            return (
                SimpleNamespace(
                    user=SimpleNamespace(id=123456),
                    response=SimpleNamespace(defer=_defer),
                    followup=SimpleNamespace(send=_send_followup),
                ),
                sent,
            )

        orig_api = bot_mod.bot.api
        orig_get_rounds = bot_mod.bot.get_verified_museum_rounds
        orig_museum_bot = museum_mod.bot
        try:
            bot_mod.bot.api = fake_api
            bot_mod.bot.get_verified_museum_rounds = get_rounds
            museum_mod.bot = bot_mod.bot

            cmd_career_fn = getattr(bot_mod.cmd_museum_career, "callback", bot_mod.cmd_museum_career)

            # 1. 名稱搜尋在 R1 名冊失敗時，即使僅有單一候選 u_alice_B 也必須跳出確認選單
            inter_name, sent_name = _make_interaction()
            await cmd_career_fn(inter_name, player="Alice")
            self.assertEqual(len(sent_name), 1)
            self.assertIsInstance(sent_name[0].get("view"), MuseumCareerSelectView)
            embed_name = sent_name[0]["embed"]
            self.assertIn("部分名冊讀取失敗", embed_name.title)
            self.assertIn("R1", embed_name.description)
            self.assertIn("u_alice_B", embed_name.description)

            # 2. 精確 UID 搜尋仍可直接自動解析並建立生涯戰績牆
            inter_uid, sent_uid = _make_interaction()
            await cmd_career_fn(inter_uid, player="u_alice_B")
            self.assertEqual(len(sent_uid), 1)
            self.assertIsNone(sent_uid[0].get("view"))
            embed_uid = sent_uid[0]["embed"]
            self.assertIn("歷屆生涯戰績牆", embed_uid.title)
            self.assertIn("部分賽季資料請求失敗", embed_uid.description)
        finally:
            bot_mod.bot.api = orig_api
            bot_mod.bot.get_verified_museum_rounds = orig_get_rounds
            museum_mod.bot = orig_museum_bot

    async def test_museum_player_distinguishes_wealth_rank_and_detail_fetch_failure_from_unranked_and_empty_stocks(
        self,
    ) -> None:
        import bot as bot_mod
        import acgnbot.museum as museum_mod

        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]

        async def get_rounds():
            return rounds

        async def get_users_strict(rkey: str, use_cache: bool = True):
            return {"u_alice": "Alice"}

        async def get_wealth_strict(rkey: str, use_cache: bool = True):
            raise RuntimeError("HTTP 502 wealth rank")

        async def get_wealth_lenient(rkey: str, use_cache: bool = True):
            return {"seasonId": "", "url": "", "rows": []}

        async def get_detail_strict(rkey: str, uid: str, use_cache: bool = True):
            raise RuntimeError("HTTP 502 player detail")

        async def get_detail_lenient(rkey: str, uid: str, use_cache: bool = True):
            return {"stocks": [], "wealth": {}}

        async def get_companies(rkey: str, use_cache: bool = True):
            return []

        fake_api = SimpleNamespace(
            get_museum_round_users_strict=get_users_strict,
            get_museum_round_users=get_users_strict,
            get_museum_round_wealth_rank_strict=get_wealth_strict,
            get_museum_round_wealth_rank=get_wealth_lenient,
            get_museum_player_detail_strict=get_detail_strict,
            get_museum_player_detail=get_detail_lenient,
            get_museum_round_companies=get_companies,
        )

        def _make_interaction():
            sent: list[dict] = []

            async def _defer(**kwargs):
                return None

            async def _send_followup(content=None, **kwargs):
                sent.append({"content": content, **kwargs})

            return (
                SimpleNamespace(
                    user=SimpleNamespace(id=123456),
                    response=SimpleNamespace(defer=_defer),
                    followup=SimpleNamespace(send=_send_followup),
                ),
                sent,
            )

        orig_api = bot_mod.bot.api
        orig_get_rounds = bot_mod.bot.get_verified_museum_rounds
        orig_museum_bot = museum_mod.bot
        try:
            bot_mod.bot.api = fake_api
            bot_mod.bot.get_verified_museum_rounds = get_rounds
            museum_mod.bot = bot_mod.bot

            cmd_player_fn = getattr(bot_mod.cmd_museum_player, "callback", bot_mod.cmd_museum_player)

            for round_arg in ("1", None):
                inter, sent = _make_interaction()
                await cmd_player_fn(inter, player="u_alice", round=round_arg)
                self.assertEqual(len(sent), 1)
                embed = sent[0]["embed"]
                self.assertIn("玩家詳情與持股資料讀取失敗", embed.description or "")
                wealth_field = next(
                    f for f in embed.fields if "財富排行" in (f["name"] if isinstance(f, dict) else f.name)
                )
                wealth_val = wealth_field["value"] if isinstance(wealth_field, dict) else wealth_field.value
                self.assertIn("財富排行榜資料讀取失敗", wealth_val)
                self.assertNotIn("未進入最終季報大富翁前段榜單", wealth_val)

            # 持股分頁在 detail_fetch_failed=True 時不應顯示「查無持股資料」
            stocks_embed, _ = museum_mod.build_museum_player_embed(
                rounds[0],
                "u_alice",
                user_map={"u_alice": "Alice"},
                companies=[],
                wealth_data=None,
                player_stocks=[],
                player_wealth={},
                active_tab="stocks",
                page=0,
                wealth_fetch_failed=True,
                detail_fetch_failed=True,
            )
            self.assertIn("玩家持股資料讀取失敗", stocks_embed.description or "")
            self.assertNotIn("查無持股資料", stocks_embed.description or "")
        finally:
            bot_mod.bot.api = orig_api
            bot_mod.bot.get_verified_museum_rounds = orig_get_rounds
            museum_mod.bot = orig_museum_bot

    async def test_museum_player_view_on_select_preserves_state_on_companies_or_roster_failure(self) -> None:
        import acgnbot.museum as museum_mod

        r1 = {"round": "round01", "num": 1, "title": "第 1 期"}
        r2 = {"round": "round02", "num": 2, "title": "第 2 期"}
        matches = [(r1, "u_alice", "Alice"), (r2, "u_alice", "Alice")]

        def _make_select_interaction(val: str):
            edits: list[dict] = []
            followups: list[dict] = []

            async def _defer(**kwargs):
                return None

            async def _edit_orig(**kwargs):
                edits.append(kwargs)

            async def _followup(content=None, **kwargs):
                followups.append({"content": content, **kwargs})

            inter = SimpleNamespace(
                data={"values": [val]},
                response=SimpleNamespace(defer=_defer),
                edit_original_response=_edit_orig,
                followup=SimpleNamespace(send=_followup),
            )
            return inter, edits, followups

        async def _ok_wealth(rk: str, use_cache: bool = True):
            return {"rows": []}

        async def _ok_detail(rk: str, uid: str, use_cache: bool = True):
            return {"stocks": [], "wealth": {"money": 1000}}

        orig_museum_bot = museum_mod.bot
        try:
            view = museum_mod.MuseumPlayerView(
                r1,
                matches,
                user_map={"u_alice": "Alice"},
                companies=[],
                wealth_data={"rows": []},
                player_stocks=[],
                selected_uid="u_alice",
                selected_round="round01",
            )

            # 1. 切換賽季時公司清單 API 失敗：保留原畫面並以 ephemeral 提示重試
            async def _fail_companies(rk: str, use_cache: bool = True):
                raise RuntimeError("HTTP 502 companies")

            async def _ok_users(rk: str, use_cache: bool = True):
                return {"u_alice": "Alice"}

            museum_mod.bot = SimpleNamespace(
                api=SimpleNamespace(
                    get_museum_round_companies=_fail_companies,
                    get_museum_round_users_strict=_ok_users,
                    get_museum_round_users=_ok_users,
                    get_museum_round_wealth_rank_strict=_ok_wealth,
                    get_museum_player_detail_strict=_ok_detail,
                )
            )
            inter1, edits1, followups1 = _make_select_interaction("round02:u_alice")
            await view._on_select(inter1)
            self.assertEqual(edits1, [])
            self.assertEqual(len(followups1), 1)
            self.assertTrue(followups1[0].get("ephemeral"))
            self.assertIn("已保留目前畫面", followups1[0]["content"])
            self.assertIn("第 2 期", followups1[0]["content"])

            # 2. 切換賽季時嚴格名冊 API 失敗（即使非嚴格版回傳空 dict）：保留原畫面並提示重試
            async def _ok_companies(rk: str, use_cache: bool = True):
                return []

            async def _fail_users_strict(rk: str, use_cache: bool = True):
                raise RuntimeError("HTTP 503 users")

            async def _lenient_empty_users(rk: str, use_cache: bool = True):
                return {}

            museum_mod.bot = SimpleNamespace(
                api=SimpleNamespace(
                    get_museum_round_companies=_ok_companies,
                    get_museum_round_users_strict=_fail_users_strict,
                    get_museum_round_users=_lenient_empty_users,
                    get_museum_round_wealth_rank_strict=_ok_wealth,
                    get_museum_player_detail_strict=_ok_detail,
                )
            )
            inter2, edits2, followups2 = _make_select_interaction("round02:u_alice")
            await view._on_select(inter2)
            self.assertEqual(edits2, [])
            self.assertEqual(len(followups2), 1)
            self.assertTrue(followups2[0].get("ephemeral"))
            self.assertIn("已保留目前畫面", followups2[0]["content"])

            # 3. 兩者皆成功時正常切換並更新原訊息
            museum_mod.bot = SimpleNamespace(
                api=SimpleNamespace(
                    get_museum_round_companies=_ok_companies,
                    get_museum_round_users_strict=_ok_users,
                    get_museum_round_users=_ok_users,
                    get_museum_round_wealth_rank_strict=_ok_wealth,
                    get_museum_player_detail_strict=_ok_detail,
                )
            )
            inter3, edits3, followups3 = _make_select_interaction("round02:u_alice")
            await view._on_select(inter3)
            self.assertEqual(len(edits3), 1)
            self.assertEqual(followups3, [])
            self.assertIn("第 2 期", edits3[0]["embed"].title)
        finally:
            museum_mod.bot = orig_museum_bot

    async def test_museum_career_zero_candidates_with_partial_failure_reports_incomplete_instead_of_not_found(
        self,
    ) -> None:
        import bot as bot_mod
        import acgnbot.museum as museum_mod

        rounds = [
            {"round": "round01", "num": 1, "title": "第 1 期"},
            {"round": "round02", "num": 2, "title": "第 2 期"},
        ]

        async def get_rounds():
            return rounds

        # 模擬 R1 第一次搜尋時名冊失敗，後續若直接進入生涯查詢則 R1 已恢復（內含真實 UID 的 Alice）
        r1_user_calls = {"n": 0}

        async def get_users_strict(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                r1_user_calls["n"] += 1
                if r1_user_calls["n"] == 1:
                    raise RuntimeError("HTTP 503 transient")
                return {"aBcDeFgHiJkLmNoPq": "Alice"}
            return {"u_other": "Other"}

        async def get_wealth_strict(rkey: str, use_cache: bool = True):
            if rkey == "round01":
                return {"rows": [{"userId": "aBcDeFgHiJkLmNoPq", "name": "Alice", "totalWealth": 3_000_000}]}
            return {"rows": []}

        async def get_detail_strict(rkey: str, uid: str, use_cache: bool = True):
            return {"wealth": {"money": 3_000_000, "isInVacation": False}, "stocks": []}

        async def get_companies(rkey: str, use_cache: bool = True):
            return []

        fake_api = SimpleNamespace(
            get_museum_round_users_strict=get_users_strict,
            get_museum_round_users=get_users_strict,
            get_museum_round_wealth_rank_strict=get_wealth_strict,
            get_museum_round_wealth_rank=get_wealth_strict,
            get_museum_player_detail_strict=get_detail_strict,
            get_museum_player_detail=get_detail_strict,
            get_museum_round_companies=get_companies,
        )

        def _make_interaction():
            sent: list[dict] = []

            async def _defer(**kwargs):
                return None

            async def _send_followup(content=None, **kwargs):
                sent.append({"content": content, **kwargs})

            return (
                SimpleNamespace(
                    user=SimpleNamespace(id=123456),
                    response=SimpleNamespace(defer=_defer),
                    followup=SimpleNamespace(send=_send_followup),
                ),
                sent,
            )

        orig_api = bot_mod.bot.api
        orig_get_rounds = bot_mod.bot.get_verified_museum_rounds
        orig_museum_bot = museum_mod.bot
        try:
            bot_mod.bot.api = fake_api
            bot_mod.bot.get_verified_museum_rounds = get_rounds
            museum_mod.bot = bot_mod.bot

            cmd_career_fn = getattr(bot_mod.cmd_museum_career, "callback", bot_mod.cmd_museum_career)

            # 1. 名稱搜尋零候選＋R1 失敗：必須回報搜尋不完整，絕不可把 "Alice" 當成 UID 而誤報找不到紀錄
            inter_name, sent_name = _make_interaction()
            await cmd_career_fn(inter_name, player="Alice")
            self.assertEqual(len(sent_name), 1)
            self.assertIsNone(sent_name[0].get("embed"))
            self.assertTrue(sent_name[0].get("ephemeral"))
            self.assertIn("名冊讀取失敗", sent_name[0]["content"])
            self.assertIn("R1", sent_name[0]["content"])
            self.assertIn("暫無法確認", sent_name[0]["content"])
            self.assertNotIn("找不到「Alice」", sent_name[0]["content"])

            # 2. 17 碼純英數玩家名稱（非明確 UID 連結）在零候選＋R1 失敗時，不可被猜測成 UID 而誤報找不到
            r1_user_calls["n"] = 0
            inter_17name, sent_17name = _make_interaction()
            await cmd_career_fn(inter_17name, player="PlayerName1234567")
            self.assertEqual(len(sent_17name), 1)
            self.assertIsNone(sent_17name[0].get("embed"))
            self.assertTrue(sent_17name[0].get("ephemeral"))
            self.assertIn("名冊讀取失敗", sent_17name[0]["content"])
            self.assertIn("暫無法確認", sent_17name[0]["content"])

            # 3. 貼上明確玩家網址（from_link_uid=True）時，即使搜尋階段 R1 失敗，仍允許直接以明確 UID 重試建牆
            r1_user_calls["n"] = 0
            inter_url, sent_url = _make_interaction()
            await cmd_career_fn(
                inter_url,
                player="https://museum.acgn-stock.com/round01/accountInfo/aBcDeFgHiJkLmNoPq",
            )
            self.assertEqual(len(sent_url), 1)
            self.assertIsNotNone(sent_url[0].get("embed"))
            self.assertIn("歷屆生涯戰績牆", sent_url[0]["embed"].title)
        finally:
            bot_mod.bot.api = orig_api
            bot_mod.bot.get_verified_museum_rounds = orig_get_rounds
            museum_mod.bot = orig_museum_bot

    async def test_player_url_uid_never_falls_back_to_same_name_other_uid(self) -> None:
        import bot as bot_mod
        import acgnbot.museum as museum_mod

        rounds = [{"round": "round01", "num": 1, "title": "第 1 期"}]
        missing_uid = "u_missing_link_uid"

        async def get_rounds():
            return rounds

        # 名冊中沒有 missing_uid，但另一位帳號 u_other 的顯示名稱恰好等於 missing_uid
        async def get_users_strict(rkey: str, use_cache: bool = True):
            return {"u_other": missing_uid}

        async def get_wealth_strict(rkey: str, use_cache: bool = True):
            return {"rows": [{"userId": "u_other", "name": missing_uid, "totalWealth": 8_000_000}]}

        async def get_detail_strict(rkey: str, uid: str, use_cache: bool = True):
            if uid == "u_other":
                return {"wealth": {"money": 8_000_000, "isInVacation": False}, "stocks": []}
            return None

        async def get_companies(rkey: str, use_cache: bool = True):
            return []

        fake_api = SimpleNamespace(
            get_museum_round_users_strict=get_users_strict,
            get_museum_round_users=get_users_strict,
            get_museum_round_wealth_rank_strict=get_wealth_strict,
            get_museum_round_wealth_rank=get_wealth_strict,
            get_museum_player_detail_strict=get_detail_strict,
            get_museum_player_detail=get_detail_strict,
            get_museum_round_companies=get_companies,
        )

        def _make_interaction():
            sent: list[dict] = []

            async def _defer(**kwargs):
                return None

            async def _send_followup(content=None, **kwargs):
                sent.append({"content": content, **kwargs})

            return (
                SimpleNamespace(
                    user=SimpleNamespace(id=123456),
                    response=SimpleNamespace(defer=_defer),
                    followup=SimpleNamespace(send=_send_followup),
                ),
                sent,
            )

        orig_api = bot_mod.bot.api
        orig_get_rounds = bot_mod.bot.get_verified_museum_rounds
        orig_museum_bot = museum_mod.bot
        try:
            bot_mod.bot.api = fake_api
            bot_mod.bot.get_verified_museum_rounds = get_rounds
            museum_mod.bot = bot_mod.bot

            cmd_player_fn = getattr(bot_mod.cmd_museum_player, "callback", bot_mod.cmd_museum_player)
            cmd_career_fn = getattr(bot_mod.cmd_museum_career, "callback", bot_mod.cmd_museum_career)

            # 1. /museum_player 單賽季（博物館玩家網址）：不可回退模糊搜尋改查 u_other
            inter_s, sent_s = _make_interaction()
            await cmd_player_fn(
                inter_s,
                player=f"https://museum.acgn-stock.com/round01/accountInfo/{missing_uid}",
                round=None,
            )
            self.assertEqual(len(sent_s), 1)
            self.assertIsNone(sent_s[0].get("embed"))
            self.assertIn("找不到", sent_s[0]["content"])
            self.assertNotIn("u_other", sent_s[0]["content"])

            # 2. /museum_player 跨賽季（正式服玩家網址）：不可回退模糊搜尋改查 u_other
            inter_c, sent_c = _make_interaction()
            await cmd_player_fn(
                inter_c,
                player=f"https://acgn-stock.com/accountInfo/{missing_uid}",
                round=None,
            )
            self.assertEqual(len(sent_c), 1)
            self.assertIsNone(sent_c[0].get("embed"))
            self.assertIn("找不到", sent_c[0]["content"])
            self.assertNotIn("u_other", sent_c[0]["content"])

            # 3. /museum_career（博物館玩家網址）：不可解析成同名 u_other 並顯示其戰績
            inter_car, sent_car = _make_interaction()
            await cmd_career_fn(
                inter_car,
                player=f"https://museum.acgn-stock.com/round01/accountInfo/{missing_uid}",
            )
            self.assertEqual(len(sent_car), 1)
            self.assertIsNone(sent_car[0].get("embed"))
            self.assertIn("找不到", sent_car[0]["content"])
            self.assertNotIn("u_other", sent_car[0]["content"])
        finally:
            bot_mod.bot.api = orig_api
            bot_mod.bot.get_verified_museum_rounds = orig_get_rounds
            museum_mod.bot = orig_museum_bot

class TestLegacyMuseumCacheCleanup(unittest.TestCase):
    def test_prune_legacy_museum_disk_cache_removes_v1_and_keeps_v2_and_companies(self) -> None:
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from ddp_client import ACGNStockClient

        with _tempfile.TemporaryDirectory() as td:
            base = _Path(td)
            # 建立舊版 v1 殘留檔
            for rel in (
                "users/round36.json.gz",
                "wealth/round36.json.gz",
                "player_stocks/round36/u1.json.gz",
            ):
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"v1")
            # 建立新版 v2 與 companies 檔（必須完整保留）
            kept_rels = (
                "companies/round36.json.gz",
                "users/v2/round36.json.gz",
                "wealth/v2/round36.json.gz",
                "player_stocks/v2/round36/u1.json.gz",
            )
            for rel in kept_rels:
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"v2")

            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=base)
            removed = client.prune_legacy_museum_disk_cache()
            self.assertEqual(removed, 3)
            self.assertFalse((base / "users/round36.json.gz").exists())
            self.assertFalse((base / "wealth/round36.json.gz").exists())
            self.assertFalse((base / "player_stocks/round36").exists())
            for rel in kept_rels:
                self.assertTrue((base / rel).is_file())

            stats = client.get_museum_disk_cache_stats()
            self.assertEqual(stats["disk_company_rounds"], 1)
            self.assertEqual(stats["disk_user_rounds"], 1)
            self.assertEqual(stats["disk_wealth_rounds"], 1)
            self.assertEqual(stats["disk_player_stocks_count"], 1)

    def test_run_museum_disk_prefetch_prunes_legacy_v1_when_all_rounds_cached(self) -> None:
        import asyncio as _asyncio
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from unittest.mock import AsyncMock as _AsyncMock
        import bot as _bot_mod
        from ddp_client import ACGNStockClient

        with _tempfile.TemporaryDirectory() as td:
            base = _Path(td)
            for rel in (
                "users/round36.json.gz",
                "wealth/round36.json.gz",
                "player_stocks/round36/u1.json.gz",
            ):
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"v1")
            kept_rels = (
                "companies/round36.json.gz",
                "users/v2/round36.json.gz",
                "wealth/v2/round36.json.gz",
                "player_stocks/v2/round36/u1.json.gz",
            )
            for rel in kept_rels:
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"v2")

            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=base)
            client.prefetch_museum_round = _AsyncMock()  # type: ignore[method-assign]

            class _FakeBot:
                def __init__(self) -> None:
                    self.api = client
                    self._museum_prefetch_state = ""

                async def get_verified_museum_rounds(self):
                    return [{"round": "round36"}]

            fake_bot = _FakeBot()
            _asyncio.run(_bot_mod.ACGNStockBot._run_museum_disk_prefetch(fake_bot, initial_delay=0.0))

            # 全賽季皆已快取時雖略過 prefetch_museum_round，但仍必須已清掉舊版 v1 殘留檔
            client.prefetch_museum_round.assert_not_awaited()
            self.assertFalse((base / "users/round36.json.gz").exists())
            self.assertFalse((base / "wealth/round36.json.gz").exists())
            self.assertFalse((base / "player_stocks/round36").exists())
            for rel in kept_rels:
                self.assertTrue((base / rel).is_file())

            stats = client.get_museum_disk_cache_stats()
            self.assertEqual(stats["disk_company_rounds"], 1)
            self.assertEqual(stats["disk_user_rounds"], 1)
            self.assertEqual(stats["disk_wealth_rounds"], 1)
            self.assertEqual(stats["disk_player_stocks_count"], 1)

    def test_ensure_legacy_museum_disk_cache_pruned_retries_after_failure(self) -> None:
        import asyncio as _asyncio
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from ddp_client import ACGNStockClient

        with _tempfile.TemporaryDirectory() as td:
            base = _Path(td)
            legacy_file = base / "users/round36.json.gz"
            kept_file = base / "users/v2/round36.json.gz"
            legacy_file.parent.mkdir(parents=True, exist_ok=True)
            kept_file.parent.mkdir(parents=True, exist_ok=True)
            legacy_file.write_bytes(b"v1")
            kept_file.write_bytes(b"v2")

            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=base)
            real_prune = client.prune_legacy_museum_disk_cache
            calls = 0

            def _flaky_prune() -> int:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise RuntimeError("transient disk error")
                return real_prune()

            client.prune_legacy_museum_disk_cache = _flaky_prune  # type: ignore[method-assign]

            async def _run() -> tuple[int, int, int]:
                first = await client.ensure_legacy_museum_disk_cache_pruned()
                self.assertFalse(getattr(client, "_legacy_museum_cache_pruned", False))
                self.assertIsNone(getattr(client, "_legacy_museum_cache_prune_task", None))
                self.assertTrue(legacy_file.exists())

                second = await client.ensure_legacy_museum_disk_cache_pruned()
                self.assertTrue(getattr(client, "_legacy_museum_cache_pruned", False))
                self.assertIsNone(getattr(client, "_legacy_museum_cache_prune_task", None))

                third = await client.ensure_legacy_museum_disk_cache_pruned()
                return first, second, third

            first, second, third = _asyncio.run(_run())
            self.assertEqual((first, second, third), (0, 1, 0))
            self.assertEqual(calls, 2)
            self.assertFalse(legacy_file.exists())
            self.assertTrue(kept_file.is_file())

    def test_ensure_legacy_museum_disk_cache_pruned_retries_after_per_file_permission_error(self) -> None:
        import asyncio as _asyncio
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from unittest.mock import patch as _patch
        from ddp_client import ACGNStockClient

        with _tempfile.TemporaryDirectory() as td:
            base = _Path(td)
            locked_file = base / "users/round36.json.gz"
            other_legacy = base / "wealth/round36.json.gz"
            kept_file = base / "users/v2/round36.json.gz"
            for p, content in (
                (locked_file, b"v1"),
                (other_legacy, b"v1"),
                (kept_file, b"v2"),
            ):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)

            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=base)
            real_unlink = _Path.unlink
            blocked_once = {"done": False}

            def _flaky_unlink(path_self: _Path, missing_ok: bool = False) -> None:
                if path_self == locked_file and not blocked_once["done"]:
                    blocked_once["done"] = True
                    raise PermissionError("file temporarily locked")
                return real_unlink(path_self, missing_ok=missing_ok)

            async def _run() -> tuple[int, int, int]:
                with _patch.object(_Path, "unlink", _flaky_unlink):
                    first = await client.ensure_legacy_museum_disk_cache_pruned()
                    # 逐檔刪除失敗時不可標記為已完成，讓下一次仍可重試
                    self.assertFalse(getattr(client, "_legacy_museum_cache_pruned", False))
                    self.assertTrue(locked_file.exists())
                    self.assertFalse(other_legacy.exists())

                    second = await client.ensure_legacy_museum_disk_cache_pruned()
                    self.assertTrue(getattr(client, "_legacy_museum_cache_pruned", False))
                    self.assertFalse(locked_file.exists())

                    third = await client.ensure_legacy_museum_disk_cache_pruned()
                return first, second, third

            first, second, third = _asyncio.run(_run())
            self.assertEqual((first, second, third), (1, 1, 0))
            self.assertTrue(kept_file.is_file())

    def test_ensure_legacy_museum_disk_cache_pruned_shares_inflight_task_concurrently(self) -> None:
        import asyncio as _asyncio
        import tempfile as _tempfile
        import threading as _threading
        from pathlib import Path as _Path
        from ddp_client import ACGNStockClient

        with _tempfile.TemporaryDirectory() as td:
            base = _Path(td)
            legacy_file = base / "users/round36.json.gz"
            legacy_file.parent.mkdir(parents=True, exist_ok=True)
            legacy_file.write_bytes(b"v1")

            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=base)
            real_prune = client.prune_legacy_museum_disk_cache
            started = _threading.Event()
            release = _threading.Event()
            calls = 0

            def _blocking_prune() -> int:
                nonlocal calls
                calls += 1
                started.set()
                release.wait(timeout=5.0)
                return real_prune()

            client.prune_legacy_museum_disk_cache = _blocking_prune  # type: ignore[method-assign]

            async def _run() -> list[int]:
                t1 = _asyncio.create_task(client.ensure_legacy_museum_disk_cache_pruned())
                await _asyncio.to_thread(started.wait, 5.0)
                t2 = _asyncio.create_task(client.ensure_legacy_museum_disk_cache_pruned())
                await _asyncio.sleep(0.02)
                # 兩者都必須等待進行中的清理完成，而非第二位直接回傳 0
                self.assertFalse(t1.done())
                self.assertFalse(t2.done())
                release.set()
                return list(await _asyncio.gather(t1, t2))

            results = _asyncio.run(_run())
            self.assertEqual(results, [1, 1])
            self.assertEqual(calls, 1)
            self.assertTrue(getattr(client, "_legacy_museum_cache_pruned", False))
            self.assertIsNone(getattr(client, "_legacy_museum_cache_prune_task", None))
            self.assertFalse(legacy_file.exists())

    def test_ensure_legacy_museum_disk_cache_pruned_retries_after_users_dir_scan_error(self) -> None:
        import asyncio as _asyncio
        import os as _os
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from unittest.mock import patch as _patch
        from ddp_client import ACGNStockClient

        with _tempfile.TemporaryDirectory() as td:
            base = _Path(td)
            users_legacy = base / "users/round36.json.gz"
            wealth_legacy = base / "wealth/round36.json.gz"
            kept_v2 = base / "users/v2/round36.json.gz"
            for p, content in (
                (users_legacy, b"v1"),
                (wealth_legacy, b"v1"),
                (kept_v2, b"v2"),
            ):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)

            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=base)
            real_scandir = _os.scandir
            blocked_once = {"done": False}
            users_dir = base / "users"

            def _flaky_scandir(path="."):
                if _Path(path) == users_dir and not blocked_once["done"]:
                    blocked_once["done"] = True
                    raise PermissionError("users dir unreadable")
                return real_scandir(path)

            async def _run() -> tuple[int, int, int]:
                with _patch("ddp_client.os.scandir", side_effect=_flaky_scandir):
                    first = await client.ensure_legacy_museum_disk_cache_pruned()
                    self.assertFalse(getattr(client, "_legacy_museum_cache_pruned", False))
                    self.assertTrue(users_legacy.exists())
                    self.assertFalse(wealth_legacy.exists())

                    second = await client.ensure_legacy_museum_disk_cache_pruned()
                    self.assertTrue(getattr(client, "_legacy_museum_cache_pruned", False))
                    self.assertFalse(users_legacy.exists())

                    third = await client.ensure_legacy_museum_disk_cache_pruned()
                return first, second, third

            first, second, third = _asyncio.run(_run())
            self.assertEqual((first, second, third), (1, 1, 0))
            self.assertTrue(kept_v2.is_file())

    def test_ensure_legacy_museum_disk_cache_pruned_retries_after_player_stocks_round_scan_error(self) -> None:
        import asyncio as _asyncio
        import os as _os
        import tempfile as _tempfile
        from pathlib import Path as _Path
        from unittest.mock import patch as _patch
        from ddp_client import ACGNStockClient

        with _tempfile.TemporaryDirectory() as td:
            base = _Path(td)
            ps_legacy = base / "player_stocks/round36/u1.json.gz"
            ps_kept = base / "player_stocks/v2/round36/u1.json.gz"
            for p, content in ((ps_legacy, b"v1"), (ps_kept, b"v2")):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(content)

            client = ACGNStockClient(cache_ttl=0, museum_cache_dir=base)
            real_scandir = _os.scandir
            blocked_once = {"done": False}
            round_dir = base / "player_stocks/round36"

            def _flaky_scandir(path="."):
                if _Path(path) == round_dir and not blocked_once["done"]:
                    blocked_once["done"] = True
                    raise PermissionError("round dir unreadable")
                return real_scandir(path)

            async def _run() -> tuple[int, int, int]:
                with _patch("ddp_client.os.scandir", side_effect=_flaky_scandir):
                    first = await client.ensure_legacy_museum_disk_cache_pruned()
                    self.assertFalse(getattr(client, "_legacy_museum_cache_pruned", False))
                    self.assertTrue(ps_legacy.exists())

                    second = await client.ensure_legacy_museum_disk_cache_pruned()
                    self.assertTrue(getattr(client, "_legacy_museum_cache_pruned", False))
                    self.assertFalse(round_dir.exists())

                    third = await client.ensure_legacy_museum_disk_cache_pruned()
                return first, second, third

            first, second, third = _asyncio.run(_run())
            self.assertEqual((first, second, third), (0, 1, 0))
            self.assertTrue(ps_kept.is_file())


class TestMuseumHotfix404AndAutocomplete(unittest.IsolatedAsyncioTestCase):
    async def test_player_detail_strict_treats_http_404_as_not_found_and_500_as_error(self) -> None:
        from ddp_client import ACGNStockClient

        calls: list[str] = []

        class _FakeResp:
            def __init__(self, status: int, body: str = "") -> None:
                self.status = status
                self.headers: dict[str, str] = {}
                self._body = body
                self.content = None

            async def text(self) -> str:
                return self._body

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class _FakeSession:
            def get(self, url: str, allow_redirects: bool = False):
                calls.append(url)
                if "/round36/accountInfo/u_absent/" in url:
                    return _FakeResp(404, "<em>404</em>")
                if "/round35/accountInfo/u_absent/" in url:
                    return _FakeResp(500, "Server Error")
                return _FakeResp(404, "<em>404</em>")

        client = ACGNStockClient(cache_ttl=60.0)
        try:
            async def fake_get_http():
                return _FakeSession()

            client._get_http = fake_get_http  # type: ignore[method-assign]

            # 1) HTTP 404: 該屆未參賽，嚴格模式不應拋錯，且應命中記憶體快取避免重複請求
            res_404 = await client.get_museum_player_detail_strict("round36", "u_absent", use_cache=True)
            self.assertTrue(res_404.get("not_found"))
            self.assertEqual(res_404["stocks"], [])
            self.assertEqual(res_404["wealth"], {})
            self.assertEqual(len(calls), 1)

            res_404_cached = await client.get_museum_player_detail_strict("round36", "u_absent", use_cache=True)
            self.assertTrue(res_404_cached.get("not_found"))
            self.assertEqual(len(calls), 1)

            # 2) HTTP 500: 真實伺服器失敗，嚴格模式必須持續拋出 RuntimeError
            with self.assertRaises(RuntimeError):
                await client.get_museum_player_detail_strict("round35", "u_absent", use_cache=False)

            # 3) collect_museum_player_career 遇到全站名冊有此人但該屆 accountInfo 404，不應誤報失敗
            async def fake_wealth(rkey: str, use_cache: bool = True):
                return {"seasonId": "s1", "url": "", "rows": [{"userId": "u_top1", "name": "Top1", "totalWealth": 100}]}

            async def fake_users(rkey: str, use_cache: bool = True):
                return {"u_absent": "AbsentPlayer"}

            async def fake_companies(rkey: str, use_cache: bool = True):
                return []

            client.get_museum_round_wealth_rank_strict = fake_wealth  # type: ignore[method-assign]
            client.get_museum_round_users_strict = fake_users  # type: ignore[method-assign]
            client.get_museum_round_companies = fake_companies  # type: ignore[method-assign]

            career = await collect_museum_player_career(
                client,
                [{"round": "round36", "num": 36, "title": "第 36 期"}],
                "u_absent",
                player_name="AbsentPlayer",
            )
            self.assertEqual(career["status"], "complete")
            self.assertEqual(career["succeeded_rounds"], 1)
            self.assertEqual(career["failed_rounds"], [])
            self.assertEqual(career["seasons_count"], 0)
        finally:
            await client.close()

    async def test_museum_player_autocomplete_prefers_ram_dedupes_and_limits_disk_reads(self) -> None:
        import acgnbot.museum as museum_mod

        disk_reads: list[str] = []
        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round35", "num": 35, "title": "第 35 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]

        class _FakeAPI:
            def _get_cached(self, key: str):
                if key == "museum:users:v2:round10":
                    return {"u_bill": "Billy", "u_other": "Alice"}
                return None

            def _read_museum_disk_sync(self, key: str):
                disk_reads.append(key)
                if key == "museum:users:v2:round36":
                    # 首個磁碟季度已湊滿 25 筆精確匹配，應停止不繼續讀取更舊季度 round35
                    out = {f"u_exact_{i}": "bil" for i in range(25)}
                    out["u_bill"] = "Billy"
                    return out
                return {"u_old": "bil"}

        class _FakeBot:
            api = _FakeAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        try:
            museum_mod.bot = _FakeBot()
            choices = await museum_mod.museum_player_autocomplete(inter, "bil")
            self.assertEqual(len(choices), 25)
            # 首個磁碟季度 round36 已湊滿 25 筆精確匹配，應立即停止不讀取更舊季度 round35
            self.assertEqual(disk_reads, ["museum:users:v2:round36"])
            # 同一 uid 應去重不重複出現
            uids = [c.value.rsplit("/", 1)[-1] for c in choices]
            self.assertEqual(len(set(uids)), len(uids))
        finally:
            museum_mod.bot = orig_bot

    async def test_museum_company_autocomplete_prefers_ram_and_handles_errors_safely(self) -> None:
        import acgnbot.museum as museum_mod

        disk_reads: list[str] = []
        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]
        ram_companies = [
            {"_id": f"c_{i}", "companyName": "黑貓", "lastPrice": 100 + i, "totalValue": 1000 * i}
            for i in range(30)
        ]

        class _FakeAPI:
            def _get_cached(self, key: str):
                if key == "museum:companies:round10":
                    return ram_companies
                return None

            def _read_museum_disk_sync(self, key: str):
                disk_reads.append(key)
                return []

        class _FakeBot:
            api = _FakeAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        try:
            museum_mod.bot = _FakeBot()
            choices = await museum_mod.museum_company_autocomplete(inter, "黑貓")
            self.assertEqual(len(choices), 25)
            # RAM 已滿 25 筆，不應觸發任何磁碟 I/O
            self.assertEqual(disk_reads, [])

            # 若底層發生例外，應安全回傳空清單而不拋錯
            class _BrokenAPI:
                def _get_cached(self, key: str):
                    raise RuntimeError("boom")

            museum_mod.bot.api = _BrokenAPI()
            self.assertEqual(await museum_mod.museum_company_autocomplete(inter, "黑"), [])
        finally:
            museum_mod.bot = orig_bot

    async def test_autocomplete_skips_network_fallback_when_e2e_budget_exhausted(self) -> None:
        from unittest.mock import patch
        import acgnbot.museum as museum_mod

        rounds = [{"round": "round36", "num": 36, "title": "第 36 期"}]
        api_called = False

        class _MissAPI:
            def _get_cached(self, key: str):
                return None

            def _read_museum_disk_sync(self, key: str):
                return None

            async def get_museum_round_companies(self, rkey: str, use_cache: bool = True):
                nonlocal api_called
                api_called = True
                return []

            async def get_museum_round_users(self, rkey: str, use_cache: bool = True):
                nonlocal api_called
                api_called = True
                return {}

        class _SlowRoundsBot:
            api = _MissAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                clock[0] += 2.1
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        try:
            museum_mod.bot = _SlowRoundsBot()
            # 模擬 get_verified_museum_rounds 已耗掉 2.1s（總預算 2.2s 僅剩 0.1s），應直接回傳 [] 不發起網路後備請求
            clock = [100.0]
            with patch.object(museum_mod.time, "monotonic", side_effect=lambda: clock[0]):
                self.assertEqual(await museum_mod.museum_company_autocomplete(inter, "黑"), [])
            clock = [200.0]
            with patch.object(museum_mod.time, "monotonic", side_effect=lambda: clock[0]):
                self.assertEqual(await museum_mod.museum_player_autocomplete(inter, "bil"), [])
            self.assertFalse(api_called)
        finally:
            museum_mod.bot = orig_bot

    async def test_concurrent_same_url_404_and_500_do_not_cross_contaminate(self) -> None:
        import asyncio
        from ddp_client import ACGNStockClient

        both_started = asyncio.Event()
        a_done = asyncio.Event()
        req_count = 0

        class _InterleavedResp:
            def __init__(self, req_id: int) -> None:
                self._req_id = req_id
                self.status = 404 if req_id == 1 else 500
                self.headers: dict[str, str] = {}
                self.content = None

            async def text(self) -> str:
                return ""

            async def __aenter__(self):
                if self._req_id == 2:
                    both_started.set()
                    await a_done.wait()
                else:
                    await both_started.wait()
                return self

            async def __aexit__(self, exc_type, exc, tb):
                if self._req_id == 1:
                    a_done.set()
                return False

        class _InterleavedSession:
            def get(self, url: str, allow_redirects: bool = False):
                nonlocal req_count
                req_count += 1
                return _InterleavedResp(req_count)

        client = ACGNStockClient(cache_ttl=60.0)
        try:
            async def fake_get_http():
                return _InterleavedSession()

            client._get_http = fake_get_http  # type: ignore[method-assign]

            res_a, res_b = await asyncio.gather(
                client.get_museum_player_detail_strict("round36", "u_race", use_cache=False),
                client.get_museum_player_detail_strict("round36", "u_race", use_cache=False),
                return_exceptions=True,
            )
            self.assertIsInstance(res_a, dict)
            self.assertTrue(res_a.get("not_found"))
            self.assertIsInstance(res_b, RuntimeError)
        finally:
            await client.close()

    async def test_autocomplete_bounded_concurrency_falls_back_to_ram_when_disk_workers_busy(self) -> None:
        import acgnbot.museum as museum_mod

        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]
        disk_called = False

        class _BusyAPI:
            def _get_cached(self, key: str):
                if key == "museum:companies:round10":
                    return [{"_id": "c1", "companyName": "黑貓", "lastPrice": 64, "totalValue": 1000}]
                if key == "museum:users:v2:round10":
                    return {"u1": "Billy"}
                return None

            def _read_museum_disk_sync(self, key: str):
                nonlocal disk_called
                disk_called = True
                return []

        class _BusyBot:
            api = _BusyAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        orig_active = museum_mod._MUSEUM_AC_ACTIVE_SCANS
        try:
            museum_mod.bot = _BusyBot()
            # 模擬背景磁碟掃描執行緒池已滿載：必須直接走 RAM 回退，不堆積新執行緒也不觸發磁碟讀取
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = museum_mod._MUSEUM_AC_MAX_CONCURRENT_SCANS
            comp_choices = await museum_mod.museum_company_autocomplete(inter, "黑貓")
            pl_choices = await museum_mod.museum_player_autocomplete(inter, "bil")
            self.assertEqual(len(comp_choices), 1)
            self.assertEqual(len(pl_choices), 1)
            self.assertFalse(disk_called)
        finally:
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = orig_active
            museum_mod.bot = orig_bot

    async def test_autocomplete_ram_fallback_caps_items_and_yields_event_loop(self):
        """磁碟掃描滿載改走 RAM 回退時，無匹配結果應受筆數上限約束且定期讓出事件迴圈。"""
        import asyncio
        from types import SimpleNamespace
        from acgnbot import museum as museum_mod

        rounds = [{"round": "round10", "label": "第10季"}]
        comp_cap = museum_mod._MUSEUM_AC_RAM_FALLBACK_COMPANY_MAX_ITEMS
        player_cap = museum_mod._MUSEUM_AC_RAM_FALLBACK_PLAYER_MAX_ITEMS

        # 刻意將唯一匹配項放在上限之後，確認掃描會在上限處提早停止而非掃完整份快取
        companies = [
            {"_id": f"c{i}", "companyName": f"未匹配公司{i}", "totalValue": 100}
            for i in range(comp_cap + 200)
        ]
        companies.append({"_id": "c_tail", "companyName": "唯一目標公司", "totalValue": 999})

        users = {f"u{i}": f"UnmatchedUser{i}" for i in range(player_cap + 200)}
        users["u_tail"] = "UniqueTargetPlayer"

        class _LargeRamAPI:
            def _get_cached(self, key: str):
                if key == "museum:companies:round10":
                    return companies
                if key == "museum:users:v2:round10":
                    return users
                return None

            def _read_museum_disk_sync(self, key: str):
                raise AssertionError("RAM fallback must not read disk")

        class _LargeRamBot:
            api = _LargeRamAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        orig_active = museum_mod._MUSEUM_AC_ACTIVE_SCANS
        try:
            museum_mod.bot = _LargeRamBot()
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = museum_mod._MUSEUM_AC_MAX_CONCURRENT_SCANS

            # 驗證掃描期間事件迴圈有讓出控制權，背景協程得以即時執行
            yielded_ticks = 0

            async def _ticker():
                nonlocal yielded_ticks
                for _ in range(3):
                    yielded_ticks += 1
                    await asyncio.sleep(0)

            tick_task = asyncio.create_task(_ticker())
            comp_choices = await museum_mod.museum_company_autocomplete(inter, "唯一目標公司")
            pl_choices = await museum_mod.museum_player_autocomplete(inter, "UniqueTargetPlayer")
            await tick_task

            self.assertEqual(comp_choices, [])
            self.assertEqual(pl_choices, [])
            self.assertGreaterEqual(yielded_ticks, 3)
        finally:
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = orig_active
            museum_mod.bot = orig_bot

    async def test_autocomplete_ram_fallback_preserves_exact_match_in_later_round(self):
        """RAM 回退有輸入關鍵字時，不可因前季滿 25 筆部分匹配而提前中止，應保留後續季度的精確匹配。"""
        from types import SimpleNamespace
        from acgnbot import museum as museum_mod

        rounds = [
            {"round": "round10", "label": "第10季"},
            {"round": "round9", "label": "第9季"},
        ]
        r10_companies = [
            {"_id": f"c10_{i}", "companyName": f"測試公司{i}", "totalValue": 100 + i}
            for i in range(30)
        ]
        r9_companies = [
            {"_id": "c9_exact", "companyName": "測試", "totalValue": 500},
        ]
        r10_users = {f"u10_{i}": f"Alice{i}" for i in range(30)}
        r9_users = {"u9_exact": "Alice"}

        class _MultiRoundRamAPI:
            def _get_cached(self, key: str):
                return {
                    "museum:companies:round10": r10_companies,
                    "museum:companies:round9": r9_companies,
                    "museum:users:v2:round10": r10_users,
                    "museum:users:v2:round9": r9_users,
                }.get(key)

            def _read_museum_disk_sync(self, key: str):
                raise AssertionError("RAM fallback must not read disk")

        class _MultiRoundRamBot:
            api = _MultiRoundRamAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        orig_active = museum_mod._MUSEUM_AC_ACTIVE_SCANS
        try:
            museum_mod.bot = _MultiRoundRamBot()
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = museum_mod._MUSEUM_AC_MAX_CONCURRENT_SCANS

            comp_choices = await museum_mod.museum_company_autocomplete(inter, "測試")
            pl_choices = await museum_mod.museum_player_autocomplete(inter, "Alice")

            self.assertGreater(len(comp_choices), 0)
            self.assertIn("c9_exact", comp_choices[0].value)
            self.assertGreater(len(pl_choices), 0)
            self.assertIn("u9_exact", pl_choices[0].value)
        finally:
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = orig_active
            museum_mod.bot = orig_bot

    async def test_autocomplete_releases_slot_on_pre_start_cancellation(self):
        """執行緒工作尚未啟動即遭逾時取消時，掃描名額必須由 Future 回呼歸還且不可漏釋。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import patch
        from acgnbot import museum as museum_mod

        rounds = [{"round": "round10", "label": "第10季"}]

        class _StubAPI:
            def _get_cached(self, key: str):
                return None

            def _read_museum_disk_sync(self, key: str):
                return []

        class _StubBot:
            api = _StubAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        loop = asyncio.get_running_loop()
        pending_futs: list[asyncio.Future] = []
        captured_workers: list = []

        def _fake_run_in_executor(executor, func, *args):
            captured_workers.append(func)
            fut = loop.create_future()
            pending_futs.append(fut)
            # 模擬排隊中尚未開始即被取消
            fut.cancel()
            return fut

        orig_bot = museum_mod.bot
        orig_active = museum_mod._MUSEUM_AC_ACTIVE_SCANS
        try:
            museum_mod.bot = _StubBot()
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = 0

            # 情境 1：Future 在啟動前即遭取消（觸發 CancelledError）
            with patch.object(loop, "run_in_executor", side_effect=_fake_run_in_executor):
                with self.assertRaises(asyncio.CancelledError):
                    await museum_mod.museum_company_autocomplete(inter, "abc")
                with self.assertRaises(asyncio.CancelledError):
                    await museum_mod.museum_player_autocomplete(inter, "xyz")
                await asyncio.sleep(0)

            self.assertEqual(museum_mod._MUSEUM_AC_ACTIVE_SCANS, 0)
            self.assertEqual(len(captured_workers), 2)

            # 情境 2：排隊中的 Future 遭 wait_for 逾時取消（回傳 [] 且名額歸還）
            timeout_futs: list[asyncio.Future] = []

            def _fake_pending_executor(executor, func, *args):
                captured_workers.append(func)
                fut = loop.create_future()
                timeout_futs.append(fut)
                return fut

            orig_wait_for = asyncio.wait_for

            async def _fast_wait_for(aw, timeout=None):
                return await orig_wait_for(aw, timeout=0.01)

            with (
                patch.object(loop, "run_in_executor", side_effect=_fake_pending_executor),
                patch.object(museum_mod.asyncio, "wait_for", side_effect=_fast_wait_for),
            ):
                comp_res = await museum_mod.museum_company_autocomplete(inter, "abc")
                pl_res = await museum_mod.museum_player_autocomplete(inter, "xyz")
                await asyncio.sleep(0)

            self.assertEqual(comp_res, [])
            self.assertEqual(pl_res, [])
            self.assertTrue(all(f.cancelled() for f in timeout_futs))
            self.assertEqual(museum_mod._MUSEUM_AC_ACTIVE_SCANS, 0)
            self.assertEqual(len(captured_workers), 4)

            # 即使取消後工作函式才被執行緒撈起，也不得重複扣減或執行磁碟掃描
            for worker in captured_workers:
                self.assertEqual(worker(), ([], False))
            self.assertEqual(museum_mod._MUSEUM_AC_ACTIVE_SCANS, 0)
        finally:
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = orig_active
            museum_mod.bot = orig_bot

    async def test_autocomplete_main_scan_preserves_exact_match_past_partial_hits_in_later_ram_round(self):
        """主掃描（背景執行緒）累積超過 50 筆公司／40 筆玩家部分匹配後，不得提前中斷而漏掉後續賽季的精確匹配。"""
        import acgnbot.museum as museum_mod

        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]
        comp_r36 = [
            {"_id": f"c_part_{i}", "companyName": f"測試_{i}", "lastPrice": 100, "totalValue": 1000 + i}
            for i in range(60)
        ]
        comp_r10 = [
            {"_id": "c_exact", "companyName": "測試", "lastPrice": 500, "totalValue": 999999}
        ]
        pl_r36 = {f"u_part_{i}": f"Alice_{i}" for i in range(50)}
        pl_r10 = {"u_exact": "Alice"}

        class _FakeAPI:
            def _get_cached(self, key: str):
                if key == "museum:companies:round36":
                    return comp_r36
                if key == "museum:companies:round10":
                    return comp_r10
                if key == "museum:users:v2:round36":
                    return pl_r36
                if key == "museum:users:v2:round10":
                    return pl_r10
                return None

            def _read_museum_disk_sync(self, key: str):
                return None

        class _FakeBot:
            api = _FakeAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        try:
            museum_mod.bot = _FakeBot()
            comp_choices = await museum_mod.museum_company_autocomplete(inter, "測試")
            pl_choices = await museum_mod.museum_player_autocomplete(inter, "Alice")

            self.assertTrue(comp_choices)
            self.assertTrue(comp_choices[0].value.endswith("/round10/company/detail/c_exact"), comp_choices[0].value)
            self.assertTrue(pl_choices)
            self.assertTrue(pl_choices[0].value.endswith("/round10/accountInfo/u_exact"), pl_choices[0].value)
        finally:
            museum_mod.bot = orig_bot

    async def test_autocomplete_main_scan_checks_disk_cache_for_exact_match_when_ram_only_has_partials(self):
        """RAM 僅有大量部分匹配（>50 公司／>40 玩家）且無精確匹配時，主掃描仍應檢查磁碟快取找回精確匹配。"""
        import acgnbot.museum as museum_mod

        disk_reads: list[str] = []
        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]
        comp_r36_ram = [
            {"_id": f"c_part_{i}", "companyName": f"測試_{i}", "lastPrice": 100, "totalValue": 1000 + i}
            for i in range(60)
        ]
        comp_r10_disk = [
            {"_id": "c_disk_exact", "companyName": "測試", "lastPrice": 500, "totalValue": 999999}
        ]
        pl_r36_ram = {f"u_part_{i}": f"Alice_{i}" for i in range(50)}
        pl_r10_disk = {"u_disk_exact": "Alice"}

        class _FakeAPI:
            def _get_cached(self, key: str):
                if key == "museum:companies:round36":
                    return comp_r36_ram
                if key == "museum:users:v2:round36":
                    return pl_r36_ram
                return None

            def _read_museum_disk_sync(self, key: str):
                disk_reads.append(key)
                if key == "museum:companies:round10":
                    return comp_r10_disk
                if key == "museum:users:v2:round10":
                    return pl_r10_disk
                return None

        class _FakeBot:
            api = _FakeAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        try:
            museum_mod.bot = _FakeBot()
            comp_choices = await museum_mod.museum_company_autocomplete(inter, "測試")
            pl_choices = await museum_mod.museum_player_autocomplete(inter, "Alice")

            self.assertIn("museum:companies:round10", disk_reads)
            self.assertIn("museum:users:v2:round10", disk_reads)
            self.assertTrue(comp_choices)
            self.assertTrue(comp_choices[0].value.endswith("/round10/company/detail/c_disk_exact"), comp_choices[0].value)
            self.assertTrue(pl_choices)
            self.assertTrue(pl_choices[0].value.endswith("/round10/accountInfo/u_disk_exact"), pl_choices[0].value)
        finally:
            museum_mod.bot = orig_bot

    async def test_player_autocomplete_main_scan_keeps_best_score_for_same_uid_across_rounds(self):
        """同一玩家 UID 跨賽季改名時，主掃描不得因較新賽季先命中部分匹配而丟棄較舊賽季的精確匹配。"""
        import acgnbot.museum as museum_mod

        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round20", "num": 20, "title": "第 20 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]

        class _FakeAPI:
            def _get_cached(self, key: str):
                if key == "museum:users:v2:round36":
                    return {"u_alice": "Alice Smith", "u_other": "Alice Wonder"}
                if key == "museum:users:v2:round20":
                    return {"u_alice": "Alice"}
                return None

            def _read_museum_disk_sync(self, key: str):
                if key == "museum:users:v2:round10":
                    return {"u_alice": "Alice", "u_other": "Alice"}
                return None

        class _FakeBot:
            api = _FakeAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        try:
            museum_mod.bot = _FakeBot()
            choices = await museum_mod.museum_player_autocomplete(inter, "Alice")
            self.assertEqual(len(choices), 2)
            # u_alice 在 round20 精確匹配(100)勝過 round36 部分匹配(90)，且同為 100 分時 round20 勝過 round10
            by_uid = {c.value.rsplit("/", 1)[-1]: c for c in choices}
            self.assertIn("u_alice", by_uid)
            self.assertTrue(by_uid["u_alice"].value.endswith("/round20/accountInfo/u_alice"), by_uid["u_alice"].value)
            self.assertIn("Alice (u_alice)", by_uid["u_alice"].name)
            # u_other 在磁碟 round10 精確匹配(100)勝過 RAM round36 部分匹配(90)
            self.assertIn("u_other", by_uid)
            self.assertTrue(by_uid["u_other"].value.endswith("/round10/accountInfo/u_other"), by_uid["u_other"].value)
            self.assertIn("Alice (u_other)", by_uid["u_other"].name)
        finally:
            museum_mod.bot = orig_bot

    async def test_player_autocomplete_ram_fallback_keeps_best_score_for_same_uid_across_rounds(self):
        """背景工作槽滿載改走 RAM 備援掃描時，同一 UID 跨賽季改名仍應保留較高分的精確匹配。"""
        import acgnbot.museum as museum_mod

        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]

        class _FakeAPI:
            def _get_cached(self, key: str):
                if key == "museum:users:v2:round36":
                    return {"u_alice": "Alice Smith", "u_bob": "Alice Bob"}
                if key == "museum:users:v2:round10":
                    return {"u_alice": "Alice"}
                return None

            def _read_museum_disk_sync(self, key: str):
                raise AssertionError("RAM fallback should not read disk")

        class _FakeBot:
            api = _FakeAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        orig_active = museum_mod._MUSEUM_AC_ACTIVE_SCANS
        try:
            museum_mod.bot = _FakeBot()
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = museum_mod._MUSEUM_AC_MAX_CONCURRENT_SCANS
            choices = await museum_mod.museum_player_autocomplete(inter, "Alice")
            self.assertEqual(len(choices), 2)
            self.assertTrue(choices[0].value.endswith("/round10/accountInfo/u_alice"), choices[0].value)
            self.assertIn("Alice (u_alice)", choices[0].name)
        finally:
            museum_mod._MUSEUM_AC_ACTIVE_SCANS = orig_active
            museum_mod.bot = orig_bot

    async def test_player_autocomplete_disk_fallback_scans_multiple_disk_rounds_for_exact_match(self):
        """磁碟回退有多個可讀季度時，在時間預算內應繼續掃描直到湊滿精確匹配，不得讀完第 1 個磁碟季度就提早中斷。"""
        import acgnbot.museum as museum_mod

        disk_reads: list[str] = []
        rounds = [
            {"round": "round36", "num": 36, "title": "第 36 期"},
            {"round": "round20", "num": 20, "title": "第 20 期"},
            {"round": "round10", "num": 10, "title": "第 10 期"},
        ]

        class _FakeAPI:
            def _get_cached(self, key: str):
                if key == "museum:users:v2:round36":
                    return {"u_alice": "Alice Smith"}
                return None

            def _read_museum_disk_sync(self, key: str):
                disk_reads.append(key)
                if key == "museum:users:v2:round20":
                    return {"u_alice": "Alice Wonder", "u_other": "Alice Two"}
                if key == "museum:users:v2:round10":
                    return {"u_alice": "Alice"}
                return None

        class _FakeBot:
            api = _FakeAPI()

            def is_blacklisted(self, uid: int) -> bool:
                return False

            async def get_verified_museum_rounds(self, *, timeout: float | None = None):
                return rounds

        inter = SimpleNamespace(
            user=SimpleNamespace(id=1),
            namespace=SimpleNamespace(round=None),
        )
        orig_bot = museum_mod.bot
        try:
            museum_mod.bot = _FakeBot()
            choices = await museum_mod.museum_player_autocomplete(inter, "Alice")
            self.assertEqual(disk_reads, ["museum:users:v2:round20", "museum:users:v2:round10"])
            self.assertEqual(len(choices), 2)
            # 第二個磁碟季度 round10 的精確匹配(100)應覆蓋前面 RAM/磁碟的部分匹配(90)並排第一
            self.assertTrue(choices[0].value.endswith("/round10/accountInfo/u_alice"), choices[0].value)
            self.assertIn("Alice (u_alice)", choices[0].name)
        finally:
            museum_mod.bot = orig_bot

if __name__ == "__main__":
    unittest.main()
