# ACGN Stock Discord Bot

專為 [ACGN 股票交易市場（acgn-stock.com）](https://acgn-stock.com/)打造的 Discord 機器人，支援即時行情查詢、原生股價走勢／K 線與 9 種投資／排行／歷史分析圖表、VIP 加權分紅試算、商業季度排行榜、歷史博物館跨賽季查詢，以及基於 Meteor DDP 長連線的即時推播通知。

## 立即安裝 Bot

- **[點此安裝 ACGN Stock Bot](https://discord.com/oauth2/authorize?client_id=1577731105245634661)**
  - **新增至伺服器**：可使用全部指令，包含頻道即時推播與訂閱通知（`/sub_*`）。
  - **新增至我的應用程式**：可在任意伺服器、群組或私訊使用所有查詢、綁定、分紅試算、歷史博物館與排行榜指令。

## 核心特色

* **互動式公司儀表板（`/stock`）**：整合參考價格、最後價格、當季營收、董事長／經理、本益比、即時買賣單、股東持股排行、角色簡介與經理人競選狀況（公開卡片，支援模糊搜尋、前後翻頁、下拉選單查看股東持股，以及「🔒 我的持股」私密按鈕查看個人部份）。

* **原生數據視覺化圖表（`/chart` 與 9 種分析圖表）**：全程於記憶體即時繪製 Discord 深色主題 PNG 圖表，涵蓋公司股價折線圖、OHLC K 線圖（MA5／MA10、1 小時至全賽季切換）、買賣盤深度圖、股權集中度甜甜圈圖（獨立切分市場未成交「掛賣中」股數）、VIP Lv.5 競爭線、資產配置圖、預估分紅排行圖、單季 10% 消費額度分佈圖、季報 Top 10 長條圖，以及歷史博物館跨賽季角色／玩家雙面板走勢圖。

* **連結即時預覽與右鍵快捷選單**：支援訊息右鍵／長按選單「**解析 ACGN 連結**」、「**查看此訊息股價圖表**」、「**快速訂閱此訊息標的**」，以及使用者右鍵「**查詢 ACGN 玩家檔案**」、「**管理此成員本頻道訂閱**」；聊天室 `@Bot` 貼上 `acgn-stock.com` 或 `museum.acgn-stock.com` 網址亦可自動回覆互動預覽卡片（公司／玩家／新創／歷史賽季），並在 `/stock`、`/player`、`/bind`、`/dividends`、`/museum_*` 等指令支援直接貼網址查詢。

* **帳號綁定與分紅試算**：透過 `/bind` 綁定 ACGN 帳號後，可用 `/set_display_name` 自訂公開顯示名稱（取代雜湊信箱），在 `/stock` 公開公司卡片點擊「🔒 我的持股」私密查看個人持股、VIP 等級與本季預估分紅，並可用 `/dividends` 與 `/vip_plan`（預設私密回覆）統計本季總分紅與消費規劃。

* **DDP WebSocket 即時推播與斷線自動補回**：使用單一持久 WebSocket 長連線即時監聽股價變動、目標價觸發、新掛買賣單、實際成交紀錄、系統市場事件，以及新創發起、即時投資異動追蹤與 12 小時到期結算（上市成功後可自動轉為正式公司訂閱），所有通知皆自動 `@mention` 訂閱者；若遭伺服器限流／重啟／斷線恢復後自動補發遺漏通知（6 小時內有限補發，每家公司每類事件上限 8 筆，避免重連洗版）。

* **商業季報與歷史博物館**：`/season_report` 支援五大排行榜（營利、熱門、市值、資本額、大富翁）即時切換與前後翻頁；`/museum_top3` 以多卡片呈現各賽季前三名的角色圖像、股價、董事長與經理；`/museum_stock` 與 `/museum_player` 跨賽季搜尋並支援多頁互動選單切換；另提供 `/museum_history` 角色歷屆身價編年史、`/museum_career` 玩家歷屆生涯戰績牆與 `/museum_gacha` 傳奇角色盲盒抽卡。

* **身分徽章與自動化維運**：自動標示系統（`⚙️ [系統]`）、金管會（`🏛️ [金管會]`）等特殊身分徽章；於 `/status` 提供**一鍵開關系統監控通知頻道**，集中接收 Bot 啟動／重啟／關閉、DDP 斷線／恢復、伺服器限流警報、換賽季清理公告（並自動於原訂閱頻道通知訂閱被解除的使用者）與歷史博物館 `sites.ts` 新賽季自動更新通知；另內建 SQLite 線上熱備份（`/db_backup`、GCS 異地同步、啟動異常自動還原）及 GitHub Actions 自動部署與手動還原流程（`deploy.yml`、`db-restore.yml`）。

## 指令一覽

### 市場、帳號與持股查詢

| 指令 | 說明 |
| ----- | ----- |
| `/help` | 開啟互動式指令指南與功能分類導覽（私密顯示，支援下拉切換各分類說明） |
| `/stock` | 整合查詢公司股價、董事長／經理、本益比、即時買賣單、股東持股排行、角色簡介與經理人競選狀況（公開卡片，支援模糊搜尋、按鈕切換、翻頁、「🔒 我的持股」、「📈 走勢與K線」、「📊 買賣盤深度」、「🍩 股權分佈（含掛賣中股數）」與「👑 VIP 競爭線」快速按鈕） |
| `/chart` | 原生繪製公司股價走勢圖（折線）與 OHLC K 線圖（含 MA5／MA10 均線與掛牌價參考線），支援 1 小時／6 小時／24 小時／7 天／30 天／全賽季互動按鈕即時切換 |
| `/bind` | 透過「個人簡介驗證碼」先驗證帳號所有權再綁定你的 ACGN 帳號（支援直接輸入 ACGN User ID、貼上帳號網址或從選單挑選；採 1 對 1 唯一綁定，驗證後可刪除簡介驗證碼），綁定後即可在 `/stock` 點擊「🔒 我的持股」或使用 `/me`、`/dividends`、`/vip_plan`、`/museum_career` 查詢個人數據 |
| `/unbind` | 解除目前 Discord 帳號與 ACGN 帳號的綁定 |
| `/set_display_name` | 為已綁定的 ACGN 帳號設定公開顯示名稱（可一鍵套用 Discord 暱稱取代雜湊信箱，或留空清除） |
| `/me` | 快速查看自己已綁定 ACGN 帳號的財富、餘額、消費券、渡假狀態與持股（含董事長／經理標註；預設私密回覆，附「🍩 資產配置圖」、「📊 分紅排行圖」與「🏛️ 查詢歷史博物館」按鈕，私密狀態自動沿用） |
| `/dividends` | 一次統計所有持股公司的本季預估總分紅（含各公司個人 VIP 加權；附「📊 預估分紅排行圖」與「🍩 資產與持股配置圖」按鈕） |
| `/vip_plan` | 查看本季產品已購明細（消費券／現金分拆與最近紀錄）、單季 10% 剩餘購買額度、VIP 超額／缺額與下季消費預估（支援保級／升下一級／逐階升級試算 Lv.1～5／購買明細四頁切換，附「💳 單季消費額度圖」與「👑 VIP Lv.5 競爭線圖」按鈕；亦可指定 `company` 查單一公司全門檻） |
| `/player` | 模糊搜尋或從選單選取玩家，查詢上季度財富、帳號餘額、剩餘消費券、渡假狀態與持股清單（含董事長／經理標註；附「🍩 資產配置圖」、「📊 分紅排行圖」與「🏛️ 查詢歷史博物館」按鈕，留空查自己時預設私密） |
| `/foundations` | 查看目前所有進行中的新創計畫清單、12 小時截止倒數與達標人數進度（支援模糊篩選，詳情卡片與新創連結預覽皆附「🔔 追蹤此新創投資」快速按鈕） |
| `/market_events` | 查看目前股價更新、高價釋股、低量釋股區間倒數與高低價門檻 |
| 訊息右鍵「解析 ACGN 連結」 / `@Bot + 網址` | 解析訊息中的 `acgn-stock.com`（公司／玩家／新創）與 `museum.acgn-stock.com`（歷史公司／歷史玩家／賽季季報）連結並即時回覆互動預覽卡片；`@Bot` 未附相關連結時回覆 Bot 使用說明（支援個人與伺服器安裝） |
| 訊息右鍵「查看此訊息股價圖表」 / 「快速訂閱此訊息標的」 | 直接針對訊息中提及的公司連結快速繪製股價走勢圖，或開啟互動面板快速訂閱該公司通知 |
| 使用者右鍵「查詢 ACGN 玩家檔案」 / 「管理此成員本頻道訂閱」 | 快速查詢已綁定成員的 `/player` 檔案面板，或供頻道管理人員快速管理該成員在本頻道的訂閱 |

### 商業季報與歷史博物館

| 指令 | 說明 |
| ----- | ----- |
| `/season_report` | 查看最新一期商業季度報告（營利、熱門、市值、資本額、大富翁五榜切換、分頁與 Top 10 橫向長條圖） |
| `/museum_top3` | 以多卡片查看歷史博物館各賽季前 3 名（公司總市值／股價／營利／資本額＋玩家財富五榜切換；支援彈性輸入賽季數字如 `17`、`第17期`） |
| `/museum_stock` | 跨賽季模糊查詢歷史博物館公司詳細資料（公司總覽／角色簡介／歷史股東排行分頁切換，附「📈 跨賽季股價／市值曲線」圖表按鈕；留空自動跨全賽季搜尋，支援名稱、標籤、錯字容錯與貼網址） |
| `/museum_player` | 跨賽季模糊查詢歷史博物館玩家資料（留空自動跨全賽季搜尋；總覽含估算總資產、賽季結算現金、持股參考市值、渡假狀態與最終季報財富排行，附歷史持股明細分頁與「📈 跨賽季財富曲線」圖表按鈕，支援跨賽季多頁選單切換、貼網址與一鍵查詢本賽季資料） |
| `/museum_history` | 角色「歷屆身價編年史」：彙整指定角色在歷屆歷史賽季的結算股價、總市值、市值排名與三強次數，繪製跨賽季雙面板走勢圖 |
| `/museum_career` | 玩家「歷屆生涯戰績牆」（留空查詢已綁定帳號）：彙整跨賽季財富與大富翁排名走勢圖、歷任董事長／經理／創辦人履歷與常駐愛股 |
| `/museum_gacha` | 歷史「傳奇角色盲盒」：隨機抽取歷史賽季角色並依該屆排名評定稀有度（SSR／SR／R／N）與短評，支援全角色池／歷屆三強切換與一鍵檢視歷屆走勢 |

### 即時推播與訂閱管理

| 指令 | 說明 |
| ----- | ----- |
| `/sub_schedule` / `/unsub_schedule` | 訂閱或取消公司定時推播通知（支援 1～1440 分鐘週期） |
| `/sub_price` / `/unsub_price` | 訂閱或取消公司股價更新即時通知 |
| `/sub_target` / `/unsub_target` | 訂閱或取消指定價位達標通知（可選高於／低於、一次性或重複觸發） |
| `/sub_orders` / `/unsub_orders` | 訂閱或取消公司新掛出的買單／賣單即時通知（可選是否同時追蹤玩家主動撤單通知） |
| `/sub_trades` / `/unsub_trades` | 訂閱或取消公司即時成交紀錄追蹤（可設最低成交金額門檻） |
| `/sub_market_events` / `/unsub_market_events` | 訂閱或取消股價更新、高價釋股與低量釋股通知（支援剛觸發＋進區間提早 0～60 分鐘預警） |
| `/sub_foundation` / `/unsub_foundation` | 訂閱或取消新創計畫發起與結果通知 |
| `/sub_foundation_invest` / `/unsub_foundation_invest` | 訂閱或取消指定新創計畫的即時投資異動追蹤（新投資人加入或既有投資人加碼皆即時通知），並可透過互動多選選單設定上市成功後自動轉追蹤的正式公司通知（股價／掛單／成交／VIP，可選 0～4 項；結算後自動清理新創追蹤紀錄） |
| `/sub_vip` / `/unsub_vip` | 訂閱或取消 VIP 監察通知（支援 `all_vip` 全部 VIP 公司、`all_holdings` 全部持股公司與 `company` 單一公司；通知個人實際升級與 Lv.5 降級、公司整體 Lv.5 名單進出，以及僅在本人位於 Lv.5 第 7 名時啟用的全數 Lv.4 威脅提醒） |
| `/subscriptions` | 列出本頻道所有訂閱（統一 9 類顯示順序），並可切換私密「我的全部訂閱」面板跨伺服器與私訊檢視及退訂 |
| `/unsubscribe` | 開啟互動多選選單，一次勾選取消你在本頻道的各項訂閱（Discord 管理人員可額外選取取消非管理成員的訂閱） |

### 玩家名冊與系統管理

| 指令 | 說明 |
| ----- | ----- |
| `/user_add` | 於個人名冊獨立釘選玩家置頂並設定自訂別稱（亦支援直接貼上 User ID；每位 Discord 使用者獨立、跨伺服器與私訊同步且互不影響） |
| `/user_remove` | 取消個人名冊中的玩家釘選與自訂別稱（不影響其他使用者或公開排行榜名冊） |
| `/sync_rank_users` | 從最新一季財富排行榜批次匯入玩家至下拉選單；季初無排行榜時自動改從新創／公司／金管會匯入活躍玩家（全域 10 分鐘冷卻） |
| `/set_intervals` | 查看或即時調整背景排程週期與 DDP 斷線通知寬限期（免重啟，設定自動保存，限 Bot 擁有者） |
| `/status` | 查看 Bot 連線狀態、記憶體、賽季實時倒數進度條、排程健康度與記憶體／本地博物館快取統計，並提供清除快取、立即背景預熱、**即時查看／下載最近日誌**與**一鍵開關系統監控通知頻道**（斷線／重啟／限流／換季清理／博物館更新）（限 Bot 擁有者） |
| `/db_optimize` | 清理過期資料／失效頻道訂閱、補齊索引並執行 SQLite `VACUUM` 壓縮（支援 `dry_run` 預覽，限 Bot 擁有者） |
| `/db_backup` | 立即建立 SQLite 線上熱備份（`.db.gz` + `.sha256`）並可同步至 GCS；預設不附檔，必要時可設 `attach_file=True` 透過私密附件下載副本（限 Bot 擁有者） |
| `/blacklist` / 右鍵「管理 Bot 黑名單」 | 管理 Bot 全域黑名單（支援斜線指令新增／移出／查看，或對使用者右鍵／長按「應用程式 → 管理 Bot 黑名單」快速封鎖／解封；被封鎖者跨伺服器與私訊均無法使用任何功能，並預設清除其所有既有訂閱；限 Bot 擁有者／管理員） |
| `/force_bind` | 強制綁定指定 Discord 帳號與 ACGN 帳號（略過個人簡介驗證，支援 `overwrite` 覆蓋衝突綁定，適用於無法編輯簡介等例外情境；限 Bot 擁有者／管理員） |
| `/force_unbind` / 右鍵「強制解除 ACGN 綁定」 | 強制解除指定 Discord 帳號（ID／`@提及`）或 ACGN 帳號（User ID／個人頁網址）的綁定紀錄，支援擁有者專屬選單補全（限 Bot 擁有者／管理員） |

## 專案結構

```
.
├── bot.py                          # Discord Bot 組合根（ACGNStockBot、49 指令／7 右鍵薄 wrapper、動態 install() 注入與向後相容 re-export）
├── acgnbot/                        # 領域模組套件（嚴格單向相依，執行期禁止反向 import bot）
│   ├── __init__.py                 # 套件標記（零執行期副作用）
│   ├── protocols.py                # 內部 Mixin 共享之純型別主機契約（BotHost，零執行期相依）
│   ├── logsetup.py                 # UTC+8 日誌格式器與記憶體環狀日誌緩衝（MEMORY_LOG_HANDLER）
│   ├── config.py                   # 環境變數組態常數、市場事件與身分徽章標籤對照表
│   ├── formatting.py               # 時間戳、數值、Discord Markdown、身分顯示與錯誤遮罩格式化工具
│   ├── fuzzy.py                    # 玩家名冊與歷史博物館公司／玩家多權重模糊搜尋引擎
│   ├── help_view.py                # /help 互動式分類指南（HelpView）與 @Bot 提及說明 Embed
│   ├── vip.py                      # VIP 分紅加權、Lv.0→Lv.5 逐階升級試算、Lv.5 競爭線與 VipPlanView
│   ├── vip_alerts.py               # VIP 升級／Lv.5 降級、公司 Lv.5 名單異動與第 7 名專屬全數 Lv.4 威脅監察輪詢與 Embed
│   ├── museum.py                   # 歷史博物館 Top 3、公司／玩家跨賽季查詢、自動補全與互動分頁 Views
│   ├── museum_fun.py               # 歷史博物館角色歷屆編年史（/museum_history）、玩家生涯戰績牆（/museum_career）與傳奇盲盒抽卡（/museum_gacha）
│   ├── ai_storyteller.py           # AI 博物館說書人（支援通用 OpenAI 相容端點與 Gemini API、LRU+TTL 快取、Single-Flight、SQLite 持久化限流與 SSRF 防護）
│   ├── foundations.py              # 新創計畫清單／詳情／連結預覽／即時投資異動 Embed、FoundationBrowserView、FoundationInvestSetupView 與自動補全
│   ├── season_report.py            # 商業季度五大排行榜 Embed 與 SeasonReportView 分頁面板
│   ├── status_panel.py             # /status 運行狀態、賽季倒數與即時日誌檢視／下載面板（StatusLogView）
│   ├── charts.py                   # 原生股價走勢圖、OHLC K 線圖（MA5／MA10）與 9 種投資／排行／歷史分析 PNG 繪圖引擎
│   ├── company_views.py            # /stock 五頁公司儀表板（CompanyDashboardView）、圖表切換面板（CompanyChartView）、分紅統計與玩家持股面板（HoldingsActionView）
│   ├── subscriptions_view.py       # 頻道與跨頻道訂閱總覽、多選退訂面板（UnsubscribeView）與 channel_* 自動補全
│   ├── link_preview.py             # 主站與歷史博物館網址批次解析與互動預覽卡片組裝
│   ├── bind_view.py                # 個人簡介驗證碼產生、雙軌帳號查驗與 BindVerifyView 綁定互動面板
│   ├── operational_lifecycle.py    # 維運生命週期 Mixin（系統通知／重啟／啟動檢查與 SQLite 熱備份／GCS／排程）
│   ├── admin_commands.py           # 管理／同步指令實作、右鍵選單（黑名單／強制解綁）、互動元件與自動補全
│   ├── foundation_runtime.py       # 新創計畫執行期 Mixin（到期結算排程、自動轉追蹤與即時投資異動快照）
│   ├── museum_sync.py              # 歷史博物館賽季同步、快取預熱與自動更新公告 Mixin
│   ├── museum_commands.py          # 歷史博物館斜線指令實作（6 個 /museum_*）
│   ├── ddp_health.py               # DDP 長連線健康監控、斷線寬限告警與固定 30 秒同步看門狗 Mixin
│   ├── round_scheduler.py          # 官方賽季起訖精準排程、換季自動清理與退訂公告補發 Mixin
│   ├── realtime_dispatcher.py      # 即時事件派發、頻道通知投遞、水位線與市場視窗提醒 Mixin
│   └── user_commands.py            # 一般玩家斜線指令（含 /season_report）、右鍵選單與快速訂閱互動
├── ddp_client.py                   # Meteor DDP 客戶端、WebSocket 即時監聽與博物館資料抓取
├── storage.py                      # SQLite 持久化儲存層（訂閱、綁定、玩家名冊、全域黑名單、熱備份與系統狀態）
├── requirements.txt                # Python 相依套件清單
├── .env_example                    # 環境變數設定範本
├── license.md                      # MIT 開源授權條款
├── SECURITY.md                     # 安全回報政策
├── terms.md                        # 服務條款
├── privacy.md                      # 隱私權政策
├── tests/
│   ├── command_signature_manifest.json # 49 個斜線指令與 7 個右鍵選單簽名契約清單
│   ├── test_storage.py             # 核心資料庫單元測試（綁定、個人名冊、黑名單、換季、熱備份與優化）
│   ├── test_reliability.py         # 通知可靠性、DDP 背壓、價格鎖、跨來源配對、SSRF 防護與跨模組 AST 架構護欄測試
│   ├── test_charts.py              # 原生股價走勢圖／K 線圖與各項分析圖表渲染、DDP RPC 查詢與互動切換面板單元測試
│   ├── test_museum_fun.py          # 歷史博物館歷屆編年史、玩家生涯戰績牆、傳奇盲盒抽卡與 UID 嚴格隔離回歸測試
│   ├── test_ai_storyteller.py      # AI 博物館說書人限流、快取、Single-Flight、防注入淨化與按鈕整合單元測試
│   ├── test_backup_and_restart_hardening.py # 備份異常保護鎖、GCS 待補傳佇列、換季基準快照與 SIGTERM 優雅關機回歸測試
│   ├── test_modularization_contracts.py # 模組化行為契約基線測試（49 指令、7 右鍵選單、6 Loop、MRO 與零反向依賴護欄）
│   └── test_live_ddp_rpc.py        # opt-in 正式服 DDP RPC、季報與歷史博物館契約整合測試（日常 CI 略過）
└── .github/
    ├── dependabot.yml              # Dependabot 每週相依套件與 Actions 自動更新檢查
    └── workflows/
        ├── ci.yml                  # Pull Request 多版本 Python（3.11–3.13）自動編譯與單元測試工作流程
        ├── deploy.yml              # GitHub Actions 自動測試、SSH 部署、健康檢查與失敗自動回滾工作流程
        ├── db-restore.yml          # 手動觸發之本機／GCS 資料庫備份檢視、二次確認還原與失敗自動回滾工作流程
        └── live-api-contract.yml   # 每週定期與手動觸發的正式服 API 契約整合測試工作流程
```

**模組分層與單向依賴設計**：本專案維持 `bot.py -> acgnbot/ -> ddp_client.py / storage.py` 的嚴格單向依賴。`ACGNStockBot` 直接繼承 `discord.Client` 並組合 6 個領域 Mixin（`OperationalLifecycleMixin`、`FoundationRuntimeMixin`、`MuseumSyncMixin`、`DDPHealthMixin`、`RoundSchedulerMixin`、`RealtimeDispatcherMixin`），搭配 `acgnbot/protocols.py` 的純靜態 `BotHost` 主機協定（僅供 `if TYPE_CHECKING:` 型別標註、零執行期 MRO 負擔）。`acgnbot/` 內所有子模組均禁止在執行期反向 `import bot`，需要存取執行期 `bot` 實例、設定或跨層視圖時，統一由 `bot.py` 啟動階段透過顯式 `install(...)` 注入，避免循環相依與 `python bot.py` 入口雙重載入，同時在 `bot.py` 保留完整符號 re-export 與 49 指令／7 右鍵薄 wrapper 以維持向後相容。

## 快速安裝與啟動

### 1. 環境需求

* Python 3.11 以上（CI 已驗證 Python 3.11、3.12、3.13）
* Linux 部署建議安裝中文字型 `sudo apt-get install -y fonts-noto-cjk`（或透過 `.env` 的 `CHART_FONT_PATH` 指定字型檔），以確保 `/chart` 等原生圖表正常顯示中文
* 一個已在 [Discord Developer Portal](https://discord.com/developers/applications) 建立的 Bot 並取得 Token

### 2. 安裝相依套件

```bash
git clone https://github.com/lamlam77777/acgn-stock-bot.git
cd acgn-stock-bot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. 設定環境變數

在專案根目錄建立 `.env` 檔案（完整範本見 `.env_example`）：

```env
# 必填：Discord Bot Token
DISCORD_BOT_TOKEN=你的_DISCORD_BOT_TOKEN

# 選填：SQLite 資料庫路徑（預設為 acgn_bot.db）
DB_PATH=acgn_bot.db

# 選填：歷史博物館本地壓縮快取目錄（預設為 DB_PATH 同目錄下的 museum_cache/，支援啟動後背景自動低速預熱與查詢時漸進儲存）
# MUSEUM_CACHE_DIR=museum_cache
# MUSEUM_PREFETCH_ENABLED=true
# MUSEUM_PREFETCH_DELAY_SEC=2.0

# 選填：系統監控通知頻道 ID（建議直接使用 /status 面板一鍵開關，涵蓋斷線／重啟／限流／換季清理／博物館更新）
SYSTEM_NOTIFY_CHANNEL_ID=

# 選填：額外指定的 Bot 擁有者 Discord User ID（多位可用逗號分隔；留空會自動讀取 Discord App 擁有者）
BOT_OWNER_ID=

# 選填：背景排程週期預設值（透過 /set_intervals 調整後會以資料庫設定為主）
SCHEDULE_CHECK_SECONDS=30
CATALOG_REFRESH_MINUTES=15
RANK_SYNC_HOURS=6
VIP_WATCH_MINUTES=15
DDP_DISCONNECT_GRACE_SEC=30

# 選填：新創創立最低投資人數門檻（預設為 5）
FOUNDATION_NEED_USERS=5

# 選填：原生圖表自訂 CJK 字型檔路徑（Linux 建議安裝 fonts-noto-cjk）
# CHART_FONT_PATH=

# 選填：SQLite 線上熱備份、啟動自動還原與 GCS 異地備份設定
# DB_BACKUP_DIR=db_backups
DB_BACKUP_RETENTION_DAYS=7
DB_BACKUP_INTERVAL_HOURS=24
DB_AUTO_RESTORE_ON_STARTUP=true
# 正式環境建議設為 true；主資料庫遺失或為空檔且無可用備份時中止啟動，避免靜默建立空庫
# DB_REQUIRE_EXISTING_ON_STARTUP=true
# GCS_BACKUP_BUCKET=gs://你的-bucket-名稱
# 選填：是否自動清理 GCS 過期備份（預設 true；設為 false 可停用遠端清理並交由 Bucket 生命週期規則管理）
# GCS_BACKUP_PRUNE_ENABLED=true

# 選填：每位使用者各類訂閱跨頻道上限（預設 30，設為 0 表示不限制，Bot 擁有者自動豁免）
USER_SUB_QUOTA_PER_TYPE=30

# 選填：AI 博物館說書人（支援通用 OpenAI 相容端點或 Gemini API；留空則自動隱藏 AI 講評按鈕）
# 預設僅限 Bot 擁有者使用（AI_STORY_OWNER_ONLY=true）；BOT_OWNER_ID 與 Discord App Owner／Team 管理員採合併授權（Team 名單受 TTL 刷新與逾時 fail-closed 保護）
# AI_PROVIDER=openai
# AI_API_BASE_URL=https://api.openai.com/v1
# AI_API_KEY=
# AI_MODEL=gpt-4o-mini
# GEMINI_API_KEY=
# GEMINI_MODEL=gemini-3.5-flash-lite
# 選填：Gemini 思考等級（依模型支援：gemini-3.8-flash 支援 LOW/MEDIUM/HIGH，建議設 LOW；不相容值會自動略過；註：Gemini 3+/4 依官方建議維持預設或忽略取樣參數，本 Bot 會自動省略 temperature）
# GEMINI_THINKING_LEVEL=
# 選填：AI 說書人最大輸出 Token 上限（0=自動依有效思考等級含模型預設思考：留空且無思考／預設 MINIMAL 512、明確設 MINIMAL 或 LOW/MEDIUM 1024、HIGH/XHIGH 2048；可設 256~8192）
# AI_STORY_MAX_OUTPUT_TOKENS=0
# AI_STORY_OWNER_ONLY=true
# AI_STORY_USER_COOLDOWN_SEC=30
# AI_STORY_GLOBAL_RPM=8
# AI_STORY_DAILY_LIMIT=200
# AI_STORY_TIMEOUT_SEC=20
# AI_STORY_CACHE_TTL_SEC=3600
# AI_STORY_MAX_CONCURRENT=2
```

### 4. 啟動 Bot

```bash
python bot.py
```

### 5. 語法檢查與單元測試

```bash
python -W error::SyntaxWarning -m compileall -q bot.py ddp_client.py storage.py acgnbot tests
python -W error::ResourceWarning -W error::SyntaxWarning -m unittest discover -s tests -v
```

> 單元測試同時支援完整相依環境與零依賴離線 stub 環境（不需安裝第三方套件即可執行核心與 AST 護欄驗證）。

若需對正式服 `acgn-stock.com` 與歷史博物館驗證 DDP RPC（公司清單、`queryStocksPrice`、`queryStocksCandlestick`）、季報排行榜與博物館資料回傳契約，除每週自動排程的 `.github/workflows/live-api-contract.yml`（亦可於 GitHub Actions 手動觸發）外，也可於本機手動啟用 opt-in 整合測試（日常 CI 預設略過）：

```powershell
# Windows PowerShell（選填 LIVE_ACGN_COMPANY_ID 指定公司 _id、LIVE_ACGN_REQUEST_DELAY 調整查詢間隔秒數）
$env:RUN_LIVE_ACGN_API="1"; .\venv\Scripts\python.exe -m unittest tests/test_live_ddp_rpc.py -v; Remove-Item Env:RUN_LIVE_ACGN_API
```

```bash
# Linux / macOS
RUN_LIVE_ACGN_API=1 python3 -m unittest tests/test_live_ddp_rpc.py -v
```

## 維護方向與開發里程碑

### 後續維護方向

- [ ] **Gemini 3.1 Flash-Lite 退役清理（2027-05-07 前）**：`acgnbot/ai_storyteller.py` 目前仍保留 `gemini-3.1-flash-lite` 支援與思考等級對照；Google 官方預定最早關閉日期為 2027-05-07（建議替代模型為 `gemini-3.5-flash-lite`），屆時應移入退役自動遷移表或移除舊設定。
- [ ] **Gemini `HIGH`／`XHIGH` 思考模式輸出 Token 預算實測**：Gemini 官方 `max_output_tokens` 包含思考 Token 與最終輸出（目前 `HIGH`／`XHIGH` 自動預設 `2048`）；若未來於正式環境改用 `HIGH`／`XHIGH`（例如 Gemini 4 或 `gemini-helium`），需以實際 API 觀察截斷率並視情況調整 `AI_STORY_MAX_OUTPUT_TOKENS` 或預設上限。
- [ ] **GitHub Branch Protection 審查治理檢視**：`protect-main` 規則集目前已啟用 CI、CodeQL 與審查要求，但仍保留單一管理員 `always bypass` 權限；若未來轉為多人協作或需強制落實雙人審查，應重新檢視並收斂繞過權限。

### 已完成里程碑：架構模組化（Phase 6A–11）

為降低 `bot.py` 單檔維護成本並確保重構過程零行為回歸，本專案採「**每期獨立 PR、先鎖定契約再逐期搬移**」的漸進式拆分流程，已全數完成並合併至 `main`：

- **強制工程契約**：維持 `bot.py -> acgnbot/ -> ddp_client.py / storage.py` 單向依賴（執行期零反向 `import bot`）、`acgnbot/protocols.py` 僅供 `TYPE_CHECKING` 使用且不進入執行期 MRO、固定 `ACGNStockBot.__mro__[1] is discord.Client`、全繼承鏈無意外遮蔽；`bot.py` 保留 49 個 Slash commands 與 7 個 Context menus 的 AST 可見薄 wrapper（完整保留 decorator、參數簽名、checks、autocomplete 與 `__globals__`）以及 `StatusRefreshView`、`cmd_status`、`cmd_set_intervals`、`_global_view_interaction_check`、`on_app_command_error`；所有背景 Loop 統一經事件迴圈唯一入口 `apply_loop_intervals(cfg)` 套用週期後啟動（`ddp_sync_watchdog_loop` 固定 30 秒），Mixin 不定義 `__init__` 也不獨立啟動 Loop；由 `tests/test_modularization_contracts.py` 持續守護。
- [x] **Phase 6A（基線與契約鎖定）**：升級 `ci.yml`／`deploy.yml` 將 `ResourceWarning` 與 `SyntaxWarning` 視為錯誤並覆蓋全專案 `compileall`、新增 `acgnbot/protocols.py`（`BotHost`）、於 `bot.py` 建立純事件迴圈 `apply_loop_intervals(cfg)`，並新增 `tests/test_modularization_contracts.py`。
- [x] **Phase 6B（`acgnbot/operational_lifecycle.py`）**：抽出 `OperationalLifecycleMixin`（27 個方法：系統通知／重啟／啟動檢查與 SQLite 熱備份／GCS／`daily_db_backup_loop` 配對）。
- [x] **Phase 7（`acgnbot/admin_commands.py`）**：抽出 6 個管理指令實作（`/db_optimize`、`/db_backup`、`/blacklist`、`/force_bind`、`/force_unbind`、`/sync_rank_users`）、2 個右鍵選單（黑名單管理、強制解綁）、3 個 View／Modal 及 3 個 Helper。
- [x] **Phase 8（`acgnbot/foundation_runtime.py`）**：抽出 `FoundationRuntimeMixin`（31 個方法，動態注入 `_resolve_foundation_user_names`）。
- [x] **Phase 9（`acgnbot/museum_sync.py`、`acgnbot/museum_commands.py`）**：抽出 `MuseumSyncMixin`（17 個方法）與 6 個歷史博物館指令實作（`/museum_*`；`/season_report` 已於 Phase 11 歸位至 `user_commands.py`）。
- [x] **Phase 10（`acgnbot/ddp_health.py`、`acgnbot/round_scheduler.py`）**：抽出 `DDPHealthMixin`（13 個方法，含 `ddp_sync_watchdog_loop` 與 `before_ddp_sync_watchdog` 配對）與 `RoundSchedulerMixin`（5 個方法）。
- [x] **Phase 11（`acgnbot/realtime_dispatcher.py`、`acgnbot/user_commands.py`）**：抽出 `RealtimeDispatcherMixin`（33 個方法，含 `scheduled_push_loop` 與 `vip_watch_loop` 配對）與 35 個使用者指令（含 `/season_report`）、5 個右鍵選單及指定 Helper／View。

### 已完成里程碑：運維與穩定性

- [x] **離群／刪頻道／404 殭屍訂閱自動清理**：監聽 `on_guild_remove`、`on_guild_channel_delete`、`on_thread_delete` 及明確 `404 Unknown Channel`（與暫時性 `403` 權限不足區分），自動清除失效訂閱並卸載閒置 DDP watcher。
- [x] **SQLite 線上熱備份與意外自動還原**：
  - [x] 每日排程以 `sqlite3.Connection.backup()` 分批熱備份至暫存檔，通過 `PRAGMA integrity_check` 後壓縮為 `.db.gz` 並附 `.sha256` 原子落盤，保留 7 天輪替與換季前快照，並提供 Owner 專用 `/db_backup` 指令。
  - [x] 支援同步至 GCP Cloud Storage（`us-west1` 單一區域 Standard 免費層，透過 VM Service Account 驗證）。
  - [x] 啟動階段（`_init_db()` 前）僅於明確損毀（`PRAGMA quick_check` 失敗、`malformed` 或空檔且已有備份）時自動隔離壞檔連同 `-wal`/`-shm`，由新到舊驗證備份還原並於上線後通知 Owner。
  - [x] 新增手動還原 GitHub Action（`.github/workflows/db-restore.yml`，`workflow_dispatch` 限 `main`、共用部署鎖、`list_only`／本機／GCS 還原、`RESTORE` 二次確認、`bot_health.json` 驗收與失敗自動回滾）。
- [x] **異常備份保護鎖與 GCS 待補傳佇列**：偵測到關鍵資料表筆數驟降或歸零時自動持久化鎖定本機與遠端過期備份清理，搭配換季基準快照與 GCS 上傳失敗自動補傳佇列。
- [x] **SIGTERM 優雅關機與精準重啟來源辨識**：以共用單一關機清理任務（含 `asyncio.shield` 防外部取消與例外隔離）處理 `SIGTERM`／`close()`，於 Linux 區分 `systemd` 服務重啟、整機重開機與安全更新並發送關閉前通知。

### 已完成里程碑：功能與使用體驗

- [x] **跨頻道「我的全部訂閱」總覽與清理**：於 `/subscriptions` 提供本頻道／跨頻道（僅自己可見）切換，讓使用者可跨伺服器與私訊一次檢視並退訂。
- [x] **單一使用者訂閱上限保護**：為各類訂閱設定可調整的每人筆數上限（Bot Owner 豁免），防止公開伺服器濫用拖慢資源。
- [x] **互動式 `/help` 分類導覽**：以僅自己可見的下拉分類選單整理所有斜線指令與右鍵選單用法。
- [x] **右鍵選單擴充**：
  - [x] 使用者右鍵：`查詢 ACGN 玩家檔案`（已綁定成員快速檢視 `/player` 面板）、`管理此成員本頻道訂閱`。
  - [x] 訊息右鍵：`查看此訊息股價圖表`、`快速訂閱此訊息標的`（或於 `解析 ACGN 連結` 面板延伸快捷按鈕）。
- [x] **股權集中度圖表納入「掛賣中」股數**：於股權集中度甜甜圈圖查詢市場未成交賣單（`orders` 中 `orderType == "賣出"` 之 `amount - done` 合計），將「掛賣中」獨立切為一個區塊，與實際「其他股東」持股區分（買單鎖定現金、不計入股權分母）。
- [x] **歷史博物館歷屆編年史、生涯戰績牆與傳奇盲盒**：新增 `/museum_history`（角色跨賽季股價／市值雙面板走勢圖與里程碑）、`/museum_career`（玩家跨賽季財富／排名走勢、董監履歷與常駐愛股）與 `/museum_gacha`（全角色池／歷屆三強傳奇盲盒抽卡）。
- [x] **AI 博物館說書人（支援通用 OpenAI 相容端點／Gemini API）**：支援自訂 HTTPS 公開端點（`AI_PROVIDER=openai`、`AI_API_BASE_URL`、`AI_API_KEY`、`AI_MODEL`，含 URL 與 DNS 層 SSRF 驗證）及向下相容 `GEMINI_API_KEY`（支援選填 `GEMINI_THINKING_LEVEL` 控制思考延遲），搭配 LRU+TTL 快取、Single-Flight 合併、並發 Semaphore、SQLite 持久化限流與 429/5xx 退避保護，預設 `AI_STORY_OWNER_ONLY=true` 並整合至 `/museum_history`、`/museum_career` 與 `/museum_gacha` 提供「🎙️ AI 說書人講評」按鈕（含 Discord 思考中狀態提示）。

## 相關開源專案

本機器人的資料查詢、即時串流協議與歷史排名資料參考並介接自以下開源社群專案：

* [ACGN-stock/acgn-stock](https://github.com/ACGN-stock/acgn-stock) — ACGN 股票交易市場主程式（Meteor DDP 介面、營利分配與 VIP 加權規則來源）

* [erase2004/acgn-stock-museum](https://github.com/erase2004/acgn-stock-museum) — ACGN 股票歷史博物館（歷史排行資料來源）

## 相關文件

* [服務條款（Terms of Service）](https://lamlam77777.github.io/acgn-stock-bot/terms)

* [隱私權政策（Privacy Policy）](https://lamlam77777.github.io/acgn-stock-bot/privacy)

## 免責聲明

本專案為第三方社群開發工具，與 ACGN 股票交易市場官方及 Discord 官方無關。所有股價、分紅與排行資訊皆來自公開遊戲資料，僅供娛樂參考。
