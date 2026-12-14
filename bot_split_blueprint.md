# bot.py 零行為變更模組化拆分藍圖

> 以下數據來自實際 AST 解析結果，不是人工估算：`bot.py` 目前 **12,923 行**、182 個頂層符號；`ACGNStockBot` 單一類別就佔 [L3808–L7020](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L3808-L7020)（約 3,200 行）。`ddp_client.py`（3,488 行）與 `storage.py`（2,608 行）已是獨立底層，不 import `bot`，import 時也不讀環境變數，**本藍圖不動這兩個檔案**。

---

## 1. 測試相依點盤點（tests/test_reliability.py，共 4,165 行）

測試透過 `import bot as bot_mod`（[L373](file:///c:/acgn%20bot/acgn-stock-bot/tests/test_reliability.py#L373)）載入，之後以下列方式依賴 bot.py 的內部符號：

| 符號 | 次數 | 用法 | 拆分約束 |
|---|---|---|---|
| `ACGNStockBot` | 82 | `__new__` 建立裸實例後直接呼叫 25 種內部方法；讀取 `ACGNStockBot.ddp_sync_watchdog_loop.seconds`、比對 loop 物件身分 | 留在 bot.py；`@tasks.loop`／`before_loop` 必須留在核心類別 |
| `bot`（全域實例） | 24 | `patch.object(bot_mod.bot, "is_bot_owner"/"_run_db"/...)`、`patch.object(bot_mod.bot.api, ...)`；**[L2406–2457](file:///c:/acgn%20bot/acgn-stock-bot/tests/test_reliability.py#L2406-L2457) 直接重新指派 `bot_mod.bot = bot_inst`** | 子模組要拿到**同一個實例**；重新指派只對 bot.py 內的程式碼有效（見陷阱 T2） |
| `build_status_embed` | 1 | **`patch.object(bot_mod, "build_status_embed")`**，再呼叫 `cmd_status` 與 `StatusRefreshView.refresh_btn`（[L3844–3859](file:///c:/acgn%20bot/acgn-stock-bot/tests/test_reliability.py#L3844-L3859)） | 所有呼叫端必須在 bot.py 的命名空間解析這個名稱（見陷阱 T1） |
| `StatusRefreshView` | 5 | `__new__`、`.refresh_btn`、`patch.object(..., "_sync_sys_notify_btn")` | 同上 |
| `StatusLogView` | 3 | `__new__`、`.download_log_btn` | 可搬移，需 re-export |
| `BlacklistReasonModal` | 2 | `__new__` 後呼叫 `on_submit`，同時 `bot_mod.bot` 已被替換 | **必須留在 bot.py** |
| `cmd_status`、`cmd_sync_rank_users` | 2／4 | `getattr(cmd, "callback", cmd)` | 指令留在 bot.py |
| `MEMORY_LOG_HANDLER` | 3 | `patch.object(bot_mod.MEMORY_LOG_HANDLER, "get_lines")` | 必須是單一實例 |
| `log` | 1 | `assertLogs(bot_mod.log)` | logger 名稱必須維持 `"acgn-stock-bot"` |
| `_UTC8LogFormatter`、`_format_utc8_ts`、`CATCHUP_MAX_ITEMS_PER_COMPANY` | 各 1 | 直接呼叫／讀值 | re-export |
| `discord`、`logging`、`ACGNStockClient` | 13／4／10 | `bot_mod.discord.Embed`、`bot_mod.logging.getLogger`、`bot_mod.ACGNStockClient.__new__` | **bot.py 不可刪除這三個 import**，即使看起來沒用到 |
| **bot.py 原始碼本身** | — | [L3148–3222](file:///c:/acgn%20bot/acgn-stock-bot/tests/test_reliability.py#L3148-L3222) 用 `ast.parse(bot.py)` 做靜態 call-graph 檢查（async 函式不可直接同步呼叫 `store.*`） | 程式碼一旦搬走，這項檢查就會**靜默失效**（見陷阱 T3） |

---

## 2. 盤點時發現的隱藏陷阱（拆分前必須知道）

> [!CAUTION]
> **T1 `build_status_embed` 修補穿透問題**：測試修補的是 `bot_mod.build_status_embed`。如果把 `StatusRefreshView` 搬到子模組，`refresh_btn` 會從子模組命名空間解析 `build_status_embed`，修補失效，測試的呼叫順序斷言就會失敗。→ **`StatusRefreshView` 與 `cmd_status` 留在 bot.py**，只搬移 `build_status_embed` 本體並 re-export（bot.py 內的呼叫端仍查 bot.py 的 globals，修補照樣生效）。

> [!CAUTION]
> **T2 `bot_mod.bot = bot_inst` 重新指派**：子模組持有的是注入當下的實例參照，看不到之後的重新指派。→ **黑名單／強制解綁群組（`BlacklistReasonModal`、`BlacklistManageView`、`ForceUnbindConfirmView`、`ctx_*`）全部留在 bot.py**。

> [!WARNING]
> **T3 AST 靜態護欄只掃描 bot.py**：程式碼搬進新模組後，測試仍會通過，但那些程式碼已不在檢查範圍內，等於護欄打了折扣。→ 階段 0 先把掃描範圍擴充為 `bot.py + acgnbot/**/*.py`。

> [!WARNING]
> **T4 `__main__` 雙重載入**：systemd 執行 `python bot.py` 時，bot.py 的模組名是 `__main__` 而不是 `bot`。只要任何子模組執行期 `import bot`，bot.py 就會**再被執行一次**，產生第二個 `ACGNStockBot`、重複的 log handler 和指令樹。→ 子模組**一律禁止在執行期 import bot**（只能出現在 `if TYPE_CHECKING:` 內），改由 bot.py 主動注入相依（見第 4 節）。

| # | 陷阱 | 對策 |
|---|---|---|
| T5 | 離線 stub 中，`discord.ui` 與 `discord.abc` 都是 `SimpleNamespace`，而 `sys.modules` 只登記了 `discord`、`discord.app_commands`、`discord.ext`、`discord.ext.tasks` | 新模組只能寫 `import discord`、`from discord import app_commands`、`from discord.ext import tasks`；**禁止** `from discord.ui import View`、`import discord.abc` |
| T6 | stub 沒有 `discord.Member` 等型別，型別註記一旦在 import 時求值就會出錯 | **每個新模組第一行都要有 `from __future__ import annotations`** |
| T7 | [L131–143](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L131-L143) 的常數在 import 時讀取 env，原本是在 `load_dotenv()`（L88）之後才執行 | bot.py 中 `from acgnbot.config import ...` 必須放在 `load_dotenv()` **之後**（加 `# noqa: E402`） |
| T8 | 日誌設定（basicConfig、root formatter、`MEMORY_LOG_HANDLER`）是 import 時的副作用 | 集中在 `logsetup.py`，只被 import 一次；logger 名稱固定 `"acgn-stock-bot"`，**不可改成 `__name__`** |
| T9 | 套件名稱如果叫 `bot/`，會遮蔽 `bot.py`（同目錄下 package 的解析優先於 module） | 套件命名為 **`acgnbot/`**；也不可出現 `logging.py`、`discord.py` 這類檔名 |
| T10 | `HoldingsActionView` ↔ `MuseumPlayerView` 互相引用（[L3063](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L3063-L3228)／[L11963](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L11963-L12267)） | 博物館模組改用注入方式取得 Holdings，不直接 import |
| T11 | `@bot.tree.command`／`context_menu` 需要 bot 實例；真實 discord.py 會用 callback 的 `__globals__` 解析字串型別註記 | 41 個 slash 指令與 3 個 context menu **全部留在 bot.py** |
| T12 | CI 的 `py_compile` 只列出三個檔案；deploy 的觸發條件 `**.py` 和 `git reset --hard` 則會自動涵蓋新檔 | 階段 1 起把 CI 改為也編譯 `acgnbot/`（測試只斷言 yml 中的特定字串，改這行是安全的） |
| T13 | **合併到 main 會自動部署到正式環境** | 一個階段一個 PR，合併後觀察穩定再進行下一階段；回滾方式就是 `git revert` 該 PR |

已確認不構成風險：bot.py 沒有 `global` 陳述式、沒有 `self.__x` 名稱改寫、沒有用到 `__file__` 相對路徑、沒有 `add_view` 持久化 View；也沒有任何 View 覆寫 `interaction_check`，所以 [L7025–7046](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L7025-L7046) 對 `discord.ui.View.interaction_check` 的全域黑名單 monkeypatch，對定義在其他模組的 View 一樣有效。

---

## 3. 目標架構

```
acgn-stock-bot/
├── bot.py                  # 入口（不變）：指令註冊、ACGNStockBot 核心、bot 實例、注入、re-export、黑名單群組
├── ddp_client.py / storage.py   # 不動
└── acgnbot/
    ├── __init__.py         # 空檔，禁止任何副作用
    ├── logsetup.py         # 階段 1
    ├── config.py           # 階段 1
    ├── formatting.py       # 階段 1
    ├── fuzzy.py            # 階段 1
    ├── vip.py              # 階段 1b
    ├── museum.py           # 階段 2
    ├── foundations.py      # 階段 3
    ├── season_report.py    # 階段 3
    ├── status_panel.py     # 階段 4
    ├── company_views.py    # 階段 5
    ├── subscriptions_view.py
    ├── link_preview.py
    ├── bind_view.py
    └── core/               # 階段 6（選做）：ACGNStockBot Mixins
```

```mermaid
flowchart TD
    BOT["bot.py (入口 / 指令 / 核心類別 / 注入)"]
    subgraph L0["底層 (不動)"]
        DDP[ddp_client.py]
        STO[storage.py]
    end
    subgraph L1["階段1 純函式層"]
        LOG[logsetup] --> FMT[formatting]
        CFG[config] --> FMT
        FUZ[fuzzy]
        VIP[vip]
    end
    subgraph L2["領域 View 層 (bot 由注入取得)"]
        MUS[museum]
        FND[foundations]
        SEA[season_report]
        STA[status_panel]
        CMP[company_views]
        SUB[subscriptions_view]
        LNK[link_preview]
    end
    L1 --> L0
    L2 --> L1
    CMP --> MUS
    CMP --> FND
    LNK --> CMP
    LNK --> MUS
    LNK --> FND
    BOT --> L2
    BOT --> L1
    BOT -. "install(bot=..., HoldingsActionView=...)" .-> MUS
```

依賴方向是嚴格單向：**bot.py → acgnbot → ddp_client/storage**，`acgnbot` 永遠不會反向 import `bot`。

---

## 4. 相依注入規範（避免循環 import）

**子模組寫法**（以 `museum.py` 為例；函式本體一字不改，仍直接寫 `bot.api...`）：

```python
from __future__ import annotations          # T6：必要

from typing import TYPE_CHECKING
import discord                               # T5：只能透過 discord.X 存取屬性
from ddp_client import MUSEUM_BASE_URL
from acgnbot.logsetup import log
from acgnbot.formatting import fmt_num, truncate_label, _set_timed_footer, _format_safe_error
from acgnbot.fuzzy import _score_museum_company_match, _score_museum_player_match

if TYPE_CHECKING:                            # T4：只給型別檢查器看，執行期絕不 import bot
    from bot import ACGNStockBot

# ── 執行期相依：由 bot.py 呼叫 install() 注入（刻意不給預設值，漏注入會立刻 NameError）──
bot: ACGNStockBot
HoldingsActionView: type
build_holdings_embed: object

def install(*, bot, HoldingsActionView, build_holdings_embed) -> None:
    globals().update(bot=bot, HoldingsActionView=HoldingsActionView,
                     build_holdings_embed=build_holdings_embed)
```

**bot.py 接線區塊**，緊接在 [L7022](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L7022) `bot = ACGNStockBot()` 之後：

```python
bot = ACGNStockBot()

# ── 子模組執行期相依注入（必須在任何互動發生前完成；子模組禁止 import bot）──
_museum_mod.install(bot=bot, HoldingsActionView=HoldingsActionView, build_holdings_embed=build_holdings_embed)
_foundations_mod.install(bot=bot)
_season_mod.install(bot=bot)
_status_mod.install(bot=bot)
```

**re-export 規範**：bot.py 用**明確列名**的 `from acgnbot.xxx import (A, B, ...)`，不用 `import *`，讓每個名稱都留在 `bot_mod` 上，物件身分也與原本相同（`bot_mod.X is acgnbot.xxx.X`）。

**兩條必須寫進貢獻規範的鐵律：**
1. 凡是測試以 `patch.object(bot_mod, NAME)` 修補的名稱，它的所有呼叫端都必須留在 bot.py（目前只有 `build_status_embed`）。
2. 凡是消費者需要感知 `bot_mod.bot` 被重新指派的程式碼，都必須留在 bot.py（目前是黑名單群組）。日後若一定要搬，改用 `install(get_bot=lambda: bot)` 這種晚綁定 getter，但每個函式本體都要改寫，不屬於零變更範圍。

---

## 5. 分階段計畫

### 階段 0：護欄（只動測試與 CI，不改 bot.py）

| 項目 | 內容 |
|---|---|
| 新增測試 | ① **公開符號快照**：把目前 182 個頂層名稱，加上 `discord`、`logging`、`ACGNStockClient`，凍結成清單，斷言 `hasattr(bot_mod, name)` 全數成立；② **禁止反向 import**：AST 掃描 `acgnbot/**/*.py`，確認 `if TYPE_CHECKING` 以外沒有 `import bot`／`from bot import` |
| 修改測試 | 將 [L3148](file:///c:/acgn%20bot/acgn-stock-bot/tests/test_reliability.py#L3148) 的 `ast.parse(bot.py)` 改成合併解析 `bot.py + acgnbot/**/*.py`（call-graph 本來就是依名稱比對，跨檔合併即可正常運作；`direct_hits` 一併附上檔名） |
| 風險 | 極低。目錄不存在時 glob 結果為空，行為與現在完全相同 |
| 驗證 | 標準環境與離線 stub 環境各跑一次 `python -m unittest discover -s tests -v` |

### 階段 1：純函式基礎層（約 640 行；1b 的 VIP 約 1,150 行）

全部都是零 `bot` 相依的純函式與常數，**不需要任何注入**。

| 新模組 | 職責 | 搬移內容（行號） |
|---|---|---|
| `logsetup.py` | UTC+8 日誌格式、記憶體日誌緩衝 | [L89–129](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L89-L129)：`_LOG_TZ_UTC8`、`_UTC8LogFormatter`、basicConfig 與 root formatter 迴圈、`_MemoryLogHandler`、`MEMORY_LOG_HANDLER`、`log` |
| `config.py` | env 常數與標籤表 | [L131–184](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L131-L184)（排程常數、`MUSEUM_PREFETCH_*`、`MARKET_EVENT_*`、`PRICE_FIELD_LABEL`…）、L187 `TZ_HKT`、[L249–265](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L249-L265)、L308–312 `ORDER_WATCH_LABEL`、L3247–3248 `CATCHUP_*` |
| `formatting.py` | 時間、數字、Markdown、身分顯示、錯誤遮罩 | [L190–246](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L190-L246)、L268–305、L315–347、L597–602 `_format_safe_error`、L2454–2461、L3231–3244 `_ejson_unix_*`、L3422–3444、L3735–3783 `build_bot_help_embed`、L9229–9262 `_get_memory_mb`／`_fmt_uptime`、L9824–9829、L12577–12585 |
| `fuzzy.py` | 模糊比對（也被公司與新創的 autocomplete 共用） | [L7051–7127](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L7051-L7127)、[L10874–10958](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L10874-L10958)、[L11623–11687](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L11623-L11687) |
| `vip.py`（1b，可獨立開 PR） | VIP 分紅與升級試算、`VipPlanView` | [L1232–2380](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L1232-L2380)（已驗證不引用 `bot`） |

- **bot.py 保留**：上述所有名稱的明確 re-export，import 位置放在 `load_dotenv()` 之後（T7）；同時保留 `import logging`（T8，測試會用到）。
- **CI**：`py_compile` 那行加上 `acgnbot/*.py`。
- **風險：低**。要注意的是 import 時序（env 與 logging 的副作用），以及 logger 名稱不可變。
- **驗證**：階段 0 的符號快照；`bot_mod.MEMORY_LOG_HANDLER is acgnbot.logsetup.MEMORY_LOG_HANDLER`；確認 root logger 上只有一個 `_MemoryLogHandler`；確認 `assertLogs(bot_mod.log)` 相關測試通過。

### 階段 2：博物館查詢與 View（約 1,590 行）

| 新模組 | 搬移內容 |
|---|---|
| `museum.py` | [L7321–7376](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L7321-L7376) `_resolve_museum_round`、`museum_round_autocomplete`；[L10507–10712](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L10507-L10712) Top3 embed 與 `MuseumTop3View`；L10773–10871；[L10961–11510](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L10961-L11510)（公司簡介、跨賽季搜尋、董事、`MuseumStockView`、`museum_company_autocomplete`）；[L11690–12367](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L11690-L12367)（玩家 embed、跨賽季搜尋、`MuseumPlayerView`、`museum_player_autocomplete`） |
| 留在 bot.py | `cmd_museum_top3`、`cmd_museum_stock`、`cmd_museum_player`（T11） |

- **注入**：`install(bot=..., HoldingsActionView=..., build_holdings_embed=...)`（T10）。這是第一次引入注入機制，因此放在 VIP 之後，用中等風險的模組來驗證這套做法。
- **re-export**：`ACGNStockBot` 核心會用到 `MuseumTop3View`、`build_museum_top3_embeds`，`HoldingsActionView`／`build_acgn_link_previews` 會用到其餘 Museum 符號，全部從 bot.py re-export。
- **風險：中**。可能漏注入（只有實際點按時才會報錯），也可能漏掉 re-export。
- **驗證**：新增 `acgnbot.museum.bot is bot_mod.bot` 的接線測試；在預備用的 Discord 機器人上手動冒煙：三個 museum 指令、分頁按鈕、跨賽季切換、從玩家頁跳轉到持股頁。

### 階段 3：新創查詢與商業季報 View（約 590 行）

| 新模組 | 搬移內容 |
|---|---|
| `foundations.py` | [L3447–3489](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L3447-L3489) `build_foundation_preview_embed`；[L8455–8735](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L8455-L8735)（使用者名稱解析、詳情與清單 embed、`FoundationBrowserView`、`foundation_autocomplete`） |
| `season_report.py` | [L10159–10427](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L10159-L10427) `SEASON_REPORT_TABS`、`build_season_report_embed`、`SeasonReportView` |
| 留在 bot.py | `cmd_foundations`、`cmd_sub/unsub_foundation`、`cmd_season_report` |

- **注入**：兩個模組都只需要 `install(bot=bot)`。
- **re-export**：`_format_foundation_user_link`、`_resolve_foundation_user_names`（尚在 bot.py 的 `build_company_election_embed` 會用到）。
- **風險：低～中**。
- **驗證**：接線測試；手動冒煙 `/foundations` 的選單與詳情、`/season_report` 的五個分頁、貼上新創網址觸發預覽。

### 階段 4：狀態監控與日誌面板（約 310 行）

| 新模組 | 搬移內容 |
|---|---|
| `status_panel.py` | [L9265–9474](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L9265-L9474) `_build_round_countdown_text`、`build_status_embed`；[L9608–9704](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L9608-L9704) `build_status_log_embed`、`StatusLogView` |
| **刻意留在 bot.py** | [L9477–9605](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L9477-L9605) `StatusRefreshView`、L9707–9723 `cmd_status`（T1） |

- **注入**：`install(bot=bot)`。`MEMORY_LOG_HANDLER` 從 `logsetup` import，所以和測試修補的是同一個實例。
- **re-export**：`build_status_embed`（測試修補的目標）、`build_status_log_embed`、`StatusLogView`。
- **風險：中**。這一區的測試最密集，但都有覆蓋。`test_status_log_view_download_btn_*` 與 `test_status_user_install_count_*` 第 7 段（defer 先於 build）是主要驗收依據。
- **之後的選項**：若想把 `StatusRefreshView` 也搬走，需要讓 `refresh_btn` 改呼叫注入的 `lambda: build_status_embed()`（在 bot.py 晚綁定），屬於改寫，不在本藍圖範圍內。

### 階段 5：市場互動 Views（約 2,530 行，建議拆成 5a／5b／5c 三個 PR）

| 子階段 | 新模組 | 搬移內容 |
|---|---|---|
| 5a | `company_views.py` | [L350–596](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L350-L596)、[L603–1228](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L603-L1228)（公司 embed、`CompanyDashboardView`）；L2383–2451 `build_portfolio_dividends_embed`；[L3063–3228](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L3063-L3228) `HoldingsActionView`；L3251–3419 `format_tax_summary`、`build_holdings_embed` |
| 5b | `subscriptions_view.py` | [L2464–3060](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L2464-L3060)（訂閱 embed、取消選項、管理員工具、`UnsubscribeView`）；L7227–7318、L7379–7400 的 `channel_*_autocomplete` |
| 5c | `link_preview.py`、`bind_view.py` | [L3492–3732](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L3492-L3732) `build_acgn_link_previews`；[L7475–7671](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L7475-L7671) `BIND_*` 常數與 `BindVerifyView` |

- **依賴**：`company_views` 直接 import `museum`（取得 `MuseumPlayerView` 等）與 `foundations`；`museum` 仍透過注入取得 Holdings，所以沒有循環。`link_preview` 是最上層，只往下 import。
- **注入**：各模組 `install(bot=bot)`。博物館接線改為傳入從 `company_views` re-export 回 bot.py 的 `HoldingsActionView`。
- **風險：中～高**。行數最多、跨模組引用最密，但仍是純搬移。
- **驗證**：每個子 PR 都跑完整套件；手動冒煙 `/stock` 的五個分頁、`/me`、`/player`、持股按鈕、`/unsubscribe` 多選、`@Bot + 網址` 預覽、`/bind` 完整流程。

### 階段 6（選做）：ACGNStockBot 拆成 Mixin（約 2,200 行）

已驗證以下方法群組都**沒有呼叫 `super()`**，而且在階段 1～5 完成後，它們用到的模組全域名稱全部來自 `acgnbot` 底層，因此可以直接掛回：

| Mixin（`acgnbot/core/`） | 行號 | 備註 |
|---|---|---|
| `OwnerAccessMixin` | [L3884–4041](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L3884-L4041) | 類別屬性 `OWNER_CACHE_*` 一起搬。測試是在實例上覆寫這些屬性，經由 MRO 查找不受影響 |
| `HealthNoticeMixin` | L4307–4425、[L4437–4644](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L4437-L4644) | 含 `_check_ddp_sync_watchdog`（測試呼叫 27 次） |
| `FoundationTrackerMixin` | [L6280–6622](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L6280-L6622) | |
| `MarketEventMixin` | L5523–5555、[L6749–7020](file:///c:/acgn%20bot/acgn-stock-bot/bot.py#L6749-L7020) | |
| `RealtimeFeedMixin`（最後才做） | L5298–5521、L5557–6277、L6626–6745 | 包含投遞鎖與 `_deliver_to_channel`，是最關鍵的路徑 |

- **留在核心類別**：`__init__`、`setup_hook`、`close`（含 `super().close()`）、`on_ready`／`on_disconnect`／`on_resumed`、**所有 `@tasks.loop` 與 `before_loop`**、`_run_db`、`_get_meta_json_lock`、賽季排程。
- **掛回方式**：`class ACGNStockBot(OwnerAccessMixin, HealthNoticeMixin, ..., discord.Client):`，`discord.Client` 一定放最後。Mixin 不定義 `__init__`，也不可與 `discord.Client` 的方法同名。
- **風險：高**。測試會直接呼叫 25 種內部方法，這反而提供了很好的回歸覆蓋。建議每個 Mixin 各開一個 PR。

---

## 6. 每個 PR 都要做的驗證

1. **AST 等價比對**（證明是純搬移，函式本體一字未改）：

```python
# 比對「舊 bot.py」與「新 bot.py + acgnbot/**」中同名定義的 AST
import ast, glob, subprocess
def defs(src):
    return {n.name: ast.dump(n) for n in ast.parse(src).body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
old = defs(subprocess.check_output(["git", "show", "origin/main:bot.py"]).decode("utf-8"))
new = {}
for p in ["bot.py", *glob.glob("acgnbot/**/*.py", recursive=True)]:
    new.update(defs(open(p, encoding="utf-8").read()))
diff = [k for k, v in old.items() if new.get(k) != v]
print("NOT IDENTICAL:", diff)   # 只允許空清單（階段 6 改為比對方法層級）
```

2. **兩種環境的測試**：標準環境 `pip install -r requirements.txt` 後跑 `python -m unittest discover -s tests -v`；**零依賴環境**用全新 venv、不裝任何套件，跑同一個指令，強制走 stub。
3. **指令樹快照**（真實 discord.py 環境，不需要連線）：`[c.to_dict(bot.tree) for c in bot.tree.get_commands()]` 輸出成 JSON，比對 PR 前後完全一致，確保 Discord 端不會因此觸發指令重新同步。
4. **Code review**：使用 `git diff --color-moved=dimmed-zebra`，搬移的區塊會以淡色顯示，審查者只需要看 import 與接線。
5. **部署後**：deploy.yml 的健康檢查（`failed_subs == 0`）通過，再針對該階段做手動冒煙；有異常就 `git revert` 該 PR。

---

## 7. 完成後的預期樣貌

| | 階段 1～5 完成後 | 加上階段 6 |
|---|---|---|
| bot.py 行數 | 約 6,100 | 約 3,900 |
| bot.py 剩餘內容 | 文件字串、import 與 re-export、`ACGNCommandTree`、`ACGNStockBot`、bot 實例與接線、全域 View 黑名單檢查、`company_autocomplete`／`user_autocomplete`、41 個 slash 指令、黑名單／強制解綁群組、`on_app_command_error`、`__main__` | 同左，但 `ACGNStockBot` 只剩核心生命週期與排程 |

> [!NOTE]
> 類別搬移後 `__module__` 會變成 `acgnbot.xxx`。這只會出現在 discord.py 的例外日誌字串中，不影響任何功能；目前也沒有測試或程式碼依賴 `__module__`。
