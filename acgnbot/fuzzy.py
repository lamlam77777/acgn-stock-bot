from __future__ import annotations

import difflib

from storage import SavedUser


def _is_subsequence(needle: str, haystack: str) -> bool:
    """檢查 needle 是否依字元順序出現在 haystack 中（跳字模糊比對）。"""
    it = iter(haystack)
    return all(ch in it for ch in needle)


def _score_saved_user_match(u: SavedUser, query: str, allow_fuzzy: bool = True) -> float:
    """
    計算名冊玩家與查詢詞的模糊比對分數（0 表示不符）：
    105: 精確 User ID
    100: 精確名稱或別稱
     90: 名稱或別稱前綴符合
     80: 名稱、別稱或 ID 包含關鍵字
     75: 空白分詞全部命中名稱＋別稱
     62: 跳字順序匹配（長度 >= 2）
     33~60: SequenceMatcher 編輯相似度（容錯錯字／漏字）
    """
    q = query.strip().lower()
    if not q:
        return 1.0
    uid_l = (u.user_id or "").lower()
    name_l = (u.name or "").lower()
    alias_l = (u.alias or "").lower()

    if q == uid_l:
        return 105.0
    if q == name_l or (alias_l and q == alias_l):
        return 100.0
    if name_l.startswith(q) or (alias_l and alias_l.startswith(q)):
        return 90.0
    if q in name_l or (alias_l and q in alias_l) or q in uid_l:
        return 80.0

    tokens = [t for t in q.split() if t]
    combined = f"{name_l} {alias_l}".strip()
    if len(tokens) > 1 and all(t in combined for t in tokens):
        return 75.0

    if not allow_fuzzy:
        return 0.0

    compact_q = "".join(tokens)
    if len(compact_q) >= 2:
        if _is_subsequence(compact_q, name_l) or (alias_l and _is_subsequence(compact_q, alias_l)):
            return 62.0

    best_ratio = 0.0
    if name_l and abs(len(name_l) - len(q)) <= max(6, len(q)):
        best_ratio = difflib.SequenceMatcher(None, q, name_l).ratio()
    if alias_l and abs(len(alias_l) - len(q)) <= max(6, len(q)):
        r_alias = difflib.SequenceMatcher(None, q, alias_l).ratio()
        if r_alias > best_ratio:
            best_ratio = r_alias
    if best_ratio >= 0.55:
        return round(best_ratio * 60.0, 2)
    return 0.0


def search_saved_users_fuzzy(
    users: list[SavedUser],
    query: str,
    limit: int = 25,
    allow_fuzzy: bool = True,
) -> list[SavedUser]:
    """對本地名冊玩家執行模糊搜尋（依分數、釘選、財富排名排序）。"""
    q = query.strip()
    if not q:
        return users[:limit]
    scored: list[tuple[float, int, int, float, SavedUser]] = []
    for u in users:
        sc = _score_saved_user_match(u, q, allow_fuzzy=allow_fuzzy)
        if sc > 0:
            scored.append(
                (
                    sc,
                    1 if u.pinned else 0,
                    -(u.rank_pos if u.rank_pos is not None else 999999),
                    float(u.updated_at or 0.0),
                    u,
                )
            )
    scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]), reverse=True)
    return [item[4] for item in scored[:limit]]


def _score_museum_company_match(company: dict, query: str) -> float:
    """
    計算博物館公司與查詢字串的模糊比對分數（0 表示不符）：
    1000: 精確 ID
     950: 精確公司名稱
     850: 公司名稱前綴符合
     700: 公司名稱包含關鍵字（或全部空白分詞皆命中公司名）
     550: 標籤／別名包含關鍵字（或全部空白分詞命中公司名＋標籤）
     400: 公司名稱跳字順序匹配（例如「春穹」→「春日野穹」）
     100~350: SequenceMatcher 編輯相似度（處理錯字／漏字）
    """
    kw = query.strip().lower()
    if not kw:
        return 1.0

    cid = str(company.get("_id") or "")
    cid_low = cid.lower()
    cname = str(company.get("companyName") or "")
    cname_low = cname.lower()
    tags_list = [str(t) for t in (company.get("tags") or []) if t]
    tags_joined = " ".join(tags_list).lower()

    if cid == query.strip() or cid_low == kw:
        return 1000.0
    if cname_low == kw:
        return 950.0
    if cname_low.startswith(kw):
        return 850.0
    if kw in cname_low or kw in cid_low:
        return 700.0

    tokens = [t for t in kw.split() if t]
    if len(tokens) > 1 and all(t in cname_low for t in tokens):
        return 700.0

    if kw in tags_joined:
        return 550.0
    combined = f"{cname_low} {tags_joined}"
    if len(tokens) > 1 and all(t in combined for t in tokens):
        return 550.0

    compact_kw = "".join(tokens)
    if len(compact_kw) >= 2 and _is_subsequence(compact_kw, cname_low):
        return 400.0

    best_ratio = difflib.SequenceMatcher(None, kw, cname_low).ratio()
    if best_ratio < 0.55 and tags_list:
        for tag in tags_list[:30]:
            for seg in str(tag).split("/"):
                seg_low = seg.strip().lower()
                if not seg_low:
                    continue
                r = difflib.SequenceMatcher(None, kw, seg_low).ratio()
                if r > best_ratio:
                    best_ratio = r
    if best_ratio >= 0.55:
        return 100.0 + best_ratio * 250.0

    return 0.0


def search_museum_companies_fuzzy(
    companies: list[dict],
    query: str,
    limit: int = 25,
) -> list[dict]:
    """依模糊比對分數（同分依總市值由高到低）回傳符合的博物館公司清單。"""
    kw = query.strip()
    if not kw:
        return sorted(companies, key=lambda c: float(c.get("totalValue") or 0), reverse=True)[:limit]

    scored: list[tuple[float, float, dict]] = []
    for c in companies:
        sc = _score_museum_company_match(c, kw)
        if sc > 0:
            scored.append((sc, float(c.get("totalValue") or 0), c))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:limit]]


def _score_museum_player_match(uid: str, name: str, kw: str, allow_fuzzy: bool = True) -> float:
    """分層計算博物館玩家名稱／ID 與查詢詞的比對分數（快速子字串優先，必要時才啟用 difflib 容錯）。"""
    q = kw.strip().lower()
    if not q:
        return 0.0
    uid_l = uid.lower()
    name_l = name.lower()
    if q == uid_l or q == name_l:
        return 100.0
    if name_l.startswith(q):
        return 90.0
    if q in name_l:
        return 80.0
    if " " in q:
        tokens = [t for t in q.split() if t]
        if len(tokens) > 1 and all(t in name_l for t in tokens):
            return 75.0
    if not allow_fuzzy:
        return 0.0
    # 長度差距過大直接略過昂貴的序列比對
    if abs(len(name_l) - len(q)) > max(6, len(q)):
        return 0.0
    it = iter(name_l)
    if all(ch in it for ch in q):
        return 62.0
    ratio = difflib.SequenceMatcher(None, q, name_l).ratio()
    if ratio >= 0.60:
        return round(ratio * 60.0, 2)
    return 0.0


def search_museum_players_fuzzy(
    user_map: dict[str, str],
    query: str,
    wealth_rows: list[dict] | None = None,
    limit: int = 25,
) -> list[tuple[str, str]]:
    """依模糊比對分數（同分依最終季報財富由高到低）回傳 [(user_id, name), ...]。"""
    wealth_map = {str(w.get("userId") or ""): float(w.get("totalWealth") or 0) for w in (wealth_rows or [])}
    kw = query.strip()
    if not kw:
        ordered: list[tuple[str, str]] = []
        seen: set[str] = set()
        for w in (wealth_rows or [])[:limit]:
            uid = str(w.get("userId") or "")
            if uid and uid not in seen:
                seen.add(uid)
                ordered.append((uid, str(w.get("name") or user_map.get(uid) or uid)))
        if len(ordered) < limit:
            for uid, uname in user_map.items():
                if uid not in seen:
                    seen.add(uid)
                    ordered.append((uid, uname))
                    if len(ordered) >= limit:
                        break
        return ordered

    scored: list[tuple[float, float, str, str]] = []
    for uid, uname in user_map.items():
        sc = _score_museum_player_match(uid, uname, kw)
        if sc > 0:
            scored.append((sc, wealth_map.get(uid, 0.0), uid, uname))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [(uid, uname) for _, _, uid, uname in scored[:limit]]
