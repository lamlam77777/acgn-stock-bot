from __future__ import annotations

import asyncio
import math
import time

import discord

from acgnbot.charts import build_season_quota_message
from acgnbot.formatting import _ejson_unix_sec, _format_safe_error, fmt_num
from acgnbot.logsetup import log
from ddp_client import (
    ACGNStockClient,
    BASE_URL,
    VIP_MAX_SCORE_FACTOR,
    VIP_PREVIOUS_SEASON_SCORE_WEIGHT,
    estimate_next_season_capital,
    get_vip_thresholds,
    round_vip_score,
)
from storage import SubscriptionStore


def resolve_lv5_competition(
    top_vips: list[dict] | None,
    base_lv5_threshold: float,
    user_id: str | None = None,
) -> dict:
    """
    依該公司前 10 名 VIP（companyVips，按分數高到低、建立時間早到晚）計算實際 Lv.5 門檻：
    - 若玩家已在前 7 名：安全線為 max(基礎門檻, 第 8 名分數)
    - 若玩家未在前 7 名且第 7 名分數 >= 基礎門檻：須超越第 7 名（rank7 + 0.001）
    - 否則無額外競爭，維持基礎門檻
    """
    vips = sorted(
        top_vips or [],
        key=lambda v: (-float(v.get("score") or 0.0), _ejson_unix_sec(v.get("createdAt")) or 0),
    )
    user_rank: int | None = None
    if user_id:
        for idx, v in enumerate(vips, start=1):
            if str(v.get("userId") or "") == user_id:
                user_rank = idx
                break

    rank7_score = round_vip_score(float(vips[6].get("score") or 0.0)) if len(vips) >= 7 else None
    rank8_score = round_vip_score(float(vips[7].get("score") or 0.0)) if len(vips) >= 8 else None
    in_top7 = user_rank is not None and user_rank <= 7

    if in_top7:
        if rank8_score is not None and rank8_score > base_lv5_threshold:
            effective = rank8_score
            is_comp = True
        else:
            effective = base_lv5_threshold
            is_comp = False
    else:
        if rank7_score is not None and rank7_score >= base_lv5_threshold:
            effective = round_vip_score(rank7_score + 0.001)
            is_comp = True
        else:
            effective = base_lv5_threshold
            is_comp = False

    return {
        "baseThreshold": base_lv5_threshold,
        "effectiveThreshold": effective,
        "rank7Score": rank7_score,
        "rank8Score": rank8_score,
        "userRank": user_rank,
        "inTop7": in_top7,
        "isCompetitive": is_comp,
    }


def compute_vip_plan_rows(
    vip_entries: list[dict],
    mode: str = "maintain",
) -> dict:
    """
    依 ACGN Stock 官方規則（dbVips.js / buyProduct.js / adjustPreviousSeasonVipScores.js /
    dbUserOwnedProducts.js / summarizeAndDistributeProfits.js）計算玩家各 VIP 公司：
    - 本季已購金額與單季 10% 購買額度剩餘值
    - VIP 分數超額（溢位）或缺額（需補購金額區間 1.2×～1.0×）
    - 比對剩餘可用額度之額度缺口
    - 下季預估需購金額（×0.80 衰減＋增資後新資本額）
    """
    rows: list[dict] = []
    total_cur_min = 0
    total_cur_max = 0
    total_next_min = 0
    total_next_max = 0
    total_vip_spent = 0
    met_count = 0
    deficit_count = 0
    cur_over_rem_quota_count = 0
    next_over_quota_count = 0
    has_lv5 = False

    for entry in vip_entries:
        level = int(entry.get("level") or 0)
        score = float(entry.get("score") or 0.0)
        capital = int(entry.get("capital") or 0)
        next_capital = int(entry.get("nextCapital") or capital)
        if capital <= 0:
            continue

        if mode == "upgrade":
            target_level = min(5, level + 1)
        else:
            target_level = max(1, level)

        if target_level == 5:
            has_lv5 = True

        cur_thresholds = get_vip_thresholds(capital)
        next_thresholds = get_vip_thresholds(next_capital)

        lv5_info = entry.get("lv5Info")
        if target_level == 5 and isinstance(lv5_info, dict):
            cur_target = float(lv5_info.get("effectiveThreshold") or cur_thresholds[5])
        else:
            cur_target = cur_thresholds[target_level]
        cur_diff_score = round_vip_score(score - cur_target)
        if cur_diff_score >= 0:
            cur_surplus_score = cur_diff_score
            cur_need_score = 0.0
            cur_cost_min = 0
            cur_cost_max = 0
            met_count += 1
        else:
            cur_surplus_score = 0.0
            cur_need_score = abs(cur_diff_score)
            cur_cost_min = math.ceil(cur_need_score / VIP_MAX_SCORE_FACTOR)
            cur_cost_max = math.ceil(cur_need_score)
            deficit_count += 1

        cur_quota = math.ceil(capital * 0.1)
        cur_spent = int(entry.get("spentThisSeason") or 0)
        cur_rem_quota = max(0, cur_quota - cur_spent)
        cur_over_rem_quota = cur_cost_min > cur_rem_quota
        cur_quota_shortfall = max(0, cur_cost_min - cur_rem_quota)
        cur_tight_rem_quota = (not cur_over_rem_quota) and (cur_cost_max > cur_rem_quota)

        # 下季預測：假設本季達成目標門檻（若目前分數已高於目標則保留現有分數），換季乘以 0.80
        end_of_cur_score = max(score, cur_target)
        next_start_score = round_vip_score(end_of_cur_score * VIP_PREVIOUS_SEASON_SCORE_WEIGHT)
        next_target = next_thresholds[target_level]
        next_diff_score = round_vip_score(next_start_score - next_target)
        if next_diff_score >= 0:
            next_surplus_score = next_diff_score
            next_need_score = 0.0
            next_cost_min = 0
            next_cost_max = 0
        else:
            next_surplus_score = 0.0
            next_need_score = abs(next_diff_score)
            next_cost_min = math.ceil(next_need_score / VIP_MAX_SCORE_FACTOR)
            next_cost_max = math.ceil(next_need_score)

        next_quota = math.ceil(next_capital * 0.1)
        next_over_quota = next_cost_min > next_quota

        total_cur_min += cur_cost_min
        total_cur_max += cur_cost_max
        total_next_min += next_cost_min
        total_next_max += next_cost_max
        total_vip_spent += cur_spent
        if cur_over_rem_quota:
            cur_over_rem_quota_count += 1
        if next_over_quota:
            next_over_quota_count += 1

        rows.append(
            {
                "companyId": entry["companyId"],
                "companyName": entry["companyName"],
                "level": level,
                "targetLevel": target_level,
                "score": score,
                "capital": capital,
                "nextCapital": next_capital,
                "curTarget": cur_target,
                "curDiffScore": cur_diff_score,
                "curSurplusScore": cur_surplus_score,
                "curNeedScore": cur_need_score,
                "curCostMin": cur_cost_min,
                "curCostMax": cur_cost_max,
                "curQuota": cur_quota,
                "curSpent": cur_spent,
                "curRemQuota": cur_rem_quota,
                "curOverRemQuota": cur_over_rem_quota,
                "curQuotaShortfall": cur_quota_shortfall,
                "curTightRemQuota": cur_tight_rem_quota,
                "voucherSpent": int(entry.get("voucherSpent") or 0),
                "moneySpent": int(entry.get("moneySpent") or 0),
                "amountThisSeason": int(entry.get("amountThisSeason") or 0),
                "nextStartScore": next_start_score,
                "nextTarget": next_target,
                "nextDiffScore": next_diff_score,
                "nextSurplusScore": next_surplus_score,
                "nextNeedScore": next_need_score,
                "nextCostMin": next_cost_min,
                "nextCostMax": next_cost_max,
                "nextQuota": next_quota,
                "nextOverQuota": next_over_quota,
                "lv5Info": lv5_info,
            }
        )

    return {
        "rows": rows,
        "totalCurMin": total_cur_min,
        "totalCurMax": total_cur_max,
        "totalNextMin": total_next_min,
        "totalNextMax": total_next_max,
        "totalVipSpent": total_vip_spent,
        "metCount": met_count,
        "deficitCount": deficit_count,
        "curOverRemQuotaCount": cur_over_rem_quota_count,
        "nextOverQuotaCount": next_over_quota_count,
        "hasLv5": has_lv5,
    }


def _fmt_cost_range(c_min: int, c_max: int) -> str:
    if c_max <= 0:
        return "已達標 (`$0`)"
    if c_min == c_max:
        return f"`${fmt_num(c_min)}`"
    return f"`${fmt_num(c_min)}`～`${fmt_num(c_max)}`"


def build_vip_purchases_embed(
    plan_context: dict,
    page: int = 0,
    per_page: int = 8,
) -> tuple[discord.Embed, int]:
    """組裝 /vip_plan 的「本季購買明細」分頁 Embed，回傳 (embed, total_pages)。"""
    player_name = plan_context["playerName"]
    user_id = plan_context["userId"]
    season_summary = plan_context.get("seasonPurchases") or {}
    company_rows: list[dict] = season_summary.get("companies") or []
    recent_logs: list[dict] = season_summary.get("recentLogs") or []

    total_pages = max(1, math.ceil(len(company_rows) / per_page))
    page = max(0, min(page, total_pages - 1))

    embed = discord.Embed(
        title=f"🧾 {player_name} — 本季產品購買明細",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        color=discord.Color.blue(),
    )

    total_spent = int(season_summary.get("totalSpent") or 0)
    total_amount = int(season_summary.get("totalAmount") or 0)
    total_voucher = int(season_summary.get("totalVoucherCost") or 0)
    total_money = int(season_summary.get("totalMoneyCost") or 0)
    purchase_count = int(season_summary.get("purchaseCount") or 0)

    embed.add_field(
        name="本季已購總額",
        value=f"**`${fmt_num(total_spent)}`**（`{len(company_rows)}` 家）",
        inline=True,
    )
    embed.add_field(
        name="付款分拆（券／現）",
        value=f"消費券 `${fmt_num(total_voucher)}`\n現金 `${fmt_num(total_money)}`",
        inline=True,
    )
    embed.add_field(
        name="購買件數／筆數",
        value=f"`{fmt_num(total_amount)}` 件（`{fmt_num(purchase_count)}` 筆）",
        inline=True,
    )

    if not company_rows:
        embed.description = "本商業季度尚未查到任何產品購買紀錄。"
    else:
        start = page * per_page
        page_rows = company_rows[start : start + per_page]
        lines: list[str] = []
        for idx, c in enumerate(page_rows, start=start + 1):
            c_url = f"{BASE_URL}/company/detail/{c['companyId']}"
            vip_lv = c.get("vipLevel")
            vip_tag = f"`VIP Lv.{vip_lv}`" if vip_lv is not None else "`非VIP`"
            quota = c.get("quota")
            rem = c.get("remQuota")
            quota_str = (
                f"｜上限 `${fmt_num(quota)}`（剩 `${fmt_num(rem)}`）"
                if quota is not None and rem is not None
                else ""
            )
            pay_parts: list[str] = []
            if c.get("voucherSpent"):
                pay_parts.append(f"券`${fmt_num(c['voucherSpent'])}`")
            if c.get("moneySpent"):
                pay_parts.append(f"現`${fmt_num(c['moneySpent'])}`")
            pay_str = f"（{' / '.join(pay_parts)}）" if pay_parts else ""
            lines.append(
                f"{idx}. **[{c['companyName']}]({c_url})** {vip_tag}\n"
                f"　已購 `${fmt_num(c['spent'])}`（`{fmt_num(c['totalAmount'])}` 件）{pay_str}{quota_str}"
            )
        note = ""
        if season_summary.get("truncated"):
            note = "註：本季購買紀錄筆數過多，僅統計最新頁數範圍。\n\n"
        desc = note + "\n".join(lines)
        embed.description = desc if len(desc) <= 4090 else desc[:4085] + "\n…"

    if page == 0 and recent_logs:
        log_lines: list[str] = []
        for lg in recent_logs[:5]:
            ts_sec = int(lg["createdAtMs"]) // 1000 if lg.get("createdAtMs") else 0
            ts_str = f"<t:{ts_sec}:f>" if ts_sec > 0 else "時間未知"
            cname = lg.get("companyName") or lg.get("companyId") or "未知公司"
            pay_bits: list[str] = []
            if lg.get("voucherCost"):
                pay_bits.append(f"券`${fmt_num(lg['voucherCost'])}`")
            if lg.get("moneyCost"):
                pay_bits.append(f"現`${fmt_num(lg['moneyCost'])}`")
            pay_txt = " + ".join(pay_bits) if pay_bits else f"`${fmt_num(lg.get('totalCost', 0))}`"
            log_lines.append(f"• {ts_str}｜**{cname}** ×`{lg.get('amount', 0)}`（{pay_txt}）")
        embed.add_field(
            name="🕒 最近 5 筆購買紀錄",
            value="\n".join(log_lines)[:1020],
            inline=False,
        )

    embed.set_footer(
        text=f"第 {page + 1}/{total_pages} 頁｜資料來源：userOwnedProducts＋accountInfoLog（本商業季度）"
    )
    return embed, total_pages


def compute_vip_ladder_rows(vip_entries: list[dict]) -> dict:
    """
    計算清單內每家公司從目前分數出發，逐階升級至 Lv.1～Lv.5 的本季需購金額（1.2×～1.0×）、
    下季保級預估、Lv.1～4 固定單階增量，以及 Lv.5 實時前 7 名競爭門檻。
    """
    rows: list[dict] = []
    totals_by_level: dict[int, dict[str, int]] = {
        lv: {"costMin": 0, "costMax": 0, "metCount": 0, "deficitCount": 0, "overRemQuotaCount": 0}
        for lv in range(1, 6)
    }

    for entry in vip_entries:
        capital = int(entry.get("capital") or 0)
        if capital <= 0:
            continue
        next_capital = int(entry.get("nextCapital") or capital)
        level = int(entry.get("level") or 0)
        score = float(entry.get("score") or 0.0)
        cur_quota = math.ceil(capital * 0.1)
        cur_spent = int(entry.get("spentThisSeason") or 0)
        cur_rem_quota = max(0, cur_quota - cur_spent)
        thresholds = get_vip_thresholds(capital)
        next_thresholds = get_vip_thresholds(next_capital)
        lv5_info = entry.get("lv5Info") if isinstance(entry.get("lv5Info"), dict) else None

        # Lv.1～4 等距線性單階增量（0.2 × base）
        unit_step_score = thresholds[1]
        unit_step_min = math.ceil(unit_step_score / VIP_MAX_SCORE_FACTOR) if unit_step_score > 0 else 0
        unit_step_max = math.ceil(unit_step_score) if unit_step_score > 0 else 0

        steps: list[dict] = []
        for lv in range(1, 6):
            base_th = thresholds[lv]
            is_lv5_comp = False
            if lv == 5 and lv5_info:
                th = float(lv5_info.get("effectiveThreshold") or base_th)
                is_lv5_comp = bool(lv5_info.get("isCompetitive"))
            else:
                th = base_th

            # Lv.4→Lv.5 實際增量（競爭時會高於前幾階）
            prev_th = thresholds[lv - 1]
            step_delta_score = max(0.0, round_vip_score(th - prev_th))
            step_delta_min = math.ceil(step_delta_score / VIP_MAX_SCORE_FACTOR) if step_delta_score > 0 else 0
            step_delta_max = math.ceil(step_delta_score) if step_delta_score > 0 else 0

            diff = round_vip_score(score - th)
            if diff >= 0:
                surplus = diff
                need_score = 0.0
                cost_min = 0
                cost_max = 0
                over_rem = False
                tight_rem = False
                totals_by_level[lv]["metCount"] += 1
            else:
                surplus = 0.0
                need_score = abs(diff)
                cost_min = math.ceil(need_score / VIP_MAX_SCORE_FACTOR)
                cost_max = math.ceil(need_score)
                over_rem = cost_min > cur_rem_quota
                tight_rem = (not over_rem) and (cost_max > cur_rem_quota)
                totals_by_level[lv]["deficitCount"] += 1
                totals_by_level[lv]["costMin"] += cost_min
                totals_by_level[lv]["costMax"] += cost_max
                if over_rem:
                    totals_by_level[lv]["overRemQuotaCount"] += 1

            # 假設本季達成該階門檻後，下季 ×0.80 衰減之基礎保級預估
            end_score = max(score, th)
            next_start = round_vip_score(end_score * VIP_PREVIOUS_SEASON_SCORE_WEIGHT)
            next_th = next_thresholds[lv]
            n_need = max(0.0, round_vip_score(next_th - next_start))
            n_min = math.ceil(n_need / VIP_MAX_SCORE_FACTOR) if n_need > 0 else 0
            n_max = math.ceil(n_need) if n_need > 0 else 0

            steps.append(
                {
                    "targetLevel": lv,
                    "baseThreshold": base_th,
                    "threshold": th,
                    "isLv5Competitive": is_lv5_comp,
                    "surplusScore": surplus,
                    "needScore": need_score,
                    "costMin": cost_min,
                    "costMax": cost_max,
                    "stepDeltaMin": step_delta_min,
                    "stepDeltaMax": step_delta_max,
                    "nextCostMin": n_min,
                    "nextCostMax": n_max,
                    "overRemQuota": over_rem,
                    "tightRemQuota": tight_rem,
                }
            )

        rows.append(
            {
                "companyId": entry["companyId"],
                "companyName": entry["companyName"],
                "level": level,
                "score": score,
                "capital": capital,
                "curQuota": cur_quota,
                "curSpent": cur_spent,
                "curRemQuota": cur_rem_quota,
                "unitStepMin": unit_step_min,
                "unitStepMax": unit_step_max,
                "lv5Info": lv5_info,
                "steps": steps,
            }
        )

    return {
        "rows": rows,
        "totalsByLevel": totals_by_level,
    }


def build_vip_ladder_embed(
    plan_context: dict,
    page: int = 0,
    per_page: int = 3,
) -> tuple[discord.Embed, int]:
    """組裝 /vip_plan 的「逐階升級試算（Lv.1～Lv.5）」分頁 Embed（含 Lv.5 實時前 7 名門檻）。"""
    calc = compute_vip_ladder_rows(plan_context["entries"])
    rows = calc["rows"]
    totals = calc["totalsByLevel"]
    total_pages = max(1, math.ceil(len(rows) / per_page))
    page = max(0, min(page, total_pages - 1))

    player_name = plan_context["playerName"]
    user_id = plan_context["userId"]
    embed = discord.Embed(
        title=f"📈 {player_name} — VIP 逐階升級試算（Lv.1～Lv.5）",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        color=discord.Color.orange(),
    )

    lv1_3_lines = []
    for lv in (1, 2, 3):
        t = totals[lv]
        warn = f" ⚠️{t['overRemQuotaCount']}家超額度" if t["overRemQuotaCount"] else ""
        lv1_3_lines.append(f"**Lv.{lv}**：{_fmt_cost_range(t['costMin'], t['costMax'])}{warn}")
    lv4_5_lines = []
    for lv in (4, 5):
        t = totals[lv]
        warn = f" ⚠️{t['overRemQuotaCount']}家超額度" if t["overRemQuotaCount"] else ""
        tag = "（含前7競爭）" if lv == 5 else ""
        lv4_5_lines.append(f"**Lv.{lv}**{tag}：{_fmt_cost_range(t['costMin'], t['costMax'])}{warn}")

    embed.add_field(name=f"全清單合計（共 {len(rows)} 家）", value="\n".join(lv1_3_lines), inline=True)
    embed.add_field(name="高階目標合計", value="\n".join(lv4_5_lines), inline=True)

    vouchers = plan_context.get("vouchers")
    money = plan_context.get("money")
    if vouchers is not None or money is not None:
        w_lines = []
        if vouchers is not None:
            w_lines.append(f"消費券 `${fmt_num(vouchers)}`")
        if money is not None:
            w_lines.append(f"現金 `${fmt_num(money)}`")
        embed.add_field(name="帳號餘額參考", value="\n".join(w_lines), inline=True)

    if not rows:
        embed.description = "目前查無可試算的 VIP 或持股公司。"
    else:
        start = page * per_page
        page_rows = rows[start : start + per_page]
        blocks: list[str] = []
        for idx, r in enumerate(page_rows, start=start + 1):
            c_url = f"{BASE_URL}/company/detail/{r['companyId']}"
            lv5_info = r.get("lv5Info") or {}
            rank_tag = f"｜前7第 `{lv5_info['userRank']}` 名" if lv5_info.get("inTop7") else ""
            header = (
                f"{idx}. **[{r['companyName']}]({c_url})** `Lv.{r['level']}`{rank_tag}\n"
                f"　分數 `{r['score']:,.1f}`｜已購 `${fmt_num(r['curSpent'])}` / 剩餘額度 `${fmt_num(r['curRemQuota'])}`"
                f"｜Lv.1～4 每階 `+{fmt_num(r['unitStepMin'])}`～`{fmt_num(r['unitStepMax'])}`"
            )
            step_lines = [header]
            for s in r["steps"]:
                lv = s["targetLevel"]
                if lv == 5 and s["isLv5Competitive"]:
                    th_label = (
                        f"前7線 `{s['threshold']:,.1f}`(基礎`{s['baseThreshold']:,.1f}`)"
                        if not lv5_info.get("inTop7")
                        else f"守前7線 `{s['threshold']:,.1f}`"
                    )
                elif lv == 5:
                    th_label = f"門檻 `{s['threshold']:,.1f}`(前7未滿)"
                else:
                    th_label = f"門檻 `{s['threshold']:,.1f}`"

                if s["needScore"] <= 0:
                    st = f"✅ 已達標(`+{s['surplusScore']:,.1f}`分)"
                else:
                    st = f"尚需 {_fmt_cost_range(s['costMin'], s['costMax'])}"
                    if s["overRemQuota"]:
                        st += " ⚠️超額度"
                    elif s["tightRemQuota"]:
                        st += " ⚡需買1.2×"

                if lv == 5 and s["isLv5Competitive"]:
                    tail = f"Lv.4→5 增量 `${fmt_num(s['stepDeltaMin'])}`～`${fmt_num(s['stepDeltaMax'])}`"
                else:
                    tail = f"下季保級 {_fmt_cost_range(s['nextCostMin'], s['nextCostMax'])}"
                step_lines.append(f"　• `Lv.{lv}`（{th_label}）：{st}｜{tail}")
            blocks.append("\n".join(step_lines))

        desc = (
            "以下列出每家公司升至各階所需補購金額（1.2×～1.0×）；`Lv.5` 已即時納入前 7 名競爭分數線：\n\n"
            + "\n\n".join(blocks)
        )
        embed.description = desc if len(desc) <= 4090 else desc[:4085] + "\n…"

    embed.set_footer(
        text=f"第 {page + 1}/{total_pages} 頁｜Lv.1～4 為等距線性門檻；Lv.5 取 max(基礎門檻, 第7名競爭線)"
    )
    return embed, total_pages


def build_vip_plan_embed(
    plan_context: dict,
    mode: str = "maintain",
    page: int = 0,
    per_page: int = 6,
) -> tuple[discord.Embed, int]:
    """組裝 /vip_plan 互動 Embed（保級／升下一級／本季購買明細），回傳 (embed, total_pages)。"""
    if mode == "purchases":
        return build_vip_purchases_embed(plan_context, page=page, per_page=8)
    if mode == "ladder":
        return build_vip_ladder_embed(plan_context, page=page, per_page=3)

    calc = compute_vip_plan_rows(plan_context["entries"], mode=mode)
    rows = calc["rows"]
    total_pages = max(1, math.ceil(len(rows) / per_page))
    page = max(0, min(page, total_pages - 1))

    mode_label = "升下一級模式" if mode == "upgrade" else "保級模式"
    player_name = plan_context["playerName"]
    user_id = plan_context["userId"]
    vouchers = plan_context.get("vouchers")
    money = plan_context.get("money")
    total_vip_count = plan_context.get("totalVipCount", len(rows))
    sealed_skipped = plan_context.get("sealedSkipped", 0)
    season_summary = plan_context.get("seasonPurchases") or {}

    embed = discord.Embed(
        title=f"🛍️ {player_name} — VIP 產品消費規劃（{mode_label}）",
        url=f"{BASE_URL}/accountInfo/{user_id}",
        color=discord.Color.purple() if mode == "upgrade" else discord.Color.teal(),
    )

    # Field 1: 本季已購狀態
    season_spent = int(season_summary.get("totalSpent") or 0)
    season_v = int(season_summary.get("totalVoucherCost") or 0)
    season_m = int(season_summary.get("totalMoneyCost") or 0)
    season_co_cnt = len(season_summary.get("companies") or [])
    bought_lines = [f"合計 **`${fmt_num(season_spent)}`**（`{season_co_cnt}` 家）"]
    if season_v or season_m:
        bought_lines.append(f"券 `${fmt_num(season_v)}`｜現 `${fmt_num(season_m)}`")
    else:
        bought_lines.append("本季尚無購買紀錄")
    embed.add_field(name="本季已購狀態", value="\n".join(bought_lines), inline=True)

    # Field 2: 超額 / 缺額與下季預估
    cur_total_str = _fmt_cost_range(calc["totalCurMin"], calc["totalCurMax"])
    next_total_str = _fmt_cost_range(calc["totalNextMin"], calc["totalNextMax"])
    status_lines = [
        f"✅超額 `{calc['metCount']}` 家｜❌缺額 `{calc['deficitCount']}` 家",
        f"本季尚缺：{cur_total_str}",
        f"下季預估：{next_total_str}",
    ]
    if calc["curOverRemQuotaCount"] > 0:
        status_lines.append(f"⚠️ `{calc['curOverRemQuotaCount']}` 家剩餘額度不足")
    embed.add_field(name="超額／缺額總計", value="\n".join(status_lines), inline=True)

    # Field 3: 帳號餘額參考
    wallet_lines: list[str] = []
    if vouchers is not None:
        wallet_lines.append(f"消費券 `${fmt_num(vouchers)}`")
        if calc["totalCurMax"] > 0:
            if vouchers >= calc["totalCurMax"]:
                wallet_lines.append("✅ 券可全額覆蓋本季缺額")
            elif vouchers >= calc["totalCurMin"]:
                cash_hi = calc["totalCurMax"] - vouchers
                wallet_lines.append(f"扣券最多補 `${fmt_num(cash_hi)}`")
            else:
                cash_lo = calc["totalCurMin"] - vouchers
                cash_hi = calc["totalCurMax"] - vouchers
                wallet_lines.append(f"扣券補 `${fmt_num(cash_lo)}`～`${fmt_num(cash_hi)}`")
    if money is not None:
        wallet_lines.append(f"現金 `${fmt_num(money)}`")
    if wallet_lines:
        embed.add_field(name="帳號餘額參考", value="\n".join(wallet_lines), inline=True)

    start = page * per_page
    page_rows = rows[start : start + per_page]
    lines: list[str] = []
    for idx, r in enumerate(page_rows, start=start + 1):
        c_url = f"{BASE_URL}/company/detail/{r['companyId']}"
        lv_str = (
            f"Lv.{r['level']}→Lv.{r['targetLevel']}"
            if r["targetLevel"] != r["level"]
            else f"Lv.{r['level']}"
        )
        if r["curNeedScore"] <= 0:
            state_str = f"✅ 超額 `+{r['curSurplusScore']:,.1f}` 分"
        else:
            state_str = (
                f"❌ 缺額 `-{r['curNeedScore']:,.1f}` 分（需補 {_fmt_cost_range(r['curCostMin'], r['curCostMax'])}）"
            )
            if r["curOverRemQuota"]:
                state_str += f" ⚠️剩餘額度不足(缺口 `${fmt_num(r['curQuotaShortfall'])}`)"
            elif r["curTightRemQuota"]:
                state_str += " ⚡需買1.2×高價品"

        if r["nextNeedScore"] <= 0:
            next_part = f"已達標(`+{r['nextSurplusScore']:,.1f}`分)"
        else:
            next_part = _fmt_cost_range(r["nextCostMin"], r["nextCostMax"])
            if r["nextOverQuota"]:
                next_part += f"⚠️超上限"

        lines.append(
            f"{idx}. **[{r['companyName']}]({c_url})** `{lv_str}`"
            f"（`{r['score']:,.1f}` / `{r['curTarget']:,.1f}`）\n"
            f"　狀態：{state_str}\n"
            f"　本季已購：`${fmt_num(r['curSpent'])}` / 上限 `${fmt_num(r['curQuota'])}`（剩 `${fmt_num(r['curRemQuota'])}`）｜下季：{next_part}"
        )

    holding_added = int(plan_context.get("holdingAddedCount") or 0)
    vip_included = max(0, len(rows) - holding_added)
    if plan_context.get("fallbackFromHoldings"):
        header_notes: list[str] = [
            f"查無現有 VIP，已自動載入 `{len(rows)}` 家持股公司以 `Lv.0→Lv.1` 試算"
            + (f"（略過 `{sealed_skipped}` 家查封）" if sealed_skipped else "")
            + "；補購金額為 1.2×(高價品)～1.0×(低價品)"
        ]
    elif holding_added > 0:
        header_notes = [
            f"統計 `{len(rows)}` 家公司（含 `{vip_included}` 家 VIP 紀錄＋`{holding_added}` 家 `Lv.0` 持股"
            + (f"，略過 `{sealed_skipped}` 家查封" if sealed_skipped else "")
            + "）；補購金額為 1.2×(高價品)～1.0×(低價品)"
        ]
    else:
        header_notes = [
            f"統計 `{len(rows)}` 家有效 VIP 公司（共查得 `{total_vip_count}` 筆"
            + (f"，略過 `{sealed_skipped}` 家查封" if sealed_skipped else "")
            + "）；補購金額為 1.2×(高價品)～1.0×(低價品)"
        ]
    if calc["hasLv5"]:
        header_notes.append("註：Lv.5 除達分數門檻外，實際仍須名列該公司前 7 名。")

    desc_text = "\n".join(header_notes) + "\n\n" + "\n".join(lines)
    if len(desc_text) > 4090:
        desc_text = desc_text[:4085] + "\n…"
    embed.description = desc_text

    footer_parts = [
        f"第 {page + 1}/{total_pages} 頁",
        "下季預測＝本季達標後 ×0.80 衰減，依本季營利與增資率預估下季資本額",
    ]
    embed.set_footer(text="｜".join(footer_parts))
    return embed, total_pages


class VipPlanView(discord.ui.View):
    """互動切換保級／升下一級／本季購買明細與翻頁瀏覽。"""

    def __init__(self, plan_context: dict, mode: str = "maintain") -> None:
        super().__init__(timeout=300)
        self.plan_context = plan_context
        self.mode = mode
        self.page = 0
        self.total_pages = self._calc_total_pages()
        self._sync_buttons()

    def _calc_total_pages(self) -> int:
        if self.mode == "purchases":
            cnt = len((self.plan_context.get("seasonPurchases") or {}).get("companies") or [])
            return max(1, math.ceil(cnt / 8))
        if self.mode == "ladder":
            return max(1, math.ceil(len(self.plan_context["entries"]) / 3))
        return max(1, math.ceil(len(self.plan_context["entries"]) / 6))

    def _sync_buttons(self) -> None:
        self.btn_maintain.style = (
            discord.ButtonStyle.primary if self.mode == "maintain" else discord.ButtonStyle.secondary
        )
        self.btn_upgrade.style = (
            discord.ButtonStyle.primary if self.mode == "upgrade" else discord.ButtonStyle.secondary
        )
        self.btn_ladder.style = (
            discord.ButtonStyle.primary if self.mode == "ladder" else discord.ButtonStyle.secondary
        )
        self.btn_purchases.style = (
            discord.ButtonStyle.primary if self.mode == "purchases" else discord.ButtonStyle.secondary
        )
        self.btn_prev.disabled = self.page <= 0
        self.btn_next.disabled = self.page >= self.total_pages - 1

    async def _render(self, interaction: discord.Interaction) -> None:
        embed, self.total_pages = build_vip_plan_embed(
            self.plan_context,
            mode=self.mode,
            page=self.page,
        )
        self.page = max(0, min(self.page, self.total_pages - 1))
        self._sync_buttons()
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="🛡️ 保級模式", style=discord.ButtonStyle.primary, row=0)
    async def btn_maintain(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "maintain"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="⬆️ 升下一級", style=discord.ButtonStyle.secondary, row=0)
    async def btn_upgrade(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "upgrade"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="📈 逐階升級試算", style=discord.ButtonStyle.secondary, row=1)
    async def btn_ladder(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "ladder"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="🧾 本季購買明細", style=discord.ButtonStyle.secondary, row=1)
    async def btn_purchases(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.mode = "purchases"
        self.page = 0
        await self._render(interaction)

    @discord.ui.button(label="◀️ 上一頁", style=discord.ButtonStyle.secondary, row=3)
    async def btn_prev(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.page > 0:
            self.page -= 1
        await self._render(interaction)

    @discord.ui.button(label="下一頁 ▶️", style=discord.ButtonStyle.secondary, row=3)
    async def btn_next(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.page < self.total_pages - 1:
            self.page += 1
        await self._render(interaction)

    @discord.ui.button(label="📊 消費額度分佈圖", style=discord.ButtonStyle.primary, row=2)
    async def btn_quota_chart(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        is_ephemeral = bool(getattr(getattr(interaction, "message", None), "flags", None) and interaction.message.flags.ephemeral)
        await interaction.response.defer(ephemeral=is_ephemeral, thinking=True)
        try:
            embed, file = await build_season_quota_message(self.plan_context)
            await interaction.followup.send(embed=embed, file=file, ephemeral=is_ephemeral)
        except ValueError as val_exc:
            await interaction.followup.send(str(val_exc), ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(_format_safe_error("產生消費額度分佈圖", exc), ephemeral=True)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True


async def _ensure_fresh_seasons(
    api: ACGNStockClient,
    seasons: list[dict] | None,
) -> list[dict]:
    """若快取中的最新商業季度 endDate <= now_ms（已跨季結算），強制以 use_cache=False 重抓一次。"""
    if seasons:
        end_sec = _ejson_unix_sec(seasons[0].get("endDate"))
        if end_sec is not None and (end_sec * 1000) <= int(time.time() * 1000):
            try:
                fresh = await api.get_recent_seasons(use_cache=False)
                if fresh:
                    return list(fresh)
            except Exception as exc:
                log.warning("商業季度過期重抓失敗，暫沿用快取季度: %s", exc)
    return list(seasons or [])


async def fetch_vip_plan_context(
    api: ACGNStockClient,
    store: SubscriptionStore,
    user_id: str,
    max_companies: int = 15,
) -> tuple[dict | None, str]:
    """抓取玩家 VIP 清單、本季已購產品與消費明細、帳號餘額與各公司詳細資料。"""
    max_pages = max(1, math.ceil(max_companies / 10))
    seasons, account_doc, user_http, vip_rows, holdings = await asyncio.gather(
        api.get_recent_seasons(),
        api.get_account_info(user_id),
        api.get_user_info_http(user_id),
        api.get_user_vip_titles(user_id, max_pages=max_pages),
        api.get_account_own_stocks(user_id, offset=0, limit=max_companies, include_seal=False),
    )

    profile = (account_doc or {}).get("profile") or {}
    player_name = profile.get("name") or (user_http or {}).get("name") or user_id
    if profile.get("name") or (user_http or {}).get("name"):
        await asyncio.to_thread(store.upsert_user, user_id=user_id, name=player_name)

    seasons = await _ensure_fresh_seasons(api, seasons)
    cur_season = seasons[0] if seasons else {}
    season_id = str(cur_season.get("_id") or "")
    begin_sec = _ejson_unix_sec(cur_season.get("beginDate"))
    season_begin_ms = (begin_sec * 1000) if begin_sec else 0

    owned_res: dict = {"byCompany": {}, "totalSpent": 0, "totalAmount": 0, "truncated": False}
    logs_res: dict = {
        "logs": [],
        "byCompany": {},
        "totalVoucherCost": 0,
        "totalMoneyCost": 0,
        "totalCost": 0,
        "purchaseCount": 0,
        "truncated": False,
    }
    if season_id:
        owned_res, logs_res = await asyncio.gather(
            api.get_user_current_season_owned_products(user_id, season_id),
            api.get_user_current_season_product_logs(user_id, season_begin_ms),
        )

    owned_by_co: dict[str, dict] = owned_res.get("byCompany") or {}
    logs_by_co: dict[str, dict] = logs_res.get("byCompany") or {}

    # 合併現有 VIP 紀錄與其他尚未建立 VIP 的持股公司（一律補入以 Lv.0→Lv.1 計算）
    fallback_from_holdings = (not vip_rows) and bool(holdings)
    target_vips: list[dict] = []
    seen_target_cids: set[str] = set()
    for v in vip_rows:
        cid = str(v.get("companyId") or "")
        if not cid or cid in seen_target_cids:
            continue
        seen_target_cids.add(cid)
        target_vips.append(v)
        if len(target_vips) >= max_companies:
            break

    holding_cids_added: set[str] = set()
    if len(target_vips) < max_companies:
        for h in holdings or []:
            cid = str(h.get("companyId") or "")
            if not cid or cid in seen_target_cids:
                continue
            seen_target_cids.add(cid)
            holding_cids_added.add(cid)
            target_vips.append({"companyId": cid, "level": 0, "score": 0.0})
            if len(target_vips) >= max_companies:
                break

    if not target_vips and not owned_by_co and not logs_by_co:
        return (
            None,
            f"玩家 **{player_name}** 目前查無 VIP 資格、持股或本季產品購買紀錄（可搭配 `company` 參數直接試算指定公司 Lv.1～5 門檻）。",
        )

    vip_level_map = {str(v.get("companyId") or ""): int(v.get("level") or 0) for v in vip_rows if v.get("companyId")}

    # 收集需要查詢公司詳情的 companyId（VIP 公司 + 本季有消費的非 VIP 公司，總計最多 30 家）
    vip_cids = [str(v.get("companyId") or "") for v in target_vips if v.get("companyId")]
    extra_bought_cids = [
        cid for cid in set(owned_by_co.keys()) | set(logs_by_co.keys())
        if cid and cid not in vip_cids
    ][:15]
    all_cids_to_load = vip_cids + extra_bought_cids

    sem = asyncio.Semaphore(4)

    vip_cid_set = set(vip_cids)

    async def _load_company(cid: str) -> tuple[str, dict | None, list[dict] | None]:
        async with sem:
            try:
                comp = await api.get_company_detail(cid)
            except Exception:
                comp = None
            top_vips = None
            if comp and not comp.get("isSeal") and cid in vip_cid_set:
                try:
                    top_vips = await api.get_company_vips(cid, level=None, offset=0)
                except Exception:
                    top_vips = None
        return cid, comp, top_vips

    comp_triples = await asyncio.gather(*(_load_company(cid) for cid in all_cids_to_load))
    comp_map: dict[str, dict] = {cid: comp for cid, comp, _ in comp_triples if comp}
    top_vips_map: dict[str, list[dict]] = {cid: tv for cid, _, tv in comp_triples if tv is not None}

    entries = []
    sealed_skipped = 0
    holding_added_count = 0
    for v in target_vips:
        cid = str(v.get("companyId") or "")
        comp = comp_map.get(cid)
        if not comp:
            continue
        if comp.get("isSeal"):
            sealed_skipped += 1
            continue
        if cid in holding_cids_added:
            holding_added_count += 1
        o_info = owned_by_co.get(cid) or {}
        l_info = logs_by_co.get(cid) or {}
        spent = int(o_info.get("spent") or l_info.get("totalCost") or 0)
        cap_val = int(comp.get("capital") or 0)
        base_lv5 = get_vip_thresholds(cap_val)[5] if cap_val > 0 else 0.0
        lv5_info = resolve_lv5_competition(top_vips_map.get(cid), base_lv5, user_id=user_id)
        entries.append(
            {
                "companyId": cid,
                "companyName": comp.get("companyName") or cid,
                "level": int(v.get("level") or 0),
                "score": float(v.get("score") or 0.0),
                "capital": cap_val,
                "nextCapital": estimate_next_season_capital(comp),
                "spentThisSeason": spent,
                "voucherSpent": int(l_info.get("voucherCost") or 0),
                "moneySpent": int(l_info.get("moneyCost") or 0),
                "amountThisSeason": int(o_info.get("totalAmount") or l_info.get("totalAmount") or 0),
                "lv5Info": lv5_info,
            }
        )

    # 組裝本季所有已購買公司清單（供「🧾 本季購買明細」分頁使用）
    bought_companies: list[dict] = []
    for cid in set(owned_by_co.keys()) | set(logs_by_co.keys()):
        if not cid:
            continue
        o_info = owned_by_co.get(cid) or {}
        l_info = logs_by_co.get(cid) or {}
        spent = int(o_info.get("spent") or l_info.get("totalCost") or 0)
        if spent <= 0:
            continue
        comp = comp_map.get(cid)
        cname = (comp or {}).get("companyName") or cid
        cap = int((comp or {}).get("capital") or 0)
        quota = math.ceil(cap * 0.1) if cap > 0 else None
        rem_quota = max(0, quota - spent) if quota is not None else None
        bought_companies.append(
            {
                "companyId": cid,
                "companyName": cname,
                "spent": spent,
                "totalAmount": int(o_info.get("totalAmount") or l_info.get("totalAmount") or 0),
                "voucherSpent": int(l_info.get("voucherCost") or 0),
                "moneySpent": int(l_info.get("moneyCost") or 0),
                "vipLevel": vip_level_map.get(cid),
                "quota": quota,
                "remQuota": rem_quota,
            }
        )
    bought_companies.sort(key=lambda x: x["spent"], reverse=True)

    recent_logs_named = []
    for lg in (logs_res.get("logs") or [])[:10]:
        cid = lg.get("companyId") or ""
        comp = comp_map.get(cid)
        recent_logs_named.append(
            {
                **lg,
                "companyName": (comp or {}).get("companyName") or cid,
            }
        )

    total_season_spent = int(owned_res.get("totalSpent") or logs_res.get("totalCost") or 0)
    total_season_amount = int(owned_res.get("totalAmount") or sum(x["totalAmount"] for x in bought_companies))

    return (
        {
            "userId": user_id,
            "playerName": player_name,
            "vouchers": profile.get("vouchers"),
            "money": profile.get("money"),
            "totalVipCount": len(vip_rows),
            "fallbackFromHoldings": fallback_from_holdings,
            "holdingAddedCount": holding_added_count,
            "sealedSkipped": sealed_skipped,
            "entries": entries,
            "seasonPurchases": {
                "seasonId": season_id,
                "totalSpent": total_season_spent,
                "totalAmount": total_season_amount,
                "totalVoucherCost": int(logs_res.get("totalVoucherCost") or 0),
                "totalMoneyCost": int(logs_res.get("totalMoneyCost") or 0),
                "purchaseCount": int(logs_res.get("purchaseCount") or 0),
                "truncated": bool(owned_res.get("truncated") or logs_res.get("truncated")),
                "companies": bought_companies,
                "recentLogs": recent_logs_named,
            },
        },
        "",
    )


async def build_single_company_vip_embed(
    api: ACGNStockClient,
    store: SubscriptionStore,
    company_query: str,
    user_id: str | None = None,
) -> tuple[discord.Embed | None, str]:
    """針對單一公司建立 Lv.1～Lv.5 完整 VIP 門檻、本季已購／剩餘額度、超額／缺額與下季預估 Embed。"""
    comp = await api.resolve_company(company_query)
    if not comp:
        return None, f"找不到符合「{company_query}」的公司。"

    cid = str(comp.get("_id") or "")
    cname = comp.get("companyName") or cid
    capital = int(comp.get("capital") or 0)
    next_capital = estimate_next_season_capital(comp)
    cur_quota = math.ceil(capital * 0.1) if capital > 0 else 0
    next_quota = math.ceil(next_capital * 0.1) if next_capital > 0 else 0

    cur_level = 0
    cur_score = 0.0
    spent = 0
    voucher_spent = 0
    money_spent = 0
    amount_bought = 0
    vouchers = None
    money = None
    player_name = None

    if user_id:
        seasons, account_doc, user_http, vip_rows = await asyncio.gather(
            api.get_recent_seasons(),
            api.get_account_info(user_id),
            api.get_user_info_http(user_id),
            api.get_user_vip_titles(user_id, max_pages=5),
        )
        profile = (account_doc or {}).get("profile") or {}
        player_name = profile.get("name") or (user_http or {}).get("name") or user_id
        vouchers = profile.get("vouchers")
        money = profile.get("money")
        if profile.get("name") or (user_http or {}).get("name"):
            await asyncio.to_thread(store.upsert_user, user_id=user_id, name=player_name)

        for v in vip_rows:
            if str(v.get("companyId") or "") == cid:
                cur_level = int(v.get("level") or 0)
                cur_score = float(v.get("score") or 0.0)
                break

        seasons = await _ensure_fresh_seasons(api, seasons)
        cur_season = seasons[0] if seasons else {}
        season_id = str(cur_season.get("_id") or "")
        begin_sec = _ejson_unix_sec(cur_season.get("beginDate"))
        season_begin_ms = (begin_sec * 1000) if begin_sec else 0
        if season_id:
            owned_res, logs_res = await asyncio.gather(
                api.get_user_current_season_owned_products(user_id, season_id),
                api.get_user_current_season_product_logs(user_id, season_begin_ms),
            )
            o_info = (owned_res.get("byCompany") or {}).get(cid) or {}
            l_info = (logs_res.get("byCompany") or {}).get(cid) or {}
            spent = int(o_info.get("spent") or l_info.get("totalCost") or 0)
            voucher_spent = int(l_info.get("voucherCost") or 0)
            money_spent = int(l_info.get("moneyCost") or 0)
            amount_bought = int(o_info.get("totalAmount") or l_info.get("totalAmount") or 0)

    try:
        top_vips = await api.get_company_vips(cid, level=None, offset=0)
    except Exception:
        top_vips = None

    rem_quota = max(0, cur_quota - spent)
    cur_thresholds = get_vip_thresholds(capital)
    next_thresholds = get_vip_thresholds(next_capital)
    lv5_info = resolve_lv5_competition(top_vips, cur_thresholds[5], user_id=user_id)

    title_who = f"{player_name} × {cname}" if player_name else cname
    embed = discord.Embed(
        title=f"🛍️ {title_who} — VIP Lv.1～5 消費門檻試算",
        url=f"{BASE_URL}/company/detail/{cid}",
        color=discord.Color.teal(),
    )

    cap_note = f"資本額 `${fmt_num(capital)}`"
    if next_capital != capital:
        cap_note += f"\n預估下季 `${fmt_num(next_capital)}`"
    vip_field_val = (
        f"目前：`Lv.{cur_level}`（分數 `{cur_score:,.1f}`）\n{cap_note}"
        if player_name
        else f"未綁定／未指定玩家（以 `Lv.0` 試算）\n{cap_note}"
    )
    embed.add_field(name="目前 VIP 與資本額", value=vip_field_val, inline=True)

    quota_lines = [
        f"單季 10% 上限 `${fmt_num(cur_quota)}`",
        f"本季已購 `${fmt_num(spent)}`" + (f"（`{fmt_num(amount_bought)}` 件）" if amount_bought else ""),
        f"剩餘額度 `${fmt_num(rem_quota)}`",
    ]
    if voucher_spent or money_spent:
        quota_lines.append(f"券 `${fmt_num(voucher_spent)}`｜現 `${fmt_num(money_spent)}`")
    embed.add_field(name="本季購買與額度", value="\n".join(quota_lines), inline=True)

    if vouchers is not None or money is not None:
        w_lines = []
        if vouchers is not None:
            w_lines.append(f"消費券 `${fmt_num(vouchers)}`")
        if money is not None:
            w_lines.append(f"現金 `${fmt_num(money)}`")
        embed.add_field(name="帳號餘額參考", value="\n".join(w_lines), inline=True)

    lines: list[str] = []
    if comp.get("isSeal"):
        lines.append("⚠️ **此公司目前處於查封狀態**，以下數值僅供參考。\n")

    for lv in range(1, 6):
        c_th = lv5_info["effectiveThreshold"] if lv == 5 else cur_thresholds[lv]
        n_th = next_thresholds[lv]
        diff = round_vip_score(cur_score - c_th)
        if diff >= 0:
            cur_str = f"✅ 超額 `+{diff:,.1f}` 分"
            need_min = 0
            need_max = 0
        else:
            need = abs(diff)
            need_min = math.ceil(need / VIP_MAX_SCORE_FACTOR)
            need_max = math.ceil(need)
            cur_str = f"❌ 缺額 `-{need:,.1f}` 分｜需補 {_fmt_cost_range(need_min, need_max)}"
            if need_min > rem_quota:
                cur_str += f" ⚠️超剩餘額度(缺口 `${fmt_num(need_min - rem_quota)}`)"
            elif need_max > rem_quota:
                cur_str += " ⚡需買1.2×高價品"

        end_score = max(cur_score, c_th)
        next_start = round_vip_score(end_score * VIP_PREVIOUS_SEASON_SCORE_WEIGHT)
        n_diff = round_vip_score(next_start - n_th)
        if n_diff >= 0:
            next_str = f"已達標(`+{n_diff:,.1f}`分)"
        else:
            n_need = abs(n_diff)
            n_min = math.ceil(n_need / VIP_MAX_SCORE_FACTOR)
            n_max = math.ceil(n_need)
            next_str = _fmt_cost_range(n_min, n_max)
            if n_min > next_quota:
                next_str += " ⚠️超下季上限"

        if lv == 5 and lv5_info["isCompetitive"]:
            lv5_desc = (
                f"前7競爭線 `{c_th:,.1f}` 分（基礎 `{cur_thresholds[5]:,.1f}`）"
                if not lv5_info["inTop7"]
                else f"守前7線 `{c_th:,.1f}` 分（目前第 `{lv5_info['userRank']}`/7 名）"
            )
            lv_tag = f"**Lv.5**"
            th_txt = lv5_desc
        elif lv == 5:
            rank_note = f"目前第 `{lv5_info['userRank']}`/7 名" if lv5_info["inTop7"] else "前7名尚有空位"
            lv_tag = f"**Lv.5**（{rank_note}）"
            th_txt = f"門檻 `{c_th:,.1f}` 分"
        else:
            lv_tag = f"**Lv.{lv}**"
            th_txt = f"門檻 `{c_th:,.1f}` 分"
        if player_name and lv == cur_level:
            lv_tag += " ◀ 目前"
        lines.append(
            f"{lv_tag}｜{th_txt}\n"
            f"　本季：{cur_str}\n"
            f"　下季預估（門檻 `{n_th:,.1f}`）：{next_str}"
        )

    embed.description = "\n".join(lines)
    embed.set_footer(
        text="補購金額區間＝1.2×(最高價產品)～1.0×(最低價產品)｜下季預測＝本季達標後 ×0.80 衰減並依本季營利增資預估"
    )
    return embed, ""
