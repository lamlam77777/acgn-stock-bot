from __future__ import annotations

import math
import secrets
import time
from typing import TYPE_CHECKING, cast

import discord

from acgnbot.formatting import _format_safe_error, _set_timed_footer
from acgnbot.logsetup import log
from ddp_client import BASE_URL

if TYPE_CHECKING:
    from bot import ACGNStockBot

bot: ACGNStockBot = cast("ACGNStockBot", None)


def install(*, bot: ACGNStockBot) -> None:
    globals().update(bot=bot)


BIND_VERIFY_TTL_SEC = 600.0
BIND_VERIFY_COOLDOWN_SEC = 10.0
_BIND_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _generate_bind_verify_code() -> str:
    """產生 6 碼高可讀性隨機驗證碼（排除 0/O/1/I）。"""
    token = "".join(secrets.choice(_BIND_CODE_ALPHABET) for _ in range(6))
    return f"ACGN-{token}"


def _get_bind_state_generation(target_bot: ACGNStockBot, discord_user_id: int) -> int:
    """讀取指定 Discord 使用者的綁定狀態代次（相容測試用輕量 mock）。"""
    uid = int(discord_user_id)
    try:
        return int(target_bot.get_bind_state_generation(uid))
    except AttributeError:
        pass
    try:
        gens = target_bot._bind_state_generations
    except AttributeError:
        return 0
    if isinstance(gens, dict):
        return int(gens.get(uid, 0))
    return 0


def _invalidate_pending_bind(target_bot: ACGNStockBot, discord_user_id: int) -> int:
    """清除待驗證綁定並推進綁定狀態代次（須於每使用者鎖內呼叫，相容測試用輕量 mock）。"""
    uid = int(discord_user_id)
    try:
        return int(target_bot.invalidate_pending_bind(uid))
    except AttributeError:
        pass
    try:
        pending = target_bot._pending_binds
    except AttributeError:
        pending = None
    if isinstance(pending, dict):
        pending.pop(uid, None)
    try:
        gens = target_bot._bind_state_generations
    except AttributeError:
        gens = None
    if not isinstance(gens, dict):
        gens = {}
        target_bot._bind_state_generations = gens
    new_gen = int(gens.get(uid, 0)) + 1
    gens[uid] = new_gen
    return new_gen


def _get_acgn_bind_state_generation(target_bot: ACGNStockBot, acgn_user_id: str) -> int:
    """讀取指定 ACGN 帳號的綁定狀態代次（相容測試用輕量 mock）。"""
    aid = (acgn_user_id or "").strip()
    if not aid:
        return 0
    try:
        return int(target_bot.get_acgn_bind_state_generation(aid))
    except AttributeError:
        pass
    try:
        gens = target_bot._acgn_bind_state_generations
    except AttributeError:
        return 0
    if isinstance(gens, dict):
        return int(gens.get(aid, 0))
    return 0


def _bump_acgn_bind_state_generation(target_bot: ACGNStockBot, acgn_user_id: str) -> int:
    """推進指定 ACGN 帳號的綁定狀態代次（相容測試用輕量 mock）。"""
    aid = (acgn_user_id or "").strip()
    if not aid:
        return 0
    try:
        return int(target_bot.bump_acgn_bind_state_generation(aid))
    except AttributeError:
        pass
    try:
        gens = target_bot._acgn_bind_state_generations
    except AttributeError:
        gens = None
    if not isinstance(gens, dict):
        gens = {}
        target_bot._acgn_bind_state_generations = gens
    new_gen = int(gens.get(aid, 0)) + 1
    gens[aid] = new_gen
    return new_gen


def _acquire_bind_inflight(
    target_bot: ACGNStockBot,
    *,
    discord_user_id: int | None = None,
    acgn_user_id: str | None = None,
) -> None:
    """登記進行中的綁定／驗證請求引用計數（相容測試用輕量 mock）。"""
    if not hasattr(target_bot, "acquire_bind_inflight_ref"):
        return
    target_bot.acquire_bind_inflight_ref(
        discord_user_id=discord_user_id,
        acgn_user_id=acgn_user_id,
    )


def _release_bind_inflight(
    target_bot: ACGNStockBot,
    *,
    discord_user_id: int | None = None,
    acgn_user_ids: tuple[str, ...] | list[str] = (),
) -> None:
    """釋放已結束的綁定／驗證請求引用計數（相容測試用輕量 mock）。"""
    if not hasattr(target_bot, "release_bind_inflight_ref"):
        return
    target_bot.release_bind_inflight_ref(
        discord_user_id=discord_user_id,
        acgn_user_ids=acgn_user_ids,
    )


async def _resolve_acgn_account_name(candidate_id: str) -> str | None:
    """透過 HTTP /userInfo 與 DDP accountInfo 雙軌驗證 ACGN User ID 並取得玩家名稱。"""
    try:
        http_info = await bot.api.get_user_info_http(candidate_id)
        if http_info and http_info.get("name"):
            return str(http_info["name"]).strip()
    except Exception as exc:
        log.debug("get_user_info_http(%s) 失敗，改以 DDP 補查: %s", candidate_id, exc)
    try:
        ddp_acct = await bot.api.get_account_info(candidate_id, use_cache=True)
        if ddp_acct:
            prof = ddp_acct.get("profile") or {}
            nm = str(prof.get("name") or ddp_acct.get("username") or "").strip()
            if nm:
                return nm
    except Exception as exc:
        log.debug("get_account_info(%s) 失敗: %s", candidate_id, exc)
    return None


class BindVerifyView(discord.ui.View):
    """個人簡介驗證碼（Bio Challenge-Response）互動按鈕：點擊後即時抓取 accountInfo 驗證並完成綁定。"""

    def __init__(
        self,
        *,
        discord_user_id: int,
        acgn_user_id: str,
        acgn_name: str,
        code: str,
        expires_at: float,
    ) -> None:
        super().__init__(timeout=BIND_VERIFY_TTL_SEC + 30.0)
        self.discord_user_id = int(discord_user_id)
        self.acgn_user_id = acgn_user_id
        self.acgn_name = acgn_name
        self.code = code
        self.expires_at = expires_at
        self._last_check_ts: float = 0.0

    def _disable_all(self) -> None:
        for child in self.children:
            if hasattr(child, "disabled"):
                child.disabled = True

    def _is_pending_valid(self, pending: dict[str, object] | None, now: float) -> bool:
        if not (
            isinstance(pending, dict)
            and pending.get("code") == self.code
            and str(pending.get("acgn_user_id") or "") == self.acgn_user_id
            and now <= float(pending.get("expires_at") or 0.0)
            and now <= self.expires_at
        ):
            return False
        recorded_acgn_gen = int(pending.get("acgn_generation", 0))
        current_acgn_gen = _get_acgn_bind_state_generation(bot, self.acgn_user_id)
        return recorded_acgn_gen == current_acgn_gen

    @discord.ui.button(label="📋 單獨顯示驗證碼", style=discord.ButtonStyle.primary, row=0)
    async def copy_code_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ 此按鈕僅限發起 `/bind` 的本人使用。",
                ephemeral=True,
            )
            return
        # 僅發送純文字驗證碼（無多餘字元與 Markdown），方便手機版長按直接「複製文字」
        await interaction.response.send_message(self.code, ephemeral=True)

    @discord.ui.button(label="✅ 我已貼上，立即驗證", style=discord.ButtonStyle.success, row=0)
    async def verify_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ 此驗證按鈕僅限發起 `/bind` 的本人使用。",
                ephemeral=True,
            )
            return

        now = time.time()
        pending = bot._pending_binds.get(self.discord_user_id)
        if not self._is_pending_valid(pending, now):
            if isinstance(pending, dict) and pending.get("code") == self.code:
                bot._pending_binds.pop(self.discord_user_id, None)
            self._disable_all()
            await interaction.response.edit_message(
                content="⌛ 此驗證碼已過期或已被新的 `/bind` 請求取代，請使用最新一次 `/bind` 取得的驗證碼。",
                embed=None,
                view=self,
            )
            return

        elapsed = now - self._last_check_ts
        if elapsed < BIND_VERIFY_COOLDOWN_SEC:
            remain = max(1, math.ceil(BIND_VERIFY_COOLDOWN_SEC - elapsed))
            await interaction.response.send_message(
                f"⏳ 請稍候 `{remain}` 秒後再點擊驗證（避免觸發 ACGN 伺服器查詢限流）。",
                ephemeral=True,
            )
            return

        self._last_check_ts = now
        await interaction.response.defer(ephemeral=True)
        _acquire_bind_inflight(
            bot,
            discord_user_id=self.discord_user_id,
            acgn_user_id=self.acgn_user_id,
        )
        try:
            try:
                acct = await bot.api.get_account_info(self.acgn_user_id, use_cache=False)
            except Exception as exc:
                await interaction.followup.send(
                    f"⚠️ {_format_safe_error('讀取 ACGN 個人資訊', exc, f'uid={self.acgn_user_id}')}",
                    ephemeral=True,
                )
                return

            about_desc = str(((acct or {}).get("about") or {}).get("description") or "")
            if self.code not in about_desc:
                await interaction.followup.send(
                    f"❌ 尚未在 **{self.acgn_name}** 的「個人簡介」中偵測到驗證碼 `{self.code}`。\n"
                    f"請確認已在 [ACGN 個人資訊頁]({BASE_URL}/accountInfo/{self.acgn_user_id}) 貼上驗證碼並按下儲存，約 2～3 秒後再點擊上方按鈕（驗證碼於 <t:{int(self.expires_at)}:R> 到期）。",
                    ephemeral=True,
                )
                return

            # API 回應後、寫入資料庫前於每使用者鎖內二次核對，防止已被新 /bind 取代或逾時的舊請求提交
            async with bot.get_bind_user_lock(self.discord_user_id):
                now_after = time.time()
                pending_after = bot._pending_binds.get(self.discord_user_id)
                if not self._is_pending_valid(pending_after, now_after):
                    if isinstance(pending_after, dict) and pending_after.get("code") == self.code:
                        bot._pending_binds.pop(self.discord_user_id, None)
                    self._disable_all()
                    await interaction.edit_original_response(
                        content="⌛ 此驗證碼已過期或已被新的 `/bind` 請求取代，請使用最新一次 `/bind` 取得的驗證碼。",
                        embed=None,
                        view=self,
                    )
                    return

                # 驗證通過 → 單一 BEGIN IMMEDIATE 交易內核對 DB 層級 ACGN 代次並原子寫入帳號綁定與名冊
                raw_db_acgn_gen = pending_after.get("db_acgn_generation") if isinstance(pending_after, dict) else None
                expected_db_acgn_gen = int(raw_db_acgn_gen) if raw_db_acgn_gen is not None else None
                try:
                    status, conflict = await bot._run_db(
                        bot.store.bind_account,
                        discord_user_id=self.discord_user_id,
                        acgn_user_id=self.acgn_user_id,
                        acgn_user_name=self.acgn_name,
                        sync_roster=True,
                        expected_acgn_generation=expected_db_acgn_gen,
                    )
                except Exception as exc:
                    log.warning("寫入 ACGN 帳號綁定失敗 (discord_uid=%s): %s", self.discord_user_id, exc)
                    await interaction.edit_original_response(
                        content="⚠️ 寫入綁定紀錄時發生暫時性資料庫錯誤，請稍後再試一次「驗證並完成綁定」。",
                        view=self,
                    )
                    return
                _invalidate_pending_bind(bot, self.discord_user_id)
                if status in ("ok", "already_bound_same"):
                    _bump_acgn_bind_state_generation(bot, self.acgn_user_id)
                self._disable_all()
        finally:
            _release_bind_inflight(
                bot,
                discord_user_id=self.discord_user_id,
                acgn_user_ids=(self.acgn_user_id,),
            )
        if status == "stale_generation":
            await interaction.edit_original_response(
                content="⌛ 此驗證碼已過期或目標 ACGN 帳號綁定狀態已變更，請重新執行 `/bind` 取得最新驗證碼。",
                embed=None,
                view=self,
            )
            return
        if status == "already_bound_same" and conflict is not None:
            await interaction.edit_original_response(
                content=f"ℹ️ 你目前已經綁定 ACGN 帳號 **{conflict.acgn_user_name}**（`{conflict.acgn_user_id}`）。",
                embed=None,
                view=self,
            )
            return
        if status == "already_bound_other" and conflict is not None:
            await interaction.edit_original_response(
                content=(
                    f"⛔ 你目前已綁定 ACGN 帳號 **{conflict.acgn_user_name}**（`{conflict.acgn_user_id}`），禁止重複綁定。\n"
                    "若要更換綁定帳號，請先執行 `/unbind` 後再重新 `/bind`。"
                ),
                embed=None,
                view=self,
            )
            return
        if status == "acgn_taken":
            await interaction.edit_original_response(
                content=f"⛔ ACGN 帳號 **{self.acgn_name}**（`{self.acgn_user_id}`）剛被其他 Discord 帳號綁定，無法重複綁定。",
                embed=None,
                view=self,
            )
            return

        ok_embed = discord.Embed(
            title="✅ 驗證通過，已完成帳號綁定",
            description=(
                f"已成功綁定 ACGN 帳號 **{self.acgn_name}**（`{self.acgn_user_id}`）。\n\n"
                "• 現在可以回到 ACGN 個人資訊頁將簡介裡的驗證碼刪除了。\n"
                "• 之後執行 `/stock` 會自動帶入持股與 VIP 試算分紅，也可用 `/me`、`/dividends` 或 `/vip_plan` 查看總資產與分紅規劃。"
            ),
            color=discord.Color.green(),
        )
        _set_timed_footer(ok_embed)
        await interaction.edit_original_response(content=None, embed=ok_embed, view=self)
        await interaction.followup.send(
            f"✅ 驗證通過！已成功綁定 ACGN 帳號 **{self.acgn_name}**（`{self.acgn_user_id}`），現在可以回 ACGN 個人簡介把驗證碼刪除了。",
            ephemeral=True,
        )

    @discord.ui.button(label="❌ 取消驗證", style=discord.ButtonStyle.secondary, row=1)
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.user.id != self.discord_user_id:
            await interaction.response.send_message(
                "⛔ 此按鈕僅限發起 `/bind` 的本人使用。",
                ephemeral=True,
            )
            return
        async with bot.get_bind_user_lock(self.discord_user_id):
            pending = bot._pending_binds.get(self.discord_user_id)
            if isinstance(pending, dict) and pending.get("code") == self.code:
                bot._pending_binds.pop(self.discord_user_id, None)
        self._disable_all()
        await interaction.response.edit_message(
            content="已取消本次帳號綁定驗證。",
            embed=None,
            view=self,
        )
