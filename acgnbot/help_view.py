"""
互動式 `/help` 指令分類導覽面板（完全獨立於 bot.py，零反向匯入）。
"""

from __future__ import annotations

import discord

from acgnbot.formatting import _set_timed_footer

HELP_CATEGORY_ORDER: tuple[str, ...] = (
    "overview",
    "market",
    "account",
    "alerts",
    "museum",
    "menus",
)

HELP_CATEGORY_META: dict[str, dict[str, str]] = {
    "overview": {
        "emoji": "🧭",
        "label": "總覽與快速上手",
        "desc": "核心功能導覽、快速上手三步驟與安裝模式說明",
    },
    "market": {
        "emoji": "📈",
        "label": "行情查詢與圖表",
        "desc": "公司股價、K 線圖、盤口掛單、成交紀錄與新創計畫",
    },
    "account": {
        "emoji": "👤",
        "label": "帳號綁定、持股與 VIP",
        "desc": "綁定 ACGN 帳號、玩家檔案、持股總覽與 VIP 監察",
    },
    "alerts": {
        "emoji": "🔔",
        "label": "即時警報與訂閱管理",
        "desc": "9 大即時／定時推播、跨頻道退訂與換季保留規則",
    },
    "museum": {
        "emoji": "🏛️",
        "label": "賽季報表與歷史博物館",
        "desc": "當季結算報表、歷屆商業賽季博物館與系統狀態",
    },
    "menus": {
        "emoji": "🖱️",
        "label": "右鍵選單與進階技巧",
        "desc": "訊息／成員右鍵快捷功能、連結預覽與配額說明",
    },
}


def build_help_embed(category: str = "overview") -> discord.Embed:
    """依分類建立互動式 /help 導覽 Embed。"""
    cat = category if category in HELP_CATEGORY_META else "overview"

    if cat == "overview":
        embed = discord.Embed(
            title="🧭 ACGN Stock Bot 使用指南 — 總覽與快速上手",
            color=discord.Color.blurple(),
            description=(
                "本 Bot 提供 **ACGN 股票系統**即時行情、K 線圖表、個人持股／VIP 監察、即時 DDP 推播與歷史博物館查詢。\n"
                "請使用下方下拉選單切換各功能分類！"
            ),
        )
        embed.add_field(
            name="🚀 新手快速上手三步驟",
            value=(
                "1. **`/bind`** — 綁定您的 ACGN 帳號（解鎖個人持股、VIP 監察與快速預填）。\n"
                "2. **`/stock` / `/chart`** — 查詢即時股價、分時／K 線圖與盤口深度。\n"
                "3. **`/sub_price` / `/sub_target` / `/sub_vip`** — 開啟即時推播，並用 **`/subscriptions`** 隨時跨頻道管理。"
            ),
            inline=False,
        )
        embed.add_field(
            name="📱 支援模式",
            value=(
                "• **伺服器頻道**：完整支援所有查詢指令、即時頻道推播與管理員退訂工具。\n"
                "• **私訊／User Install**：支援行情查詢、圖表、持股、VIP、博物館與 **`/subscriptions`（我的跨頻道訂閱）**。"
            ),
            inline=False,
        )
    elif cat == "market":
        embed = discord.Embed(
            title="📈 行情查詢與圖表指令",
            color=discord.Color.green(),
            description="即時向 ACGN 股票伺服器取得盤面資訊與高解析度原生圖表。",
        )
        embed.add_field(
            name="個股與盤面",
            value=(
                "• `/stock <公司>` — 查詢即時股價、參考價、總釋股、市值、董事會與買賣五檔。\n"
                "• `/chart <公司>` — 繪製即時分時／日線 K 線走勢圖（支援 1 日／7 日／30 日／全賽季切換）。\n"
                "• `/orders <公司>` — 查看公司即時買單／賣單掛單明細。\n"
                "• `/trades <公司>` — 查看公司最新實際成交紀錄。\n"
                "• `/market` — 查看全市場熱門公司、漲跌幅與交易概況。"
            ),
            inline=False,
        )
        embed.add_field(
            name="新創、金管會與連結解析",
            value=(
                "• `/foundation` — 瀏覽進行中的新創計畫、募資進度、剩餘時間與一鍵投資追蹤。\n"
                "• `/fsc` — 查詢本屆金管會成員名單。\n"
                "• `/link <網址>` — 手動解析 ACGN 股票網公司／新創／玩家連結並輸出資訊卡片。"
            ),
            inline=False,
        )
    elif cat == "account":
        embed = discord.Embed(
            title="👤 帳號綁定、持股與 VIP 指令",
            color=discord.Color.gold(),
            description="綁定帳號後，所有個人查詢指令皆可省略參數直接查詢自己。",
        )
        embed.add_field(
            name="帳號與個人名冊",
            value=(
                "• `/bind` — 透過驗證碼綁定您的 ACGN 帳號（跨賽季保留）。\n"
                "• `/unbind` — 解除目前的 ACGN 帳號綁定。\n"
                "• `/set_display_name` — 已綁定玩家自訂公開顯示名稱（可一鍵套用 Discord 暱稱，取代雜湊信箱）。\n"
                "• `/user_add` / `/user_remove` — 管理個人名冊釘選與自訂別稱（同步顯示於個人查詢與單人訂閱通知，跨賽季保留）。"
            ),
            inline=False,
        )
        embed.add_field(
            name="玩家、持股與 VIP 查詢",
            value=(
                "• `/player [玩家]` — 查詢玩家基本資料、現金、總資產、聖晶石與身分徽章。\n"
                "• `/holdings [玩家]` — 查詢玩家完整持股清單、估算市值與分頁排序。\n"
                "• `/vip [玩家/公司]` — 查詢玩家各公司 VIP 等級、分數門檻與公司 Lv.5 名單。"
            ),
            inline=False,
        )
    elif cat == "alerts":
        embed = discord.Embed(
            title="🔔 即時警報與訂閱管理",
            color=discord.Color.orange(),
            description="透過 Meteor DDP 常駐長連線實現毫秒級即時推播，並支援跨頻道私密總覽與批次退訂。",
        )
        embed.add_field(
            name="個股與新創推播（換賽季自動清除並通知）",
            value=(
                "• `/sub_price <公司>` — 股價變動即時通知。\n"
                "• `/sub_target <公司> <方向> <價位>` — 到價警報（支援單次或重複觸發）。\n"
                "• `/sub_orders <公司>` — 新掛單（買單／賣單）即時追蹤。\n"
                "• `/sub_trades <公司> [最低金額]` — 實際成交即時追蹤。\n"
                "• `/sub_schedule <公司> [間隔分鐘]` — 週期性定時推播。\n"
                "• `/sub_foundation_invest <新創>` — 新創投資異動與上市後自動轉追蹤。"
            ),
            inline=False,
        )
        embed.add_field(
            name="全市場與跨賽季保留推播",
            value=(
                "• `/sub_foundation` — 新創計畫創立／結算通知（**跨賽季保留**）。\n"
                "• `/sub_market_events` — 股價更新／高價釋股／低量釋股系統區間通知（**跨賽季保留**）。\n"
                "• `/sub_vip` — VIP 升級、Lv.5 名單異動與第 7 名 Lv.4 威脅警報（單一公司隨換季清除；`全部 VIP／全部持股` **跨賽季保留**）。"
            ),
            inline=False,
        )
        embed.add_field(
            name="管理與退訂",
            value=(
                "• `/subscriptions [scope]` — 查看本頻道所有訂閱，或切換 **`我的全部跨頻道訂閱（私密）`** 一次檢視並跨伺服器退訂。\n"
                "• `/unsub_*` — 依分類取消指定訂閱；頻道管理員亦可協助清理非管理成員之訂閱。"
            ),
            inline=False,
        )
    elif cat == "museum":
        embed = discord.Embed(
            title="🏛️ 賽季報表與歷史博物館",
            color=discord.Color.teal(),
            description="查詢當前商業賽季結算資訊與歷屆官方博物館典藏紀錄。",
        )
        embed.add_field(
            name="報表與典藏指令",
            value=(
                "• `/season_report` — 查看當季商業賽季統計報表與排行。\n"
                "• `/museum` — 瀏覽歷屆歷史博物館賽季公司、玩家與結算紀錄（支援本地高速壓縮快取）。\n"
                "• `/status` — 查看 Bot 運行狀態、DDP 連線健康度與當季實時倒數（擁有者可控制系統監控與快取）。"
            ),
            inline=False,
        )
    else:  # menus
        embed = discord.Embed(
            title="🖱️ 右鍵選單與進階技巧",
            color=discord.Color.purple(),
            description="在 Discord 訊息或成員頭像上點擊右鍵 →「應用程式（Apps）」即可快速觸發快捷工具！",
        )
        embed.add_field(
            name="💬 訊息右鍵選單（Apps）",
            value=(
                "• **解析 ACGN 連結** — 自動擷取訊息內的 ACGN 股票網連結並展開詳細卡片。\n"
                "• **查看此訊息股價圖表** — 從訊息文字、連結或嵌入卡片偵測公司並直接私密開啟走勢圖。\n"
                "• **快速訂閱此訊息標的** — 偵測訊息中的公司或新創，直接跳出按鈕一鍵訂閱（股價／掛單／成交／新創投資）。"
            ),
            inline=False,
        )
        embed.add_field(
            name="👥 成員右鍵選單（Apps）",
            value=(
                "• **查詢 ACGN 玩家檔案** — 直接查詢已綁定成員的 ACGN 玩家檔案與資產摘要（私密顯示）。\n"
                "• **管理此成員本頻道訂閱** — 頻道管理員／Bot 擁有者可快速開啟該成員於本頻道的訂閱多選清理面板。"
            ),
            inline=False,
        )
        embed.add_field(
            name="💡 訂閱配額與自動清理",
            value=(
                "• 為維持所有使用者推播穩定，每位使用者各類訂閱設有跨頻道上限（預設每類 `30` 筆；更新既有訂閱不受影響）。\n"
                "• 若頻道或討論串被刪除、或 Bot 被移出伺服器，對應的失效訂閱將自動清理以節省資源。"
            ),
            inline=False,
        )

    _set_timed_footer(embed, "ACGN Stock Bot 互動指南")
    return embed


class HelpCategoryView(discord.ui.View):
    """互動式 /help 分類下拉選單視圖（僅呼叫者可切換）。"""

    def __init__(self, owner_id: int, current_category: str = "overview") -> None:
        super().__init__(timeout=180)
        self.owner_id = int(owner_id)
        self.current_category = (
            current_category if current_category in HELP_CATEGORY_META else "overview"
        )
        options = [
            discord.SelectOption(
                label=HELP_CATEGORY_META[key]["label"],
                value=key,
                description=HELP_CATEGORY_META[key]["desc"],
                emoji=HELP_CATEGORY_META[key]["emoji"],
                default=(key == self.current_category),
            )
            for key in HELP_CATEGORY_ORDER
        ]
        select = discord.ui.Select(
            placeholder="選擇要瀏覽的功能分類…",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )
        select.callback = self._on_select
        self.add_item(select)

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "⛔ 請自行輸入 `/help` 開啟專屬的互動導覽面板。",
                ephemeral=True,
            )
            return
        values = interaction.data.get("values", []) if isinstance(interaction.data, dict) else []
        chosen = str(values[0]) if values else "overview"
        new_embed = build_help_embed(chosen)
        new_view = HelpCategoryView(self.owner_id, current_category=chosen)
        await interaction.response.edit_message(embed=new_embed, view=new_view)
