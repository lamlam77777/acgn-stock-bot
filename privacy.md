# ACGN Stock Discord Bot 隱私權政策（Privacy Policy）

**最後更新日期**：2026-12-23

本隱私權政策說明 **ACGN Stock Discord Bot**（以下簡稱「本機器人」）在您使用本服務時，如何蒐集、使用、儲存與刪除相關資料。使用本機器人即表示您同意本政策所述之資料處理方式。

## 1. 我們蒐集與儲存的資料

本機器人僅儲存提供指令功能與通知推播所必需的最小化資料於本機 SQLite 資料庫中，**不會**蒐集或持久化儲存您的真實姓名、電子郵件、密碼、付款資訊、私訊或頻道聊天內容。

> **即時處理但不儲存的訊息內容**：當您主動傳送私訊給本機器人、在頻道中 `@提及` 本機器人，或對特定訊息使用右鍵選單「解析 ACGN 連結」、「查看此訊息股價圖表」、「快速訂閱此訊息標的」時，本機器人僅會在記憶體中即時擷取其中的 ACGN 公開網址以回覆對應卡片或圖表，處理完成後即釋放，**不會**寫入 SQLite 資料庫或任何磁碟紀錄。

| 資料類別 | 實際儲存欄位 | 用途說明 | 保存期限與清除方式 |
| :--- | :--- | :--- | :--- |
| Discord 帳號綁定 | Discord User ID、ACGN 遊戲帳號 ID 與名稱、選填之自訂公開顯示名稱（`/set_display_name`）、更新時間 | 執行 `/me`、`/dividends`、`/vip_plan`、`/player`（留空）、`/museum_career`（留空）、使用者右鍵「查詢 ACGN 玩家檔案」及點擊 `/stock` 卡片「🔒 我的持股」私密按鈕時帶入您的遊戲持股、歷史戰績與分紅試算 | 跨賽季保留；您可隨時執行 `/unbind` 立即自線上資料庫刪除（或透過 `/set_display_name` 清除自訂顯示名稱；歷史備份副本依第 3 節輪替期限自然淘汰） |
| 訂閱與推播設定 | Discord Channel ID、Discord User ID、訂閱之公司 ID／名稱、價位條件、週期設定、新創投資追蹤與上市自動轉追蹤偏好（`foundation_invest_alerts`）、VIP 監察範圍（`vip_alerts`）、已通知紀錄 | 執行定時推播、股價變動、目標價、掛單、即時成交、系統市場事件（股價更新／高價釋股／低量釋股）、新創計畫／新創投資即時追蹤（含上市自動轉追蹤）與 VIP 升級／Lv.5 監察的 `@通知` | 除系統市場事件、全站新創計畫通知與全帳號型 VIP 監察（`vip_alerts` 之 `all_vip`／`all_holdings`）外，每賽季（Round）結束自動清空（單一公司 VIP 監察隨換季清除；單一新創投資追蹤另於該新創結算完成時自動清除）；您可隨時執行 `/unsubscribe`、`/subscriptions` 跨頻道退訂或個別取消指令立即刪除 |
| VIP 監察比對快照 | 已訂閱監察對象之 ACGN 公開玩家 ID、各公司 VIP 等級／分數基線與持股公司清單（`vip_user_monitors`、`vip_user_snapshots`）、受監察公司之公開 Lv.5 名單與第 7 名專屬全數 Lv.4 分數快照（`vip_company_snapshots`） | 供背景輪詢（預設 15 分鐘，可於 `/set_intervals` 調整為 3～180 分鐘）比對個人實際升級、Lv.5 降級、Lv.5 名單進出及第 7 名專屬 Lv.4 逼近威脅，避免冷啟動或網路異常時誤報 | 隨輪詢自動覆寫更新（離開第 7 名或停監／解綁時自動清空對應快照），並於每賽季（Round）結束時全部清空 |
| 玩家選單名冊 | ACGN 公開玩家 ID、顯示名稱、公開大富翁排名與資產、公開身分標籤（如金管會），以及每位 Discord 使用者獨立的個人釘選與自訂別稱（依 Discord User ID 保存） | 提供每位使用者獨立的指令下拉選單（Autocomplete）快速選擇玩家與顯示身分徽章 | 公開名冊未釘選／未綁定資料於新賽季自動清除；個人釘選與別稱可透過 `/user_remove` 隨時移除 |
| 系統運作狀態與公開快取 | 當前賽季 ID 與起訖時間、待結算新創排程、背景排程週期設定、公司選單、本機每日股價 OHLC 歷史快照（`company_daily_prices`）與歷史博物館本地壓縮快取、斷線／重啟通知補回水位與服務心跳（事件時間戳、近期已通知事件 ID、最後存活時間） | 維持排程運作、補齊 `/chart` 歷史股價走勢與 K 線、加速歷史博物館查詢、賽季切換偵測與斷線重連通知補回（不含個人資料） | 隨系統運作自動覆寫更新；本機每日股價快照於新賽季（Round）結束自動清空，博物館快取可由擁有者於 `/status` 清除 |
| 通知送達與跨來源掛單去重紀錄 | 事件 ID、目標 Discord Channel ID、送達狀態與失敗補發內容（`notification_deliveries`）、換季訂閱解除通知待發佇列（`pending_new_round_unsub_notice`，僅暫存受影響頻道、非黑名單 Discord User ID 與各類清除筆數），以及公開掛單之跨來源配對欄位（ACGN 公開 User ID、公司 ID、買賣方向、單價、股數與時間戳，`order_source_links`） | 確保斷線重連、換季清理或短暫發送失敗時可補發通知並防止重複推播，以及避免 `companyOrders` 與 `companyLog` 重複推播同一筆掛單 | 換季待發佇列於各頻道送達完畢後自動移除；`notification_deliveries` 與 `order_source_links` 由背景排程每 6 小時自動清理超過 **7 天** 之紀錄，並於新賽季（Round）結束時清空（僅保留換季通知去重紀錄 `new_round_unsub:*` 至 7 天期滿自動清除） |
| 系統監控通知設定（僅限 Bot 擁有者） | Bot 擁有者透過 `/status` 指定的 Discord Channel ID、擁有者 User ID 與開關狀態 | 發送斷線／重啟、DDP 限流、換賽季清理與歷史博物館自動更新等維運通知 | 僅限擁有者管理；可隨時於 `/status` 一鍵關閉 |
| 黑名單防濫用紀錄（僅限 Bot 擁有者／管理員） | 被封鎖之 Discord User ID、封鎖原因備註、操作者 User ID 與建立時間 | 跨伺服器防止濫用與限制違規帳號使用本機器人功能 | 永久保留至 Bot 擁有者／管理員透過 `/blacklist` 移出為止 |

## 2. 資料來源與第三方服務

1. 本機器人透過 Discord API 接收您主動觸發的斜線指令（Slash Commands）、右鍵選單與按鈕互動，並發送回覆訊息。
2. 本機器人向 [acgn-stock.com](https://acgn-stock.com/) 與 [museum.acgn-stock.com](https://museum.acgn-stock.com/) 讀取公開的遊戲市場與玩家統計資料。
3. **可選 AI 博物館說書人（支援 OpenAI 相容端點／Google Gemini API）**：預設為關閉，且即使設定 `AI_API_KEY` 或 `GEMINI_API_KEY` 亦預設僅限 Bot 擁有者使用（`AI_STORY_OWNER_ONLY=1`，回覆一律以私密 ephemeral 訊息僅顯示給擁有者本人，不對公開使用者開放亦不公開張貼至頻道）。觸發「🎙️ AI 說書人講評」按鈕時，本機器人僅會將**公開角色歷史統計**或**粗略分級之去識別化玩家類型摘要**（僅含參賽活躍層級、身價量級、名次層級與投資風格類型，**不傳送**玩家名稱、精確財富數字、特定賽季時間線、公司名稱／持股明細、Discord User ID、ACGN User ID 或私訊內容）傳送至管理員設定之 AI 服務端點（通用 OpenAI 相容端點 `AI_API_BASE_URL`，如 OpenAI／Groq／Cloudflare Workers AI，或 Google Gemini Developer API `generativelanguage.googleapis.com`）。為防止重啟繞過限流，本機 SQLite（`bot_meta`）會短期保存滾動 24 小時全域呼叫時間戳與仍在冷卻期內之 **Discord User ID 與冷卻時間戳**（純供本機防濫用冷卻使用，絕不傳送至 Gemini，並於 Bot 啟動時及每 6 小時背景維護排程中主動清除過期紀錄）。依 [Google Gemini API Additional Terms](https://ai.google.dev/gemini-api/terms)：
   - 若管理員使用**免費方案（Unpaid Services，未啟用 Cloud Billing 之 Google AI Studio 金鑰）**，Google 可能使用所傳送之提示內容與生成輸出以改善其產品與機器學習技術，並可能由人工審閱者檢視（請勿傳送任何個人或敏感資料）。
   - 若管理員改用已啟用帳單之**付費方案（Paid Services）**，則適用付費服務之資料處理條款。
   - 依 Google Gemini API 條款，若管理員選用 Gemini API，該功能僅供 **年滿 18 歲** 之合規使用者使用；在未確認符合 Google 年齡、地區（含 EEA／英國／瑞士 Paid Services 規定）及用途條款前，不應對公開伺服器啟用 Gemini。
   - 若管理員改用**通用 OpenAI 相容端點**（`AI_PROVIDER=openai` 與 `AI_API_BASE_URL`，例如 OpenAI、Groq、Cloudflare Workers AI、DeepSeek、Mistral 等），所傳送之去識別化提示內容與生成輸出的保存期限、是否用於模型訓練或人工審閱，以及適用地區限制，均依管理員所指定之第三方 AI 供應商服務條款與隱私權政策為準；管理員啟用前應自行確認目標供應商條款與資料處理規範。
4. 本機器人**不會**將您儲存於資料庫的資料出售、出租或提供給任何第三方廣告商或資料仲介。

## 3. 資料安全

本機器人部署於受存取控制的雲端伺服器（Google Cloud Platform），資料庫與快取檔案僅限伺服器本機讀取，不會上傳至公開程式碼儲存庫。

**資料庫備份副本、保存期限與刪除例外**：為防範磁碟異常或資料損毀，系統會建立 SQLite 線上熱備份（`.db.gz` 與 `.sha256`，包含當下之帳號綁定、顯示名稱、訂閱與系統紀錄），並依下列規則輪替與同步：
- **每日自動備份（`daily_`）**：預設保留 **7 天**（至少保留最新 1 份）。
- **手動備份（`manual_`）與換季前快照（`pre_round_`）**：各保留最新 **10 份**且最長保存 **30 天**（不受較長的每日備份天數設定放寬），每次備份或每日排程均會跨前綴自動清理到期檔案。
- **還原與異常隔離快照（`pre_restore_*` 與 `corrupted/*`）**：執行手動還原工作流程（`db-restore.yml`）或啟動自動還原時，為保留短期回滾與除錯能力而隔離之舊庫目錄，各最多保留最新 **5 份**且最長保存 **7 天**，由每日備份清理排程自動移除。
- **異地備份（GCS）**：若設定 `GCS_BACKUP_BUCKET`，系統會透過 `gcloud storage cp` 同步至受權限控管之私有 Google Cloud Storage 儲存貯體（僅限伺服器服務帳號與受授權之開發者存取），並依組態採取下列任一過期淘汰機制：預設由系統於每次備份與每日至少一次排程中透過 `gcloud storage ls --all-versions`／`gcloud storage rm --all-versions` 依上述相同期限自動刪除過期遠端副本（包含 Object Versioning 之非目前版本；若因權限或網路暫時失敗，將於後續排程重試），或於設定 `GCS_BACKUP_PRUNE_ENABLED=false`（搭配最小權限 Creator／Viewer 服務帳號）時交由 GCS 儲存貯體本身之生命週期刪除規則（Lifecycle Delete Rule，最長 30 天）自動淘汰（若儲存貯體另行啟用 GCS Soft Delete 保護期，實際不可還原清除時間將受該儲存貯體之 Soft Delete 政策約束）。
- **管理員手動下載附件**：Bot 擁有者執行 `/db_backup` 時預設**不**透過 Discord 傳送檔案（`attach_file=False`）；僅於擁有者明確指定 `attach_file=True` 且檔案不超過 8 MiB 時，該次備份壓縮檔才會經由 Discord CDN 以私密訊息（ephemeral）附件傳送供下載。
- **備份副本刪除說明**：當您執行 `/unbind`、`/unsubscribe`、`/user_remove` 或申請人工刪除時，系統會立即自**線上 SQLite 資料庫**移除該筆資料；但既有之歷史備份壓縮檔與 GCS 備份副本不會逐檔改寫，該資料將於上述備份輪替期滿（每日備份 7 天、手動／換季備份最長 30 天）後隨舊備份自動淘汰。

惟任何網路傳輸或電子儲存方式皆無法保證百分之百安全，請勿透過本機器人指令輸入任何真實個人敏感資訊或密碼。

**系統日誌與保存說明**：本機器人僅於記憶體中保留最近 500 筆執行日誌供擁有者於 `/status` 除錯，應用程式本身不另寫入磁碟日誌檔；標準錯誤輸出（stderr）會由 GCP 主機之 `systemd`／`journald` 收集，內容僅包含連線狀態、錯誤診斷與必要的事件／頻道／操作識別碼（**不記錄**私訊或頻道聊天本文），僅限受授權之伺服器管理員讀取，並由主機 `journald` 輪替政策限制上限為 **200 MB**、最長保留 **14 天** 後自動清理。

## 4. 您的資料權利與刪除方式

您可隨時自行管理並刪除與您相關的資料：

- **解除帳號綁定並刪除綁定紀錄**：在 Discord 中執行 `/unbind`（若僅需移除公開顯示名稱，可執行 `/set_display_name` 清除）。
- **取消並刪除所有通知訂閱**：在 Discord 中執行 `/unsubscribe`、透過 `/subscriptions` 跨頻道退訂，或使用 `/unsub_vip` 等個別取消指令。
- **移除個人玩家名冊釘選與自訂別稱**：在 Discord 中執行 `/user_remove`。
- **請求人工刪除全部資料**：若您已離開原伺服器或無法自行執行上述指令，請僅透過私下管道（Discord 私訊聯繫開發者）提供您的 Discord User ID；請勿在公開 GitHub Issues 留下您的 Discord User ID。開發者於核對身分後，將從本機 SQLite 資料庫中刪除您的帳號綁定、跨伺服器通知訂閱、個人名冊釘選／別稱，以及尚未發送之待重試通知中的 @提及 紀錄，並於完成後以 Discord 私訊回覆確認。保留例外與覆核機制：為防止規避封鎖與持續濫用，若您的帳號存在「黑名單防濫用紀錄」，該紀錄不納入一般人工刪除範圍，將保留至 Bot 擁有者／管理員評估移出為止；若認為遭誤封或欲申請解除封鎖，可隨時透過上述 Discord 私訊向開發者提出覆核申訴，開發者亦會不定期檢視長期無活動或已無保留必要之紀錄。

## 5. 政策更新

若本機器人新增功能而影響資料蒐集或使用方式，我們將同步更新本隱私權政策並調整頂部之「最後更新日期」。

## 6. 聯絡方式

如對本隱私權政策或資料刪除有任何疑問，請透過以下管道聯繫開發者：

- **一般程式錯誤或功能建議（公開管道，切勿附帶個人識別資料）**：[GitHub Issues](https://github.com/lamlam77777/acgn-stock-bot/issues)
- **隱私查詢與人工資料刪除（私下聯絡，請勿公開提交 User ID）**：[Discord 個人檔案（私訊開發者）](https://discord.com/users/213693948709830666)
