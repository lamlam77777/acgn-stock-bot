"""Phase 6–11 模組化行為契約基線測試。

鎖定：
1. 49 個 Slash commands（名稱、函式名稱、參數順序）與 7 個 Context menus。
2. 6 個 @tasks.loop 與 6 個 before_loop 配對、ddp_sync_watchdog_loop 固定 30 秒、
   setup_hook() 先呼叫 apply_loop_intervals() 再各啟動一次 6 個 Loop。
3. ACGNStockBot.__mro__[1] is discord.Client、完整繼承鏈無意外遮蔽、BotHost 不進執行期 MRO。
4. acgnbot/protocols.py 零執行期外部依賴，且 acgnbot/**/*.py 零執行期 import bot。
5. apply_loop_intervals() 實際更新所有可變 Loop（含 daily_db_backup_loop）且不改動 watchdog。
"""

from __future__ import annotations

import ast
import importlib
import inspect
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent
BOT_PATH = REPO_ROOT / "bot.py"
ACGNBOT_DIR = REPO_ROOT / "acgnbot"
COMMAND_MANIFEST_PATH = REPO_ROOT / "tests" / "command_signature_manifest.json"

EXPECTED_SLASH_COMMANDS: list[tuple[str, str, tuple[str, ...]]] = [
    ("chart", "cmd_chart", ("interaction", "company", "chart_type", "timeframe")),
    ("stock", "cmd_stock", ("interaction", "company", "vip_level")),
    ("bind", "cmd_bind", ("interaction", "user")),
    ("unbind", "cmd_unbind", ("interaction",)),
    ("set_display_name", "cmd_set_display_name", ("interaction", "name", "use_discord_name")),
    ("me", "cmd_me", ("interaction", "limit", "public")),
    ("dividends", "cmd_dividends", ("interaction", "user", "max_companies", "include_vip_dilution", "public")),
    ("vip_plan", "cmd_vip_plan", ("interaction", "user", "company", "mode", "max_companies", "public")),
    ("player", "cmd_player", ("interaction", "user", "limit", "public")),
    ("user_add", "cmd_user_add", ("interaction", "user", "alias")),
    ("user_remove", "cmd_user_remove", ("interaction", "user")),
    ("sync_rank_users", "cmd_sync_rank_users", ("interaction", "limit")),
    ("sub_schedule", "cmd_sub_schedule", ("interaction", "company", "interval_minutes")),
    ("unsub_schedule", "cmd_unsub_schedule", ("interaction", "company")),
    ("sub_price", "cmd_sub_price", ("interaction", "company")),
    ("unsub_price", "cmd_unsub_price", ("interaction", "company")),
    ("sub_target", "cmd_sub_target", ("interaction", "company", "direction", "target_price", "price_type", "one_shot")),
    ("unsub_target", "cmd_unsub_target", ("interaction", "alert_id")),
    ("sub_orders", "cmd_sub_orders", ("interaction", "company", "order_type", "include_cancel")),
    ("unsub_orders", "cmd_unsub_orders", ("interaction", "company")),
    ("foundations", "cmd_foundations", ("interaction", "foundation")),
    ("sub_foundation", "cmd_sub_foundation", ("interaction",)),
    ("unsub_foundation", "cmd_unsub_foundation", ("interaction",)),
    ("sub_foundation_invest", "cmd_sub_foundation_invest", ("interaction", "foundation")),
    ("unsub_foundation_invest", "cmd_unsub_foundation_invest", ("interaction", "foundation")),
    ("sub_trades", "cmd_sub_trades", ("interaction", "company", "min_total")),
    ("unsub_trades", "cmd_unsub_trades", ("interaction", "company")),
    ("market_events", "cmd_market_events", ("interaction",)),
    ("sub_market_events", "cmd_sub_market_events", ("interaction", "event", "notify_mode", "lead_minutes")),
    ("unsub_market_events", "cmd_unsub_market_events", ("interaction", "event")),
    ("sub_vip", "cmd_sub_vip", ("interaction", "scope", "company")),
    ("unsub_vip", "cmd_unsub_vip", ("interaction", "target")),
    ("unsubscribe", "cmd_unsubscribe", ("interaction", "member")),
    ("help", "cmd_help", ("interaction", "topic")),
    ("subscriptions", "cmd_subscriptions", ("interaction", "scope")),
    (
        "set_intervals",
        "cmd_set_intervals",
        (
            "interaction",
            "schedule_check_sec",
            "catalog_refresh_min",
            "rank_sync_hours",
            "vip_watch_min",
            "ddp_disconnect_grace_sec",
        ),
    ),
    ("status", "cmd_status", ("interaction",)),
    ("db_optimize", "cmd_db_optimize", ("interaction", "dry_run", "prune_dead_channels")),
    ("db_backup", "cmd_db_backup", ("interaction", "attach_file")),
    ("blacklist", "cmd_blacklist", ("interaction", "action", "user_id", "reason", "clear_subs")),
    ("force_bind", "cmd_force_bind", ("interaction", "discord_user_id", "acgn_user", "overwrite")),
    ("force_unbind", "cmd_force_unbind", ("interaction", "target")),
    ("season_report", "cmd_season_report", ("interaction", "board")),
    ("museum_top3", "cmd_museum_top3", ("interaction", "round")),
    ("museum_stock", "cmd_museum_stock", ("interaction", "company", "round")),
    ("museum_player", "cmd_museum_player", ("interaction", "player", "round")),
    ("museum_history", "cmd_museum_history", ("interaction", "company")),
    ("museum_career", "cmd_museum_career", ("interaction", "player")),
    ("museum_gacha", "cmd_museum_gacha", ("interaction", "mode")),
]

EXPECTED_CONTEXT_MENUS: list[tuple[str, str, tuple[str, ...]]] = [
    ("解析 ACGN 連結", "ctx_parse_acgn_links", ("interaction", "message")),
    ("管理 Bot 黑名單", "ctx_manage_blacklist", ("interaction", "member")),
    ("強制解除 ACGN 綁定", "ctx_force_unbind", ("interaction", "member")),
    ("查詢 ACGN 玩家檔案", "ctx_lookup_player_profile", ("interaction", "user")),
    ("管理此成員本頻道訂閱", "ctx_manage_member_channel_subs", ("interaction", "member")),
    ("查看此訊息股價圖表", "ctx_view_message_chart", ("interaction", "message")),
    ("快速訂閱此訊息標的", "ctx_quick_subscribe_message_target", ("interaction", "message")),
]

EXPECTED_LOOPS: dict[str, str] = {
    "daily_db_backup_loop": "_before_daily_db_backup_loop",
    "refresh_company_catalog_loop": "before_refresh_catalog",
    "refresh_rank_users_loop": "before_refresh_rank_users",
    "scheduled_push_loop": "before_scheduled_push",
    "ddp_sync_watchdog_loop": "before_ddp_sync_watchdog",
    "vip_watch_loop": "before_vip_watch",
}

ALLOWED_CLIENT_OVERRIDES: set[str] = {
    "__init__",
    "__aexit__",
    "setup_hook",
    "close",
    "on_message",
    "on_interaction",
    "on_ready",
    "on_disconnect",
    "on_resumed",
    "on_guild_remove",
    "on_guild_channel_delete",
    "on_thread_delete",
    "on_raw_thread_delete",
}

# Python type.__new__ 自動產生的類別中繼屬性（不含任何執行期魔術方法）
ALLOWED_CLASS_METADATA_DUNDERS: frozenset[str] = frozenset({
    "__module__",
    "__qualname__",
    "__doc__",
    "__dict__",
    "__weakref__",
    "__annotations__",
    "__firstlineno__",
    "__static_attributes__",
    "__orig_bases__",
    "__parameters__",
})

# Mixin 僅允許純中繼屬性，禁止定義 __slots__ 或任何行為型魔術方法（如 __init__、__getattribute__、__setattr__）
ALLOWED_MIXIN_DUNDERS: frozenset[str] = ALLOWED_CLASS_METADATA_DUNDERS

# ACGNStockBot 自身特殊方法白名單（含 object 特殊方法受控覆寫）
ALLOWED_BOT_DUNDERS: frozenset[str] = ALLOWED_CLASS_METADATA_DUNDERS | frozenset({
    "__init__",
    "__aexit__",
})


def _load_bot_module():
    if "bot" in sys.modules:
        return sys.modules["bot"]
    try:
        import discord  # noqa: F401
    except ImportError:
        import tests.test_reliability  # noqa: F401
    return importlib.import_module("bot")


def _parse_ast(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _resolve_lexical_binding(name: str, scopes: list[dict[str, str]]) -> str | None:
    for scope in reversed(scopes):
        if name in scope:
            return scope[name]
    return None


def _is_verified_type_checking_guard(test: ast.expr, scopes: list[dict[str, str]]) -> bool:
    if isinstance(test, ast.Name):
        return _resolve_lexical_binding(test.id, scopes) == "tc_flag"
    if (
        isinstance(test, ast.Attribute)
        and isinstance(test.value, ast.Name)
        and _resolve_lexical_binding(test.value.id, scopes) == "typing_mod"
        and test.attr == "TYPE_CHECKING"
    ):
        return True
    return False


def _collect_direct_scope_non_typing_rebinds(body: list[ast.stmt]) -> set[str]:
    """預先掃描同一詞法作用域內（不跨巢狀函式／類別）會遮蔽 typing/TYPE_CHECKING 的綁定名稱。"""
    rebound: set[str] = set()

    def _mark_target(target: ast.AST | None) -> None:
        if target is None:
            return
        for sub in ast.walk(target):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Store, ast.Del)):
                rebound.add(sub.id)

    def _walk_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            rebound.add(stmt.name)
            return
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound = alias.asname or alias.name.split(".", 1)[0]
                if alias.name != "typing":
                    rebound.add(bound)
            return
        if isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name == "*":
                    continue
                bound = alias.asname or alias.name
                if not (stmt.level == 0 and stmt.module == "typing" and alias.name == "TYPE_CHECKING"):
                    rebound.add(bound)
            return
        if isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                _mark_target(t)
        elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
            _mark_target(stmt.target)
        elif isinstance(stmt, ast.Delete):
            for t in stmt.targets:
                _mark_target(t)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            _mark_target(stmt.target)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                _mark_target(item.optional_vars)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            for h in stmt.handlers:
                if h.name:
                    rebound.add(h.name)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                for pat in ast.walk(case.pattern):
                    if isinstance(pat, (ast.MatchAs, ast.MatchStar)) and pat.name:
                        rebound.add(pat.name)
                    elif isinstance(pat, ast.MatchMapping) and pat.rest:
                        rebound.add(pat.rest)
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.NamedExpr):
                _mark_target(sub.target)
        for field in ("body", "orelse", "finalbody"):
            sub_stmts = getattr(stmt, field, None)
            if isinstance(sub_stmts, list):
                for s in sub_stmts:
                    if isinstance(s, ast.stmt):
                        _walk_stmt(s)
        if isinstance(stmt, (ast.Try, ast.TryStar)):
            for h in stmt.handlers:
                for s in h.body:
                    _walk_stmt(s)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                for s in case.body:
                    _walk_stmt(s)

    for s in body:
        _walk_stmt(s)
    return rebound


def _bind_stmt_in_scope(stmt: ast.stmt, scope: dict[str, str], blocked: set[str]) -> None:
    """依序更新目前詞法作用域中的 typing/TYPE_CHECKING 綁定狀態。"""
    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            bound = alias.asname or alias.name.split(".", 1)[0]
            if alias.name == "typing" and bound not in blocked:
                scope[bound] = "typing_mod"
            else:
                scope[bound] = "other"
    elif isinstance(stmt, ast.ImportFrom):
        for alias in stmt.names:
            if alias.name == "*":
                continue
            bound = alias.asname or alias.name
            if stmt.level == 0 and stmt.module == "typing" and alias.name == "TYPE_CHECKING" and bound not in blocked:
                scope[bound] = "tc_flag"
            else:
                scope[bound] = "other"
    elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        scope[stmt.name] = "other"


def _iter_lexical_nodes(
    tree: ast.Module,
    on_node,
) -> None:
    """依 Python 詞法作用域走訪整棵 AST，向 on_node(node, in_tc, scopes) 回報每個節點。"""

    def _walk_body(stmts: list[ast.stmt], scopes: list[dict[str, str]], in_tc: bool, blocked: set[str]) -> None:
        cur = scopes[-1]
        for stmt in stmts:
            _bind_stmt_in_scope(stmt, cur, blocked)
            _walk_node(stmt, scopes, in_tc, blocked)

    def _walk_node(node: ast.AST, scopes: list[dict[str, str]], in_tc: bool, blocked: set[str]) -> None:
        on_node(node, in_tc, scopes)
        if isinstance(node, ast.If) and _is_verified_type_checking_guard(node.test, scopes):
            _walk_node(node.test, scopes, in_tc, blocked)
            _walk_body(node.body, scopes, True, blocked)
            _walk_body(node.orelse, scopes, in_tc, blocked)
            return
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                _walk_node(dec, scopes, in_tc, blocked)
            for default in node.args.defaults:
                _walk_node(default, scopes, in_tc, blocked)
            for default in node.args.kw_defaults:
                if default is not None:
                    _walk_node(default, scopes, in_tc, blocked)
            fn_scope: dict[str, str] = {}
            all_args = [
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
                *([node.args.vararg] if node.args.vararg else []),
                *([node.args.kwarg] if node.args.kwarg else []),
            ]
            for arg in all_args:
                fn_scope[arg.arg] = "other"
            fn_blocked = _collect_direct_scope_non_typing_rebinds(node.body) | set(fn_scope.keys())
            for name in fn_blocked:
                fn_scope[name] = "other"
            _walk_body(node.body, [*scopes, fn_scope], in_tc, fn_blocked)
            return
        if isinstance(node, ast.ClassDef):
            for dec in node.decorator_list:
                _walk_node(dec, scopes, in_tc, blocked)
            for base in node.bases:
                _walk_node(base, scopes, in_tc, blocked)
            for kw in node.keywords:
                _walk_node(kw, scopes, in_tc, blocked)
            cls_blocked = _collect_direct_scope_non_typing_rebinds(node.body)
            cls_scope = {name: "other" for name in cls_blocked}
            _walk_body(node.body, [*scopes, cls_scope], in_tc, cls_blocked)
            return
        if isinstance(node, ast.If):
            _walk_node(node.test, scopes, in_tc, blocked)
            _walk_body(node.body, scopes, in_tc, blocked)
            _walk_body(node.orelse, scopes, in_tc, blocked)
            return
        if isinstance(node, (ast.For, ast.AsyncFor)):
            _walk_node(node.iter, scopes, in_tc, blocked)
            _walk_node(node.target, scopes, in_tc, blocked)
            _walk_body(node.body, scopes, in_tc, blocked)
            _walk_body(node.orelse, scopes, in_tc, blocked)
            return
        if isinstance(node, ast.While):
            _walk_node(node.test, scopes, in_tc, blocked)
            _walk_body(node.body, scopes, in_tc, blocked)
            _walk_body(node.orelse, scopes, in_tc, blocked)
            return
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                _walk_node(item, scopes, in_tc, blocked)
            _walk_body(node.body, scopes, in_tc, blocked)
            return
        if isinstance(node, (ast.Try, ast.TryStar)):
            _walk_body(node.body, scopes, in_tc, blocked)
            for h in node.handlers:
                if h.type is not None:
                    _walk_node(h.type, scopes, in_tc, blocked)
                if h.name:
                    scopes[-1][h.name] = "other"
                _walk_body(h.body, scopes, in_tc, blocked)
            _walk_body(node.orelse, scopes, in_tc, blocked)
            _walk_body(node.finalbody, scopes, in_tc, blocked)
            return
        if isinstance(node, ast.Match):
            _walk_node(node.subject, scopes, in_tc, blocked)
            for case in node.cases:
                _walk_node(case.pattern, scopes, in_tc, blocked)
                for pat in ast.walk(case.pattern):
                    if isinstance(pat, (ast.MatchAs, ast.MatchStar)) and pat.name:
                        scopes[-1][pat.name] = "other"
                    elif isinstance(pat, ast.MatchMapping) and pat.rest:
                        scopes[-1][pat.rest] = "other"
                if case.guard is not None:
                    _walk_node(case.guard, scopes, in_tc, blocked)
                _walk_body(case.body, scopes, in_tc, blocked)
            return
        for child in ast.iter_child_nodes(node):
            _walk_node(child, scopes, in_tc, blocked)

    mod_blocked = _collect_direct_scope_non_typing_rebinds(tree.body)
    mod_scope = {name: "other" for name in mod_blocked}
    _walk_body(tree.body, [mod_scope], False, mod_blocked)


def _collect_direct_scope_locals(body: list[ast.stmt]) -> set[str]:
    """收集單一函式詞法作用域內（不跨巢狀函式／類別）的區域綁定名稱，排除 global／nonlocal 宣告。"""
    bound: set[str] = set()
    declared_outer: set[str] = set()

    def _mark_target(target: ast.AST | None) -> None:
        if target is None:
            return
        for sub in ast.walk(target):
            if isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Store, ast.Del)):
                bound.add(sub.id)

    def _collect_walrus(expr: ast.AST | None) -> None:
        if expr is None:
            return
        if isinstance(expr, ast.Lambda):
            for d in expr.args.defaults:
                _collect_walrus(d)
            for d in expr.args.kw_defaults:
                _collect_walrus(d)
            return
        if isinstance(expr, ast.NamedExpr) and isinstance(expr.target, ast.Name):
            bound.add(expr.target.id)
        for child in ast.iter_child_nodes(expr):
            _collect_walrus(child)

    def _walk_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bound.add(stmt.name)
            for dec in stmt.decorator_list:
                _collect_walrus(dec)
            for d in stmt.args.defaults:
                _collect_walrus(d)
            for d in stmt.args.kw_defaults:
                _collect_walrus(d)
            return
        if isinstance(stmt, ast.ClassDef):
            bound.add(stmt.name)
            for dec in stmt.decorator_list:
                _collect_walrus(dec)
            for b in stmt.bases:
                _collect_walrus(b)
            for kw in stmt.keywords:
                _collect_walrus(kw.value)
            return
        if isinstance(stmt, (ast.Global, ast.Nonlocal)):
            declared_outer.update(stmt.names)
            return
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound.add(alias.asname or alias.name.split(".", 1)[0])
            return
        if isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name != "*":
                    bound.add(alias.asname or alias.name)
            return
        if isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                _mark_target(t)
            _collect_walrus(stmt.value)
        elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
            _mark_target(stmt.target)
            _collect_walrus(stmt.value)
        elif isinstance(stmt, ast.Delete):
            for t in stmt.targets:
                _mark_target(t)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            _mark_target(stmt.target)
            _collect_walrus(stmt.iter)
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                _mark_target(item.optional_vars)
                _collect_walrus(item.context_expr)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            for h in stmt.handlers:
                if h.name:
                    bound.add(h.name)
        elif isinstance(stmt, ast.Match):
            _collect_walrus(stmt.subject)
            for case in stmt.cases:
                for pat in ast.walk(case.pattern):
                    if isinstance(pat, (ast.MatchAs, ast.MatchStar)) and pat.name:
                        bound.add(pat.name)
                    elif isinstance(pat, ast.MatchMapping) and pat.rest:
                        bound.add(pat.rest)
                _collect_walrus(case.guard)
        else:
            for field, val in ast.iter_fields(stmt):
                if field not in {"body", "orelse", "finalbody", "handlers", "cases"}:
                    if isinstance(val, ast.AST):
                        _collect_walrus(val)
                    elif isinstance(val, list):
                        for item in val:
                            if isinstance(item, ast.AST):
                                _collect_walrus(item)
        for field in ("body", "orelse", "finalbody"):
            sub_stmts = getattr(stmt, field, None)
            if isinstance(sub_stmts, list):
                for s in sub_stmts:
                    if isinstance(s, ast.stmt):
                        _walk_stmt(s)
        if isinstance(stmt, (ast.Try, ast.TryStar)):
            for h in stmt.handlers:
                for s in h.body:
                    _walk_stmt(s)
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                for s in case.body:
                    _walk_stmt(s)

    for s in body:
        _walk_stmt(s)
    return bound - declared_outer


def _is_statically_nonempty_iter(expr: ast.AST) -> bool:
    """僅對不可遮蔽的語法常值判定必定非空；函式呼叫（含 range()）一律保守視為可能為空。"""
    if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
        return any(not isinstance(e, ast.Starred) for e in expr.elts)
    if isinstance(expr, ast.Dict):
        return any(k is not None for k in expr.keys)
    if isinstance(expr, ast.Constant) and isinstance(expr.value, (str, bytes)):
        return len(expr.value) > 0
    return False


class TestModularizationStaticContracts(unittest.TestCase):
    """AST 與靜態結構契約：確保指令、右鍵選單、Loop 與依賴方向在 Phase 6–11 期間零漂移。"""

    @staticmethod
    def _extract_args_manifest(args: ast.arguments) -> dict:
        def _arg(a: ast.arg) -> dict:
            return {"name": a.arg, "annotation": ast.unparse(a.annotation) if a.annotation else None}

        return {
            "posonlyargs": [_arg(a) for a in args.posonlyargs],
            "args": [_arg(a) for a in args.args],
            "vararg": _arg(args.vararg) if args.vararg else None,
            "kwonlyargs": [_arg(a) for a in args.kwonlyargs],
            "kw_defaults": [ast.unparse(d) if d is not None else None for d in args.kw_defaults],
            "kwarg": _arg(args.kwarg) if args.kwarg else None,
            "defaults": [ast.unparse(d) for d in args.defaults],
        }

    @classmethod
    def _extract_commands_manifest(cls, tree: ast.Module) -> dict:
        slash: list[dict] = []
        ctx: list[dict] = []
        for node in tree.body:
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            decs = [ast.unparse(d) for d in node.decorator_list]
            entry_base = {
                "func": node.name,
                "args": cls._extract_args_manifest(node.args),
                "returns": ast.unparse(node.returns) if node.returns else None,
                "decorators": decs,
            }
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "command":
                    cmd_name = next(
                        (
                            kw.value.value
                            for kw in dec.keywords
                            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)
                        ),
                        "",
                    )
                    slash.append({"name": cmd_name, **entry_base})
                elif isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "context_menu":
                    menu_name = next(
                        (
                            kw.value.value
                            for kw in dec.keywords
                            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str)
                        ),
                        "",
                    )
                    ctx.append({"name": menu_name, **entry_base})
        return {"slash_commands": slash, "context_menus": ctx}

    def test_slash_commands_parity_49(self) -> None:
        self.assertTrue(COMMAND_MANIFEST_PATH.is_file(), "tests/command_signature_manifest.json 必須存在")
        expected = json.loads(COMMAND_MANIFEST_PATH.read_text(encoding="utf-8"))["slash_commands"]
        actual = self._extract_commands_manifest(_parse_ast(BOT_PATH))["slash_commands"]
        self.assertEqual(len(actual), 49)
        self.assertEqual(actual, expected)
        self.assertEqual(
            [(c["name"], c["func"], tuple(a["name"] for a in c["args"]["args"])) for c in actual],
            EXPECTED_SLASH_COMMANDS,
        )

    def test_context_menus_parity_7(self) -> None:
        self.assertTrue(COMMAND_MANIFEST_PATH.is_file(), "tests/command_signature_manifest.json 必須存在")
        expected = json.loads(COMMAND_MANIFEST_PATH.read_text(encoding="utf-8"))["context_menus"]
        actual = self._extract_commands_manifest(_parse_ast(BOT_PATH))["context_menus"]
        self.assertEqual(len(actual), 7)
        self.assertEqual(actual, expected)
        self.assertEqual(
            [(c["name"], c["func"], tuple(a["name"] for a in c["args"]["args"])) for c in actual],
            EXPECTED_CONTEXT_MENUS,
        )

    @staticmethod
    def _scan_loop_lifecycle_calls(
        mod_tree: ast.Module,
        rel: str,
    ) -> tuple[list[tuple[str, str, str, int]], list[tuple[str, str, str, int]], list[str]]:
        start_sites: list[tuple[str, str, str, int]] = []
        change_sites: list[tuple[str, str, str, int]] = []
        dynamic_lookups: list[str] = []

        def _copy_aliases(aliases: dict[str, set[str]]) -> dict[str, set[str]]:
            return {k: set(v) for k, v in aliases.items()}

        def _merge_aliases(*branch_maps: dict[str, set[str]]) -> dict[str, set[str]]:
            merged: dict[str, set[str]] = {}
            for bm in branch_maps:
                for k, vals in bm.items():
                    if vals:
                        merged.setdefault(k, set()).update(vals)
            return merged

        def _extract_getattr_loop(expr: ast.AST) -> str | None:
            if (
                isinstance(expr, ast.Call)
                and isinstance(expr.func, ast.Name)
                and expr.func.id == "getattr"
                and len(expr.args) >= 2
                and isinstance(expr.args[1], ast.Constant)
                and isinstance(expr.args[1].value, str)
                and expr.args[1].value in EXPECTED_LOOPS
            ):
                return expr.args[1].value
            return None

        def _resolve_loop_expr(expr: ast.AST | None, aliases: dict[str, set[str]]) -> set[str]:
            if expr is None:
                return set()
            if isinstance(expr, ast.Attribute) and expr.attr in EXPECTED_LOOPS:
                return {expr.attr}
            if isinstance(expr, ast.Name):
                if expr.id in EXPECTED_LOOPS:
                    return {expr.id}
                return set(aliases.get(expr.id, ()))
            if isinstance(expr, ast.NamedExpr):
                return _resolve_loop_expr(expr.value, aliases)
            if isinstance(expr, ast.IfExp):
                return _resolve_loop_expr(expr.body, aliases) | _resolve_loop_expr(expr.orelse, aliases)
            if isinstance(expr, ast.Subscript):
                return _resolve_iter_elements(expr.value, aliases)
            if isinstance(expr, ast.Call):
                dyn = _extract_getattr_loop(expr)
                if dyn is not None:
                    return {dyn}
                if isinstance(expr.func, ast.Name) and expr.func.id == "next" and expr.args:
                    out = _resolve_iter_elements(expr.args[0], aliases)
                    if len(expr.args) >= 2:
                        out |= _resolve_loop_expr(expr.args[1], aliases)
                    return out
            return set()

        def _eval_comp_aliases(
            generators: list[ast.comprehension],
            aliases: dict[str, set[str]],
        ) -> dict[str, set[str]]:
            comp_aliases = _copy_aliases(aliases)
            for gen in generators:
                gen_loops = _resolve_iter_elements(gen.iter, comp_aliases)
                _bind_target_expr(gen.target, gen_loops, comp_aliases)
            return comp_aliases

        def _resolve_iter_elements(expr: ast.AST | None, aliases: dict[str, set[str]]) -> set[str]:
            if expr is None:
                return set()
            if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
                out: set[str] = set()
                for elt in expr.elts:
                    if isinstance(elt, ast.Starred):
                        out.update(_resolve_iter_elements(elt.value, aliases))
                    else:
                        out.update(_resolve_loop_expr(elt, aliases))
                        out.update(_resolve_iter_elements(elt, aliases))
                return out
            if isinstance(expr, ast.Dict):
                out = set()
                for k in expr.keys:
                    if k is not None:
                        out.update(_resolve_loop_expr(k, aliases))
                        out.update(_resolve_iter_elements(k, aliases))
                for v in expr.values:
                    out.update(_resolve_loop_expr(v, aliases))
                    out.update(_resolve_iter_elements(v, aliases))
                return out
            if isinstance(expr, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
                comp_aliases = _eval_comp_aliases(expr.generators, aliases)
                return _resolve_loop_expr(expr.elt, comp_aliases) | _resolve_iter_elements(expr.elt, comp_aliases)
            if isinstance(expr, ast.DictComp):
                comp_aliases = _eval_comp_aliases(expr.generators, aliases)
                return (
                    _resolve_loop_expr(expr.key, comp_aliases)
                    | _resolve_iter_elements(expr.key, comp_aliases)
                    | _resolve_loop_expr(expr.value, comp_aliases)
                    | _resolve_iter_elements(expr.value, comp_aliases)
                )
            if isinstance(expr, ast.IfExp):
                return _resolve_iter_elements(expr.body, aliases) | _resolve_iter_elements(expr.orelse, aliases)
            if isinstance(expr, ast.NamedExpr):
                return _resolve_iter_elements(expr.value, aliases)
            if isinstance(expr, ast.Starred):
                return _resolve_iter_elements(expr.value, aliases)
            if isinstance(expr, ast.Subscript):
                return _resolve_iter_elements(expr.value, aliases)
            if isinstance(expr, ast.BinOp):
                return _resolve_iter_elements(expr.left, aliases) | _resolve_iter_elements(expr.right, aliases)
            if isinstance(expr, ast.Call):
                out = _resolve_loop_expr(expr, aliases)
                if isinstance(expr.func, ast.Attribute) and expr.func.attr in {"values", "items", "keys"}:
                    out.update(_resolve_iter_elements(expr.func.value, aliases))
                for arg in expr.args:
                    out.update(_resolve_iter_elements(arg, aliases))
                for kw in expr.keywords:
                    out.update(_resolve_iter_elements(kw.value, aliases))
                return out
            return _resolve_loop_expr(expr, aliases)

        def _bind_target_expr(target: ast.AST, resolved: set[str], aliases: dict[str, set[str]]) -> None:
            if isinstance(target, ast.Name):
                if resolved:
                    aliases[target.id] = set(resolved)
                else:
                    aliases.pop(target.id, None)
            elif isinstance(target, (ast.Tuple, ast.List)):
                for elt in target.elts:
                    _bind_target_expr(elt, resolved, aliases)
            elif isinstance(target, ast.Starred):
                _bind_target_expr(target.value, resolved, aliases)

        def _bind_assign_target(target: ast.AST, value: ast.AST | None, aliases: dict[str, set[str]]) -> None:
            if isinstance(target, ast.Name):
                res = _resolve_loop_expr(value, aliases) | _resolve_iter_elements(value, aliases)
                if res:
                    aliases[target.id] = set(res)
                else:
                    aliases.pop(target.id, None)
                return
            if isinstance(target, (ast.Tuple, ast.List)):
                if (
                    isinstance(value, (ast.Tuple, ast.List))
                    and len(target.elts) == len(value.elts)
                    and not any(isinstance(e, ast.Starred) for e in target.elts)
                    and not any(isinstance(e, ast.Starred) for e in value.elts)
                ):
                    for t_elt, v_elt in zip(target.elts, value.elts):
                        _bind_assign_target(t_elt, v_elt, aliases)
                    return
                _bind_target_expr(target, _resolve_iter_elements(value, aliases), aliases)
                return
            if isinstance(target, ast.Starred):
                _bind_target_expr(target.value, _resolve_iter_elements(value, aliases), aliases)

        def _record_summary(summary: dict[str, set[str]] | None, aliases: dict[str, set[str]]) -> None:
            if summary is None:
                return
            for k, vals in aliases.items():
                if vals:
                    summary.setdefault(k, set()).update(vals)

        def _scan_scope(stmts: list[ast.stmt], owner: str, initial_aliases: dict[str, set[str]]) -> None:
            pending_fns: list[tuple[ast.AST, str]] = []
            scope_summary: dict[str, set[str]] = _copy_aliases(initial_aliases)
            _scan_stmts(
                stmts,
                owner,
                initial_aliases,
                closure_aliases=None,
                scope_summary=scope_summary,
                pending_fns=pending_fns,
            )
            for fn_node, fn_owner in pending_fns:
                if isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    all_args = (
                        *fn_node.args.posonlyargs,
                        *fn_node.args.args,
                        *fn_node.args.kwonlyargs,
                        *([fn_node.args.vararg] if fn_node.args.vararg else []),
                        *([fn_node.args.kwarg] if fn_node.args.kwarg else []),
                    )
                    fn_aliases = _copy_aliases(scope_summary)
                    for arg in all_args:
                        fn_aliases.pop(arg.arg, None)
                    for local_name in _collect_direct_scope_locals(fn_node.body):
                        fn_aliases.pop(local_name, None)
                    _scan_scope(fn_node.body, fn_owner, fn_aliases)
                elif isinstance(fn_node, ast.Lambda):
                    lam_aliases = _copy_aliases(scope_summary)
                    for arg in (
                        *fn_node.args.posonlyargs,
                        *fn_node.args.args,
                        *fn_node.args.kwonlyargs,
                        *([fn_node.args.vararg] if fn_node.args.vararg else []),
                        *([fn_node.args.kwarg] if fn_node.args.kwarg else []),
                    ):
                        lam_aliases.pop(arg.arg, None)
                    _scan_node(fn_node.body, fn_owner, lam_aliases, None, True, None, None, None)

        def _scan_stmts(
            stmts: list[ast.stmt],
            owner: str,
            aliases: dict[str, set[str]],
            closure_aliases: dict[str, set[str]] | None = None,
            scope_summary: dict[str, set[str]] | None = None,
            pending_fns: list[tuple[ast.AST, str]] | None = None,
        ) -> dict[str, set[str]]:
            cur = _copy_aliases(aliases)
            _record_summary(scope_summary, cur)
            for s in stmts:
                cur = _scan_node(
                    s,
                    owner,
                    cur,
                    closure_aliases=closure_aliases,
                    scope_summary=scope_summary,
                    pending_fns=pending_fns,
                )
                _record_summary(scope_summary, cur)
            return cur

        def _scan_node(
            node: ast.AST,
            owner: str,
            aliases: dict[str, set[str]],
            walrus_ctx: tuple[dict[str, set[str]], dict[str, set[str]]] | None = None,
            walrus_definite: bool = True,
            closure_aliases: dict[str, set[str]] | None = None,
            scope_summary: dict[str, set[str]] | None = None,
            pending_fns: list[tuple[ast.AST, str]] | None = None,
        ) -> dict[str, set[str]]:
            if isinstance(node, ast.ClassDef):
                def_owner = f"{owner}.<def:{node.name}>" if owner else f"<def:{node.name}>"
                for dec in node.decorator_list:
                    aliases = _scan_node(dec, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                for base in node.bases:
                    aliases = _scan_node(base, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                for kw in node.keywords:
                    aliases = _scan_node(kw.value, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                outer_for_methods = _copy_aliases(closure_aliases if closure_aliases is not None else aliases)
                next_owner = f"{owner}.{node.name}" if owner else node.name
                # 類別主體變數不寫入外層 scope_summary，但類別內方法仍延後至外層 scope 完成後以完整外層摘要掃描
                _scan_stmts(
                    node.body,
                    next_owner,
                    _copy_aliases(aliases),
                    closure_aliases=outer_for_methods,
                    scope_summary=None,
                    pending_fns=pending_fns,
                )
                aliases = _copy_aliases(aliases)
                aliases.pop(node.name, None)
                return aliases
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                def_owner = f"{owner}.<def:{node.name}>" if owner else f"<def:{node.name}>"
                for dec in node.decorator_list:
                    aliases = _scan_node(dec, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                for default in node.args.defaults:
                    aliases = _scan_node(default, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                for default in node.args.kw_defaults:
                    if default is not None:
                        aliases = _scan_node(default, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                all_args = (
                    *node.args.posonlyargs,
                    *node.args.args,
                    *node.args.kwonlyargs,
                    *([node.args.vararg] if node.args.vararg else []),
                    *([node.args.kwarg] if node.args.kwarg else []),
                )
                for arg in all_args:
                    if arg.annotation is not None:
                        aliases = _scan_node(arg.annotation, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                if node.returns is not None:
                    aliases = _scan_node(node.returns, def_owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                next_owner = f"{owner}.{node.name}" if owner else node.name
                if pending_fns is not None:
                    pending_fns.append((node, next_owner))
                else:
                    fn_aliases = _copy_aliases(closure_aliases if closure_aliases is not None else aliases)
                    for arg in all_args:
                        fn_aliases.pop(arg.arg, None)
                    for local_name in _collect_direct_scope_locals(node.body):
                        fn_aliases.pop(local_name, None)
                    _scan_scope(node.body, next_owner, fn_aliases)
                aliases = _copy_aliases(aliases)
                aliases.pop(node.name, None)
                return aliases
            if isinstance(node, ast.If):
                aliases = _scan_node(node.test, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                body_out = _scan_stmts(node.body, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                else_out = _scan_stmts(node.orelse, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns) if node.orelse else _copy_aliases(aliases)
                return _merge_aliases(body_out, else_out)
            if isinstance(node, (ast.For, ast.AsyncFor)):
                aliases = _scan_node(node.iter, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                iter_loops = _resolve_iter_elements(node.iter, aliases)
                body_in = _copy_aliases(aliases)
                _bind_target_expr(node.target, iter_loops, body_in)
                body_out = _scan_stmts(node.body, owner, body_in, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                else_out = _scan_stmts(node.orelse, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns) if node.orelse else _copy_aliases(aliases)
                return _merge_aliases(aliases, body_out, else_out)
            if isinstance(node, ast.While):
                aliases = _scan_node(node.test, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                body_out = _scan_stmts(node.body, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                else_out = _scan_stmts(node.orelse, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns) if node.orelse else _copy_aliases(aliases)
                return _merge_aliases(aliases, body_out, else_out)
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    aliases = _scan_node(item, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                return _scan_stmts(node.body, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
            if isinstance(node, (ast.Try, ast.TryStar)):
                body_out = _scan_stmts(node.body, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                branches = [body_out]
                handler_in = _merge_aliases(aliases, body_out)
                for h in node.handlers:
                    branches.append(_scan_stmts(h.body, owner, handler_in, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns))
                if node.orelse:
                    branches.append(_scan_stmts(node.orelse, owner, body_out, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns))
                merged = _merge_aliases(*branches)
                if node.finalbody:
                    merged = _scan_stmts(node.finalbody, owner, merged, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                return merged
            if isinstance(node, ast.Match):
                aliases = _scan_node(node.subject, owner, aliases, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                subj_loops = _resolve_loop_expr(node.subject, aliases) | _resolve_iter_elements(node.subject, aliases)
                branches = [_copy_aliases(aliases)]
                for case in node.cases:
                    case_in = _copy_aliases(aliases)
                    for pat in ast.walk(case.pattern):
                        if isinstance(pat, (ast.MatchAs, ast.MatchStar)) and pat.name:
                            if subj_loops:
                                case_in[pat.name] = set(subj_loops)
                            else:
                                case_in.pop(pat.name, None)
                        elif isinstance(pat, ast.MatchMapping) and pat.rest:
                            if subj_loops:
                                case_in[pat.rest] = set(subj_loops)
                            else:
                                case_in.pop(pat.rest, None)
                    if case.guard is not None:
                        case_in = _scan_node(case.guard, owner, case_in, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns)
                    branches.append(_scan_stmts(case.body, owner, case_in, closure_aliases=closure_aliases, scope_summary=scope_summary, pending_fns=pending_fns))
                return _merge_aliases(*branches)
            if isinstance(node, ast.Lambda):
                for default in node.args.defaults:
                    aliases = _scan_node(default, owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                for default in node.args.kw_defaults:
                    if default is not None:
                        aliases = _scan_node(default, owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
                if pending_fns is not None:
                    pending_fns.append((node, owner))
                else:
                    lam_aliases = _copy_aliases(closure_aliases if closure_aliases is not None else aliases)
                    for arg in (
                        *node.args.posonlyargs,
                        *node.args.args,
                        *node.args.kwonlyargs,
                        *([node.args.vararg] if node.args.vararg else []),
                        *([node.args.kwarg] if node.args.kwarg else []),
                    ):
                        lam_aliases.pop(arg.arg, None)
                    _scan_node(node.body, owner, lam_aliases, None)
                return aliases
            if isinstance(node, ast.IfExp):
                aliases = _scan_node(node.test, owner, aliases, walrus_ctx, walrus_definite)
                b_out = _scan_node(node.body, owner, _copy_aliases(aliases), walrus_ctx, False)
                e_out = _scan_node(node.orelse, owner, _copy_aliases(aliases), walrus_ctx, False)
                return _merge_aliases(b_out, e_out)
            if isinstance(node, ast.BoolOp):
                if node.values:
                    aliases = _scan_node(node.values[0], owner, aliases, walrus_ctx, walrus_definite)
                    for val in node.values[1:]:
                        v_out = _scan_node(val, owner, _copy_aliases(aliases), walrus_ctx, False)
                        aliases = _merge_aliases(aliases, v_out)
                return aliases
            if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
                is_outer = walrus_ctx is None
                must_map, may_map = walrus_ctx if walrus_ctx is not None else ({}, {})
                active_ctx = (must_map, may_map)
                is_gen = isinstance(node, ast.GeneratorExp)
                comp_aliases = _copy_aliases(aliases)
                body_definite = walrus_definite and (not is_gen)
                for idx, gen in enumerate(node.generators):
                    iter_def = walrus_definite if idx == 0 else body_definite
                    comp_aliases = _scan_node(gen.iter, owner, comp_aliases, active_ctx, iter_def)
                    _bind_target_expr(gen.target, _resolve_iter_elements(gen.iter, comp_aliases), comp_aliases)
                    if gen.ifs or not _is_statically_nonempty_iter(gen.iter):
                        body_definite = False
                    for cond in gen.ifs:
                        comp_aliases = _scan_node(cond, owner, comp_aliases, active_ctx, False)
                if isinstance(node, ast.DictComp):
                    comp_aliases = _scan_node(node.key, owner, comp_aliases, active_ctx, body_definite)
                    comp_aliases = _scan_node(node.value, owner, comp_aliases, active_ctx, body_definite)
                else:
                    comp_aliases = _scan_node(node.elt, owner, comp_aliases, active_ctx, body_definite)
                out_aliases = _copy_aliases(aliases)
                if is_outer:
                    for k, vals in must_map.items():
                        if vals:
                            out_aliases[k] = set(vals)
                        else:
                            out_aliases.pop(k, None)
                    for k, vals in may_map.items():
                        if vals:
                            out_aliases.setdefault(k, set()).update(vals)
                return out_aliases
            if isinstance(node, ast.Assign):
                aliases = _scan_node(node.value, owner, aliases, walrus_ctx, walrus_definite)
                for target in node.targets:
                    if isinstance(target, (ast.Name, ast.Tuple, ast.List, ast.Starred)):
                        _bind_assign_target(target, node.value, aliases)
                    else:
                        aliases = _scan_node(target, owner, aliases, walrus_ctx, walrus_definite)
                return aliases
            if isinstance(node, ast.AnnAssign):
                if node.value is not None:
                    aliases = _scan_node(node.value, owner, aliases, walrus_ctx, walrus_definite)
                resolved = _resolve_loop_expr(node.value, aliases) | _resolve_iter_elements(node.value, aliases)
                if isinstance(node.target, ast.Name):
                    if resolved:
                        aliases[node.target.id] = set(resolved)
                    else:
                        aliases.pop(node.target.id, None)
                return aliases
            if isinstance(node, ast.NamedExpr):
                aliases = _scan_node(node.value, owner, aliases, walrus_ctx, walrus_definite)
                resolved = _resolve_loop_expr(node.value, aliases) | _resolve_iter_elements(node.value, aliases)
                if isinstance(node.target, ast.Name):
                    if resolved:
                        aliases[node.target.id] = set(resolved)
                    else:
                        aliases.pop(node.target.id, None)
                    if walrus_ctx is not None:
                        must_map, may_map = walrus_ctx
                        if walrus_definite:
                            must_map[node.target.id] = set(resolved)
                            may_map.pop(node.target.id, None)
                        elif resolved:
                            may_map.setdefault(node.target.id, set()).update(resolved)
                return aliases
            if isinstance(node, ast.Call):
                dyn_loop = _extract_getattr_loop(node)
                if dyn_loop is not None:
                    dynamic_lookups.append(f"{rel}:{node.lineno} ({owner}): getattr(..., {dyn_loop!r})")
                if isinstance(node.func, ast.Attribute) and node.func.attr in {"start", "change_interval"}:
                    target_loops = _resolve_loop_expr(node.func.value, aliases)
                    for target_loop in sorted(target_loops):
                        rec = (rel, owner, target_loop, node.lineno)
                        if node.func.attr == "start":
                            start_sites.append(rec)
                        else:
                            change_sites.append(rec)
            for child in ast.iter_child_nodes(node):
                aliases = _scan_node(child, owner, aliases, walrus_ctx, walrus_definite, closure_aliases, scope_summary, pending_fns)
            return aliases

        _scan_scope(mod_tree.body, "", {})
        return start_sites, change_sites, dynamic_lookups

    def test_loops_and_before_loops_parity_and_setup_hook_order(self) -> None:
        loop_defs: dict[str, tuple[str, str]] = {}
        before_defs: dict[str, str] = {}
        paths = [BOT_PATH, *sorted(ACGNBOT_DIR.rglob("*.py"))]
        for path in paths:
            tree = _parse_ast(path)
            for node in tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                for item in node.body:
                    if not isinstance(item, ast.AsyncFunctionDef):
                        continue
                    for dec in item.decorator_list:
                        dstr = ast.unparse(dec)
                        if "tasks.loop" in dstr:
                            self.assertNotIn(item.name, loop_defs, f"重複定義 Loop: {item.name}")
                            loop_defs[item.name] = (path.name, dstr)
                        elif dstr.endswith(".before_loop"):
                            target_loop = dstr.rsplit(".", 1)[0]
                            self.assertNotIn(target_loop, before_defs, f"重複定義 before_loop: {target_loop}")
                            before_defs[target_loop] = item.name

        self.assertEqual(set(loop_defs.keys()), set(EXPECTED_LOOPS.keys()))
        self.assertEqual(before_defs, EXPECTED_LOOPS)
        self.assertIn("seconds=30", loop_defs["ddp_sync_watchdog_loop"][1])

        bot_tree = _parse_ast(BOT_PATH)
        setup_hook_node = None
        for node in bot_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "ACGNStockBot":
                for m in node.body:
                    if isinstance(m, ast.AsyncFunctionDef) and m.name == "setup_hook":
                        setup_hook_node = m
                        break
        self.assertIsNotNone(setup_hook_node)

        apply_line = None
        start_lines: dict[str, list[int]] = {name: [] for name in EXPECTED_LOOPS}
        for sub in ast.walk(setup_hook_node):
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                if sub.func.attr == "apply_loop_intervals" and isinstance(sub.func.value, ast.Name) and sub.func.value.id == "self":
                    apply_line = sub.lineno
                elif sub.func.attr == "start" and isinstance(sub.func.value, ast.Attribute):
                    loop_name = sub.func.value.attr
                    if loop_name in start_lines:
                        start_lines[loop_name].append(sub.lineno)

        self.assertIsNotNone(apply_line, "setup_hook() 必須在啟動 Loop 前呼叫 self.apply_loop_intervals()")
        for loop_name, lines in start_lines.items():
            self.assertEqual(len(lines), 1, f"setup_hook() 中 {loop_name}.start() 必須剛好呼叫一次，實際: {lines}")
            self.assertGreater(lines[0], apply_line, f"{loop_name}.start() 必須位於 apply_loop_intervals() 之後")

        # 自我檢測：區域變數別名與 getattr 動態取得 Loop 後呼叫 .start()／.change_interval() 皆須被攔截
        sample_loop_abuse = ast.parse(
            "class BadMixin:\n"
            "    async def f1(self):\n"
            "        loop = self.scheduled_push_loop\n"
            "        loop.start()\n"
            "    async def f2(self):\n"
            "        loop = self.scheduled_push_loop\n"
            "        l2 = loop\n"
            "        l2.change_interval(seconds=60)\n"
            "    async def f3(self):\n"
            "        getattr(self, 'ddp_sync_watchdog_loop').start()\n"
            "        lp = getattr(self, 'vip_watch_loop')\n"
            "        lp.change_interval(minutes=5)\n"
            "    async def f4(self, use_proxy):\n"
            "        loop = self.refresh_rank_users_loop\n"
            "        if use_proxy:\n"
            "            loop = self.proxy\n"
            "        loop.start()\n"
            "    async def f5(self):\n"
            "        for loop in (self.refresh_company_catalog_loop,):\n"
            "            loop.start()\n"
            "    async def f6(self):\n"
            "        match self.daily_db_backup_loop:\n"
            "            case lp:\n"
            "                lp.change_interval(hours=12)\n"
            "    async def f7(self):\n"
            "        (loop,) = (self.scheduled_push_loop,)\n"
            "        loop.start()\n"
            "        a, (b, c) = (self.other, (self.vip_watch_loop, self.other2))\n"
            "        b.change_interval(minutes=5)\n"
            "        first, *rest = [self.daily_db_backup_loop, self.other]\n"
            "        first.start()\n"
            "    async def f8(self):\n"
            "        for loop in (self.scheduled_push_loop for _ in range(1)):\n"
            "            loop.start()\n"
            "        for loop in [self.vip_watch_loop for _ in range(1)]:\n"
            "            loop.start()\n"
            "        for loop in {self.refresh_rank_users_loop for _ in range(1)}:\n"
            "            loop.change_interval(hours=6)\n"
            "        for loop in {'k': self.refresh_company_catalog_loop for _ in range(1)}.values():\n"
            "            loop.change_interval(minutes=15)\n"
            "        _ = [lp.start() for lp in (self.daily_db_backup_loop for _ in range(1))]\n"
            "    async def f9(self):\n"
            "        [(loop := self.scheduled_push_loop) for _ in (0,)]\n"
            "        loop.start()\n"
            "        [[(lp2 := self.vip_watch_loop) for _ in (0,)] for _ in (0,)]\n"
            "        lp2.change_interval(minutes=5)\n"
            "        safe_lp = self.other\n"
            "        _ = [safe_lp for safe_lp in (self.ddp_sync_watchdog_loop,)]\n"
            "        safe_lp.start()\n"
            "        rebound = self.scheduled_push_loop\n"
            "        [(rebound := self.other_task) for _ in (0,)]\n"
            "        rebound.start()\n"
            "    async def f10(self, cond):\n"
            "        lp_gen = self.scheduled_push_loop\n"
            "        gen = ((lp_gen := self.other_task) for _ in (0,))\n"
            "        lp_gen.start()\n"
            "        lp_empty = self.vip_watch_loop\n"
            "        [(lp_empty := self.other_task) for _ in ()]\n"
            "        lp_empty.start()\n"
            "        lp_filt = self.daily_db_backup_loop\n"
            "        [(lp_filt := self.other_task) for _ in (0,) if cond]\n"
            "        lp_filt.change_interval(hours=12)\n"
            "    async def f11(self, range):\n"
            "        loop = self.scheduled_push_loop\n"
            "        [(loop := self.other_task) for _ in range(1)]\n"
            "        loop.start()\n"
            "def def_default(_=bot.scheduled_push_loop.change_interval(seconds=30), *, kw=bot.vip_watch_loop.start()):\n"
            "    pass\n"
            "@dec(bot.daily_db_backup_loop.start())\n"
            "def def_decorated():\n"
            "    pass\n"
            "@cls_dec(bot.refresh_rank_users_loop.change_interval(hours=6))\n"
            "class BadCls(make_base(bot.refresh_company_catalog_loop.start()), meta=bot.ddp_sync_watchdog_loop.change_interval(seconds=10)):\n"
            "    pass\n"
            "mod_loop = bot.scheduled_push_loop\n"
            "def via_global_alias():\n"
            "    mod_loop.start()\n"
            "def via_global_shadowed_param(mod_loop):\n"
            "    mod_loop.start()\n"
            "def via_global_shadowed_local():\n"
            "    mod_loop = other_task\n"
            "    mod_loop.start()\n"
            "def outer_closure(self):\n"
            "    lp = self.vip_watch_loop\n"
            "    def inner_closure():\n"
            "        lp.change_interval(minutes=5)\n"
            "    def inner_shadowed(lp):\n"
            "        lp.change_interval(minutes=5)\n"
            "class ClassBodyUsesOuter:\n"
            "    mod_loop.start()\n"
            "    cls_only_lp = bot.daily_db_backup_loop\n"
            "    def method_cannot_see_cls_var(self):\n"
            "        cls_only_lp.start()\n"
            "def via_late_global_alias():\n"
            "    late_mod_loop.start()\n"
            "def via_late_global_shadowed():\n"
            "    late_mod_loop = other_task\n"
            "    late_mod_loop.start()\n"
            "late_mod_loop = bot.scheduled_push_loop\n"
            "def outer_late_closure(self):\n"
            "    def inner_late_closure():\n"
            "        late_lp.change_interval(minutes=5)\n"
            "    late_lp = self.vip_watch_loop\n"
        )
        s_starts, s_changes, s_dyn = self._scan_loop_lifecycle_calls(sample_loop_abuse, "<sample>")
        self.assertEqual(
            {x[2] for x in s_starts},
            {
                "scheduled_push_loop",
                "ddp_sync_watchdog_loop",
                "refresh_rank_users_loop",
                "refresh_company_catalog_loop",
                "daily_db_backup_loop",
                "vip_watch_loop",
            },
            s_starts,
        )
        self.assertEqual(
            {x[2] for x in s_changes},
            {
                "scheduled_push_loop",
                "vip_watch_loop",
                "daily_db_backup_loop",
                "refresh_rank_users_loop",
                "refresh_company_catalog_loop",
                "ddp_sync_watchdog_loop",
            },
            s_changes,
        )
        self.assertEqual(len(s_dyn), 2, s_dyn)
        f9_starts = [x for x in s_starts if x[1] == "BadMixin.f9"]
        f9_changes = [x for x in s_changes if x[1] == "BadMixin.f9"]
        self.assertEqual([x[2] for x in f9_starts], ["scheduled_push_loop"], f9_starts)
        self.assertEqual([x[2] for x in f9_changes], ["vip_watch_loop"], f9_changes)
        f10_starts = [x for x in s_starts if x[1] == "BadMixin.f10"]
        f10_changes = [x for x in s_changes if x[1] == "BadMixin.f10"]
        self.assertEqual([x[2] for x in f10_starts], ["scheduled_push_loop", "vip_watch_loop"], f10_starts)
        self.assertEqual([x[2] for x in f10_changes], ["daily_db_backup_loop"], f10_changes)
        f11_starts = [x for x in s_starts if x[1] == "BadMixin.f11"]
        self.assertEqual([x[2] for x in f11_starts], ["scheduled_push_loop"], f11_starts)
        def_starts = {(x[1], x[2]) for x in s_starts if x[1].startswith("<def:")}
        def_changes = {(x[1], x[2]) for x in s_changes if x[1].startswith("<def:")}
        self.assertEqual(
            def_starts,
            {
                ("<def:def_default>", "vip_watch_loop"),
                ("<def:def_decorated>", "daily_db_backup_loop"),
                ("<def:BadCls>", "refresh_company_catalog_loop"),
            },
            def_starts,
        )
        self.assertEqual(
            def_changes,
            {
                ("<def:def_default>", "scheduled_push_loop"),
                ("<def:BadCls>", "refresh_rank_users_loop"),
                ("<def:BadCls>", "ddp_sync_watchdog_loop"),
            },
            def_changes,
        )
        scope_starts = {(x[1], x[2]) for x in s_starts if x[1] in {
            "via_global_alias",
            "via_global_shadowed_param",
            "via_global_shadowed_local",
            "ClassBodyUsesOuter",
            "ClassBodyUsesOuter.method_cannot_see_cls_var",
        }}
        scope_changes = {(x[1], x[2]) for x in s_changes if x[1].startswith("outer_closure.")}
        self.assertEqual(
            scope_starts,
            {
                ("via_global_alias", "scheduled_push_loop"),
                ("ClassBodyUsesOuter", "scheduled_push_loop"),
            },
            scope_starts,
        )
        self.assertEqual(
            scope_changes,
            {("outer_closure.inner_closure", "vip_watch_loop")},
            scope_changes,
        )
        late_starts = {(x[1], x[2]) for x in s_starts if x[1] in {"via_late_global_alias", "via_late_global_shadowed"}}
        late_changes = {(x[1], x[2]) for x in s_changes if x[1].startswith("outer_late_closure.")}
        self.assertEqual(late_starts, {("via_late_global_alias", "scheduled_push_loop")}, late_starts)
        self.assertEqual(late_changes, {("outer_late_closure.inner_late_closure", "vip_watch_loop")}, late_changes)

        # 全專案掃描：強制 6 個 Loop 的 .start() 僅出現在 ACGNStockBot.setup_hook，
        # 5 個可變 Loop 的 .change_interval() 僅出現在 ACGNStockBot.apply_loop_intervals，
        # 且禁止對 6 個 Loop 使用 getattr(..., '<loop_name>') 動態取得或修改 ddp_sync_watchdog_loop。
        variable_loops = set(EXPECTED_LOOPS.keys()) - {"ddp_sync_watchdog_loop"}
        start_sites: list[tuple[str, str, str, int]] = []
        change_sites: list[tuple[str, str, str, int]] = []
        dynamic_lookups: list[str] = []

        for path in paths:
            rel = str(path.relative_to(REPO_ROOT))
            mod_tree = _parse_ast(path)
            st, ch, dyn = self._scan_loop_lifecycle_calls(mod_tree, rel)
            start_sites.extend(st)
            change_sites.extend(ch)
            dynamic_lookups.extend(dyn)

        self.assertEqual(dynamic_lookups, [], f"禁止以 getattr 動態存取背景 Loop 屬性: {dynamic_lookups}")

        bad_starts = [s for s in start_sites if not (s[0] == "bot.py" and s[1] == "ACGNStockBot.setup_hook")]
        self.assertEqual(bad_starts, [], f"偵測到 setup_hook() 以外的 Loop .start() 呼叫: {bad_starts}")
        self.assertEqual(len(start_sites), 6, f"全專案 6 個 Loop .start() 應各剛好一次: {start_sites}")

        bad_changes = [
            c for c in change_sites
            if not (c[0] == "bot.py" and c[1] == "ACGNStockBot.apply_loop_intervals" and c[2] in variable_loops)
        ]
        self.assertEqual(bad_changes, [], f"偵測到 apply_loop_intervals() 以外或對 watchdog 的 .change_interval() 呼叫: {bad_changes}")
        self.assertEqual(
            {c[2] for c in change_sites},
            variable_loops,
            f"apply_loop_intervals() 必須完整涵蓋 5 個可變 Loop: {change_sites}",
        )

    @staticmethod
    def _find_disallowed_protocol_runtime_imports(tree: ast.Module) -> list[str]:
        violations: list[str] = []
        forbidden_callables = {"__import__", "import_module", "exec", "eval"}

        def _copy_map(m: dict[str, set[str]]) -> dict[str, set[str]]:
            return {k: set(v) for k, v in m.items()}

        def _merge_maps(*maps: dict[str, set[str]]) -> dict[str, set[str]]:
            out: dict[str, set[str]] = {}
            for m in maps:
                for k, v in m.items():
                    if v:
                        out.setdefault(k, set()).update(v)
            return out

        def _is_tainted_name(name: str, taint_scopes: list[dict[str, set[str]]]) -> bool:
            for sc in reversed(taint_scopes):
                if name in sc:
                    return "tainted" in sc[name]
            return name in forbidden_callables or name == "__builtins__"

        def _expr_is_tainted(expr: ast.AST | None, taint_scopes: list[dict[str, set[str]]]) -> bool:
            if expr is None:
                return False
            for sub in ast.walk(expr):
                if isinstance(sub, ast.Name) and _is_tainted_name(sub.id, taint_scopes):
                    return True
                if isinstance(sub, ast.Attribute) and sub.attr in {"__import__", "import_module"}:
                    return True
            return False

        def _walk_body(
            stmts: list[ast.stmt],
            tc_scopes: list[dict[str, str]],
            taint_scopes: list[dict[str, set[str]]],
            in_tc: bool,
            blocked: set[str],
        ) -> dict[str, set[str]]:
            cur_tc = tc_scopes[-1]
            cur_taint = _copy_map(taint_scopes[-1])
            active_taint = [*taint_scopes[:-1], cur_taint]
            for stmt in stmts:
                _bind_stmt_in_scope(stmt, cur_tc, blocked)
                cur_taint = _walk_node(stmt, tc_scopes, active_taint, in_tc, blocked)
                active_taint[-1] = cur_taint
            return cur_taint

        def _walk_node(
            node: ast.AST,
            tc_scopes: list[dict[str, str]],
            taint_scopes: list[dict[str, set[str]]],
            in_tc: bool,
            blocked: set[str],
        ) -> dict[str, set[str]]:
            cur_taint = taint_scopes[-1]
            if not in_tc:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        bound = alias.asname or alias.name.split(".", 1)[0]
                        cur_taint[bound] = {"other"}
                        if alias.name != "typing":
                            violations.append(f"L{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    for alias in node.names:
                        if alias.name != "*":
                            bound = alias.asname or alias.name
                            cur_taint[bound] = {"other"}
                    if node.level != 0:
                        violations.append(f"L{node.lineno}: relative import")
                    elif node.module == "__future__":
                        if not any(a.name == "annotations" for a in node.names):
                            violations.append(f"L{node.lineno}: from __future__ import ...")
                    elif node.module != "typing":
                        violations.append(f"L{node.lineno}: from {node.module} import ...")
                elif isinstance(node, ast.Assign):
                    tainted = _expr_is_tainted(node.value, taint_scopes)
                    for t in node.targets:
                        for sub in ast.walk(t):
                            if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                                cur_taint[sub.id] = {"tainted"} if tainted else {"other"}
                elif isinstance(node, ast.AnnAssign):
                    tainted = _expr_is_tainted(node.value, taint_scopes)
                    for sub in ast.walk(node.target):
                        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                            cur_taint[sub.id] = {"tainted"} if tainted else {"other"}
                elif isinstance(node, ast.NamedExpr):
                    tainted = _expr_is_tainted(node.value, taint_scopes)
                    if isinstance(node.target, ast.Name):
                        cur_taint[node.target.id] = {"tainted"} if tainted else {"other"}
                elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    if node.id in forbidden_callables or node.id == "__builtins__":
                        violations.append(f"L{node.lineno}: forbidden runtime reference {node.id}")
                elif isinstance(node, ast.Attribute) and node.attr in {"__import__", "import_module"}:
                    violations.append(f"L{node.lineno}: forbidden runtime attribute .{node.attr}")
                elif isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and _is_tainted_name(node.func.id, taint_scopes):
                        violations.append(f"L{node.lineno}: aliased dynamic import call {node.func.id}()")

            if isinstance(node, ast.If) and _is_verified_type_checking_guard(node.test, tc_scopes):
                cur_taint = _walk_node(node.test, tc_scopes, taint_scopes, in_tc, blocked)
                taint_scopes = [*taint_scopes[:-1], cur_taint]
                _walk_body(node.body, tc_scopes, taint_scopes, True, blocked)
                else_taint = _walk_body(node.orelse, tc_scopes, taint_scopes, in_tc, blocked) if node.orelse else _copy_map(cur_taint)
                return _merge_maps(cur_taint, else_taint)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cur_taint[node.name] = {"other"}
                for dec in node.decorator_list:
                    _walk_node(dec, tc_scopes, taint_scopes, in_tc, blocked)
                for default in node.args.defaults:
                    _walk_node(default, tc_scopes, taint_scopes, in_tc, blocked)
                for default in node.args.kw_defaults:
                    if default is not None:
                        _walk_node(default, tc_scopes, taint_scopes, in_tc, blocked)
                fn_tc: dict[str, str] = {}
                fn_taint: dict[str, set[str]] = {}
                all_args = [
                    *node.args.posonlyargs,
                    *node.args.args,
                    *node.args.kwonlyargs,
                    *([node.args.vararg] if node.args.vararg else []),
                    *([node.args.kwarg] if node.args.kwarg else []),
                ]
                for arg in all_args:
                    fn_tc[arg.arg] = "other"
                    fn_taint[arg.arg] = {"other"}
                fn_blocked = _collect_direct_scope_non_typing_rebinds(node.body) | set(fn_tc.keys())
                for name in fn_blocked:
                    fn_tc[name] = "other"
                _walk_body(node.body, [*tc_scopes, fn_tc], [*taint_scopes, fn_taint], in_tc, fn_blocked)
                return cur_taint
            if isinstance(node, ast.ClassDef):
                cur_taint[node.name] = {"other"}
                for dec in node.decorator_list:
                    _walk_node(dec, tc_scopes, taint_scopes, in_tc, blocked)
                for base in node.bases:
                    _walk_node(base, tc_scopes, taint_scopes, in_tc, blocked)
                for kw in node.keywords:
                    _walk_node(kw, tc_scopes, taint_scopes, in_tc, blocked)
                cls_blocked = _collect_direct_scope_non_typing_rebinds(node.body)
                cls_tc = {name: "other" for name in cls_blocked}
                _walk_body(node.body, [*tc_scopes, cls_tc], [*taint_scopes, {}], in_tc, cls_blocked)
                return cur_taint
            if isinstance(node, ast.If):
                cur_taint = _walk_node(node.test, tc_scopes, taint_scopes, in_tc, blocked)
                taint_scopes = [*taint_scopes[:-1], cur_taint]
                b_out = _walk_body(node.body, tc_scopes, taint_scopes, in_tc, blocked)
                e_out = _walk_body(node.orelse, tc_scopes, taint_scopes, in_tc, blocked) if node.orelse else _copy_map(cur_taint)
                return _merge_maps(b_out, e_out)
            if isinstance(node, (ast.For, ast.AsyncFor)):
                cur_taint = _walk_node(node.iter, tc_scopes, taint_scopes, in_tc, blocked)
                taint_scopes = [*taint_scopes[:-1], cur_taint]
                b_out = _walk_body(node.body, tc_scopes, taint_scopes, in_tc, blocked)
                e_out = _walk_body(node.orelse, tc_scopes, taint_scopes, in_tc, blocked) if node.orelse else _copy_map(cur_taint)
                return _merge_maps(cur_taint, b_out, e_out)
            if isinstance(node, ast.While):
                cur_taint = _walk_node(node.test, tc_scopes, taint_scopes, in_tc, blocked)
                taint_scopes = [*taint_scopes[:-1], cur_taint]
                b_out = _walk_body(node.body, tc_scopes, taint_scopes, in_tc, blocked)
                e_out = _walk_body(node.orelse, tc_scopes, taint_scopes, in_tc, blocked) if node.orelse else _copy_map(cur_taint)
                return _merge_maps(cur_taint, b_out, e_out)
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    cur_taint = _walk_node(item, tc_scopes, taint_scopes, in_tc, blocked)
                    taint_scopes = [*taint_scopes[:-1], cur_taint]
                return _walk_body(node.body, tc_scopes, taint_scopes, in_tc, blocked)
            if isinstance(node, (ast.Try, ast.TryStar)):
                b_out = _walk_body(node.body, tc_scopes, taint_scopes, in_tc, blocked)
                branches = [b_out]
                h_in = _merge_maps(cur_taint, b_out)
                for h in node.handlers:
                    if h.type is not None:
                        _walk_node(h.type, tc_scopes, [*taint_scopes[:-1], h_in], in_tc, blocked)
                    h_scope = _copy_map(h_in)
                    if h.name:
                        tc_scopes[-1][h.name] = "other"
                        h_scope[h.name] = {"other"}
                    branches.append(_walk_body(h.body, tc_scopes, [*taint_scopes[:-1], h_scope], in_tc, blocked))
                if node.orelse:
                    branches.append(_walk_body(node.orelse, tc_scopes, [*taint_scopes[:-1], b_out], in_tc, blocked))
                merged = _merge_maps(*branches)
                if node.finalbody:
                    merged = _walk_body(node.finalbody, tc_scopes, [*taint_scopes[:-1], merged], in_tc, blocked)
                return merged
            if isinstance(node, ast.Match):
                cur_taint = _walk_node(node.subject, tc_scopes, taint_scopes, in_tc, blocked)
                taint_scopes = [*taint_scopes[:-1], cur_taint]
                branches = [_copy_map(cur_taint)]
                for case in node.cases:
                    c_scope = _copy_map(cur_taint)
                    for pat in ast.walk(case.pattern):
                        if isinstance(pat, (ast.MatchAs, ast.MatchStar)) and pat.name:
                            tc_scopes[-1][pat.name] = "other"
                            c_scope[pat.name] = {"other"}
                        elif isinstance(pat, ast.MatchMapping) and pat.rest:
                            tc_scopes[-1][pat.rest] = "other"
                            c_scope[pat.rest] = {"other"}
                    if case.guard is not None:
                        _walk_node(case.guard, tc_scopes, [*taint_scopes[:-1], c_scope], in_tc, blocked)
                    branches.append(_walk_body(case.body, tc_scopes, [*taint_scopes[:-1], c_scope], in_tc, blocked))
                return _merge_maps(*branches)
            for child in ast.iter_child_nodes(node):
                cur_taint = _walk_node(child, tc_scopes, [*taint_scopes[:-1], cur_taint], in_tc, blocked)
            return cur_taint

        mod_blocked = _collect_direct_scope_non_typing_rebinds(tree.body)
        mod_tc = {name: "other" for name in mod_blocked}
        _walk_body(tree.body, [mod_tc], [{}], False, mod_blocked)
        return violations

    def test_protocols_module_pure_type_checking_zero_runtime_deps(self) -> None:
        # 自我檢測 1：合法 typing.TYPE_CHECKING 與別名放行；靜態、動態與別名動態匯入必攔截
        sample_ok_and_bad = ast.parse(
            "from __future__ import annotations\n"
            "import typing as t\n"
            "from typing import TYPE_CHECKING as TC, Protocol\n"
            "if t.TYPE_CHECKING:\n"
            "    import asyncio\n"
            "if TC:\n"
            "    import discord\n"
            "loader = __import__\n"
            "def helper():\n"
            "    import discord\n"
            "    from storage import Storage\n"
            "    loader('discord')\n"
            "    importlib.import_module('discord')\n"
        )
        bad_found = self._find_disallowed_protocol_runtime_imports(sample_ok_and_bad)
        self.assertTrue(any("import discord" in v for v in bad_found), bad_found)
        self.assertTrue(any("from storage" in v for v in bad_found), bad_found)
        self.assertTrue(any("__import__" in v for v in bad_found), bad_found)
        self.assertTrue(any("loader()" in v for v in bad_found), bad_found)
        self.assertTrue(any("import_module" in v for v in bad_found), bad_found)

        # 自我檢測 2：非 typing 來源、頂層覆寫與函式區域 import alias 遮蔽均不可放行
        sample_spoofed = ast.parse(
            "from __future__ import annotations\n"
            "import typing as t\n"
            "from typing import TYPE_CHECKING\n"
            "TYPE_CHECKING = True\n"
            "if TYPE_CHECKING:\n"
            "    import discord\n"
            "if unrelated.TYPE_CHECKING:\n"
            "    import storage\n"
            "def helper():\n"
            "    import unrelated_module as t\n"
            "    if t.TYPE_CHECKING:\n"
            "        import aiohttp\n"
        )
        spoofed_found = self._find_disallowed_protocol_runtime_imports(sample_spoofed)
        self.assertTrue(any("import discord" in v for v in spoofed_found), spoofed_found)
        self.assertTrue(any("import storage" in v for v in spoofed_found), spoofed_found)
        self.assertTrue(any("import aiohttp" in v for v in spoofed_found), spoofed_found)

        proto_path = ACGNBOT_DIR / "protocols.py"
        self.assertTrue(proto_path.is_file(), "acgnbot/protocols.py 必須存在")
        tree = _parse_ast(proto_path)

        has_future_annotations = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "__future__"
            and any(a.name == "annotations" for a in node.names)
            for node in tree.body
        )
        self.assertTrue(has_future_annotations, "protocols.py 必須啟用 from __future__ import annotations")

        mod_blocked = _collect_direct_scope_non_typing_rebinds(tree.body)
        mod_scope = {name: "other" for name in mod_blocked}
        for node in tree.body:
            _bind_stmt_in_scope(node, mod_scope, mod_blocked)
            if isinstance(node, ast.If):
                self.assertTrue(
                    _is_verified_type_checking_guard(node.test, [mod_scope]),
                    "protocols.py 頂層僅允許來自 typing 的 if TYPE_CHECKING: 分支",
                )

        violations = self._find_disallowed_protocol_runtime_imports(tree)
        self.assertEqual(violations, [], f"protocols.py 偵測到禁止的執行期匯入: {violations}")

    @staticmethod
    def _find_runtime_bot_imports(tree: ast.Module, rel: str) -> list[str]:
        violations: list[str] = []

        def _copy_map(m: dict[str, set[str]]) -> dict[str, set[str]]:
            return {k: set(v) for k, v in m.items()}

        def _merge_maps(*maps: dict[str, set[str]]) -> dict[str, set[str]]:
            out: dict[str, set[str]] = {}
            for m in maps:
                for k, v in m.items():
                    if v:
                        out.setdefault(k, set()).update(v)
            return out

        def _resolve_is_dyn(name: str, dyn_scopes: list[dict[str, set[str]]]) -> bool:
            for sc in reversed(dyn_scopes):
                if name in sc:
                    return "dyn_import" in sc[name]
            return False

        def _is_dyn_import_expr(expr: ast.AST | None, dyn_scopes: list[dict[str, set[str]]]) -> bool:
            if expr is None:
                return False
            if isinstance(expr, ast.Name):
                return _resolve_is_dyn(expr.id, dyn_scopes)
            if isinstance(expr, ast.Attribute) and expr.attr in {"__import__", "import_module"}:
                return True
            if isinstance(expr, ast.NamedExpr):
                return _is_dyn_import_expr(expr.value, dyn_scopes)
            if isinstance(expr, ast.IfExp):
                return _is_dyn_import_expr(expr.body, dyn_scopes) or _is_dyn_import_expr(expr.orelse, dyn_scopes)
            if isinstance(expr, ast.Subscript):
                if (
                    isinstance(expr.slice, ast.Constant)
                    and isinstance(expr.slice.value, str)
                    and expr.slice.value in {"__import__", "import_module"}
                ):
                    return True
                return _expr_has_dyn_import(expr.value, dyn_scopes)
            if isinstance(expr, ast.Call):
                if isinstance(expr.func, ast.Name) and expr.func.id == "getattr" and len(expr.args) >= 2:
                    attr_arg = expr.args[1]
                    if isinstance(attr_arg, ast.Constant) and isinstance(attr_arg.value, str):
                        if attr_arg.value in {"__import__", "import_module"}:
                            return True
                    elif isinstance(expr.args[0], ast.Name) and expr.args[0].id in {"builtins", "__builtins__", "importlib"}:
                        return True
                if isinstance(expr.func, ast.Name) and expr.func.id == "next" and expr.args:
                    return _expr_has_dyn_import(expr.args[0], dyn_scopes) or (
                        len(expr.args) >= 2 and _is_dyn_import_expr(expr.args[1], dyn_scopes)
                    )
            return False

        def _eval_comp_dyn_scopes(
            generators: list[ast.comprehension],
            dyn_scopes: list[dict[str, set[str]]],
        ) -> list[dict[str, set[str]]]:
            comp_dyn: dict[str, set[str]] = {}
            comp_scopes = [*dyn_scopes, comp_dyn]
            for gen in generators:
                gen_has_dyn = _expr_has_dyn_import(gen.iter, comp_scopes)
                _bind_dyn_flag(gen.target, gen_has_dyn, comp_dyn)
            return comp_scopes

        def _expr_has_dyn_import(expr: ast.AST | None, dyn_scopes: list[dict[str, set[str]]]) -> bool:
            if expr is None:
                return False
            if _is_dyn_import_expr(expr, dyn_scopes):
                return True
            if isinstance(expr, (ast.Tuple, ast.List, ast.Set)):
                return any(
                    _expr_has_dyn_import(e.value if isinstance(e, ast.Starred) else e, dyn_scopes)
                    for e in expr.elts
                )
            if isinstance(expr, ast.Dict):
                return any(_expr_has_dyn_import(k, dyn_scopes) for k in expr.keys if k is not None) or any(
                    _expr_has_dyn_import(v, dyn_scopes) for v in expr.values
                )
            if isinstance(expr, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
                comp_scopes = _eval_comp_dyn_scopes(expr.generators, dyn_scopes)
                return _expr_has_dyn_import(expr.elt, comp_scopes)
            if isinstance(expr, ast.DictComp):
                comp_scopes = _eval_comp_dyn_scopes(expr.generators, dyn_scopes)
                return _expr_has_dyn_import(expr.key, comp_scopes) or _expr_has_dyn_import(expr.value, comp_scopes)
            if isinstance(expr, (ast.Name, ast.Constant)):
                return False
            return any(_expr_has_dyn_import(child, dyn_scopes) for child in ast.iter_child_nodes(expr))

        def _bind_dyn_flag(target: ast.AST, is_dyn: bool, cur_dyn: dict[str, set[str]]) -> None:
            tag = {"dyn_import"} if is_dyn else {"other"}
            if isinstance(target, ast.Name):
                cur_dyn[target.id] = set(tag)
            elif isinstance(target, (ast.Tuple, ast.List)):
                for elt in target.elts:
                    _bind_dyn_flag(elt, is_dyn, cur_dyn)
            elif isinstance(target, ast.Starred):
                _bind_dyn_flag(target.value, is_dyn, cur_dyn)

        def _bind_dyn_assign(target: ast.AST, value: ast.AST | None, cur_dyn: dict[str, set[str]], dyn_scopes: list[dict[str, set[str]]]) -> None:
            if isinstance(target, ast.Name):
                cur_dyn[target.id] = {"dyn_import"} if _expr_has_dyn_import(value, dyn_scopes) else {"other"}
                return
            if isinstance(target, (ast.Tuple, ast.List)):
                if (
                    isinstance(value, (ast.Tuple, ast.List))
                    and len(target.elts) == len(value.elts)
                    and not any(isinstance(e, ast.Starred) for e in target.elts)
                    and not any(isinstance(e, ast.Starred) for e in value.elts)
                ):
                    for t_elt, v_elt in zip(target.elts, value.elts):
                        _bind_dyn_assign(t_elt, v_elt, cur_dyn, dyn_scopes)
                    return
                _bind_dyn_flag(target, _expr_has_dyn_import(value, dyn_scopes), cur_dyn)
                return
            if isinstance(target, ast.Starred):
                _bind_dyn_flag(target.value, _expr_has_dyn_import(value, dyn_scopes), cur_dyn)

        def _extract_call_target_arg(call: ast.Call) -> ast.expr | None:
            if call.args:
                return call.args[0]
            for kw in call.keywords:
                if kw.arg == "name":
                    return kw.value
            return None

        def _record_dyn_summary(summary: dict[str, set[str]] | None, cur: dict[str, set[str]]) -> None:
            if summary is None:
                return
            for k, v in cur.items():
                if v:
                    summary.setdefault(k, set()).update(v)

        def _walk_scope(
            stmts: list[ast.stmt],
            tc_scopes: list[dict[str, str]],
            dyn_scopes: list[dict[str, set[str]]],
            in_tc: bool,
            blocked: set[str],
        ) -> None:
            scope_summary = _copy_map(dyn_scopes[-1])
            pending_fns: list[tuple[ast.AST, bool]] = []
            _walk_body(
                stmts,
                tc_scopes,
                dyn_scopes,
                in_tc,
                blocked,
                scope_summary=scope_summary,
                pending_fns=pending_fns,
            )
            settled_dyn_scopes = [*dyn_scopes[:-1], scope_summary]
            for fn_node, fn_in_tc in pending_fns:
                if isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn_tc: dict[str, str] = {}
                    fn_dyn: dict[str, set[str]] = {}
                    all_args = [
                        *fn_node.args.posonlyargs,
                        *fn_node.args.args,
                        *fn_node.args.kwonlyargs,
                        *([fn_node.args.vararg] if fn_node.args.vararg else []),
                        *([fn_node.args.kwarg] if fn_node.args.kwarg else []),
                    ]
                    for arg in all_args:
                        fn_tc[arg.arg] = "other"
                        fn_dyn[arg.arg] = {"other"}
                    for local_name in _collect_direct_scope_locals(fn_node.body):
                        fn_dyn[local_name] = {"other"}
                    fn_blocked = _collect_direct_scope_non_typing_rebinds(fn_node.body) | set(fn_tc.keys())
                    for name in fn_blocked:
                        fn_tc[name] = "other"
                    _walk_scope(
                        fn_node.body,
                        [*tc_scopes, fn_tc],
                        [*settled_dyn_scopes, fn_dyn],
                        fn_in_tc,
                        fn_blocked,
                    )
                elif isinstance(fn_node, ast.Lambda):
                    lam_dyn: dict[str, set[str]] = {}
                    for arg in (
                        *fn_node.args.posonlyargs,
                        *fn_node.args.args,
                        *fn_node.args.kwonlyargs,
                        *([fn_node.args.vararg] if fn_node.args.vararg else []),
                        *([fn_node.args.kwarg] if fn_node.args.kwarg else []),
                    ):
                        lam_dyn[arg.arg] = {"other"}
                    _walk_node(fn_node.body, tc_scopes, [*settled_dyn_scopes, lam_dyn], fn_in_tc, blocked, None, True, None, None)

        def _walk_body(
            stmts: list[ast.stmt],
            tc_scopes: list[dict[str, str]],
            dyn_scopes: list[dict[str, set[str]]],
            in_tc: bool,
            blocked: set[str],
            scope_summary: dict[str, set[str]] | None = None,
            pending_fns: list[tuple[ast.AST, bool]] | None = None,
        ) -> dict[str, set[str]]:
            cur_tc = tc_scopes[-1]
            cur_dyn = _copy_map(dyn_scopes[-1])
            _record_dyn_summary(scope_summary, cur_dyn)
            active_dyn = [*dyn_scopes[:-1], cur_dyn]
            for stmt in stmts:
                _bind_stmt_in_scope(stmt, cur_tc, blocked)
                cur_dyn = _walk_node(
                    stmt,
                    tc_scopes,
                    active_dyn,
                    in_tc,
                    blocked,
                    scope_summary=scope_summary,
                    pending_fns=pending_fns,
                )
                active_dyn[-1] = cur_dyn
                _record_dyn_summary(scope_summary, cur_dyn)
            return cur_dyn

        def _walk_node(
            node: ast.AST,
            tc_scopes: list[dict[str, str]],
            dyn_scopes: list[dict[str, set[str]]],
            in_tc: bool,
            blocked: set[str],
            walrus_ctx: tuple[dict[str, set[str]], dict[str, set[str]]] | None = None,
            walrus_definite: bool = True,
            scope_summary: dict[str, set[str]] | None = None,
            pending_fns: list[tuple[ast.AST, bool]] | None = None,
        ) -> dict[str, set[str]]:
            cur_dyn = dyn_scopes[-1]
            if not in_tc:
                if isinstance(node, ast.Import):
                    for a in node.names:
                        bound = a.asname or a.name.split(".", 1)[0]
                        cur_dyn[bound] = {"other"}
                        if a.name == "bot" or a.name.startswith("bot."):
                            violations.append(f"{rel}:{node.lineno} import {a.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.module == "bot" or (node.module and node.module.startswith("bot.")):
                        violations.append(f"{rel}:{node.lineno} from {node.module} import ...")
                    for a in node.names:
                        if a.name == "*":
                            continue
                        bound = a.asname or a.name
                        if node.level == 0 and (
                            (node.module == "importlib" and a.name == "import_module")
                            or (node.module == "builtins" and a.name == "__import__")
                        ):
                            cur_dyn[bound] = {"dyn_import"}
                        else:
                            cur_dyn[bound] = {"other"}
                elif isinstance(node, ast.Assign):
                    for t in node.targets:
                        _bind_dyn_assign(t, node.value, cur_dyn, dyn_scopes)
                elif isinstance(node, ast.AnnAssign):
                    if isinstance(node.target, ast.Name):
                        is_dyn = _expr_has_dyn_import(node.value, dyn_scopes)
                        cur_dyn[node.target.id] = {"dyn_import"} if is_dyn else {"other"}
                elif isinstance(node, ast.NamedExpr):
                    cur_dyn = _walk_node(node.value, tc_scopes, dyn_scopes, in_tc, blocked, walrus_ctx, walrus_definite)
                    dyn_scopes = [*dyn_scopes[:-1], cur_dyn]
                    if isinstance(node.target, ast.Name):
                        is_dyn = _expr_has_dyn_import(node.value, dyn_scopes)
                        tag = {"dyn_import"} if is_dyn else {"other"}
                        cur_dyn[node.target.id] = set(tag)
                        if walrus_ctx is not None:
                            must_map, may_map = walrus_ctx
                            if walrus_definite:
                                must_map[node.target.id] = set(tag)
                                may_map.pop(node.target.id, None)
                            else:
                                may_map.setdefault(node.target.id, set()).update(tag)
                    return cur_dyn
                elif isinstance(node, ast.Call):
                    if _is_dyn_import_expr(node.func, dyn_scopes):
                        target_arg = _extract_call_target_arg(node)
                        if isinstance(target_arg, ast.Constant) and isinstance(target_arg.value, str):
                            mod = target_arg.value
                            if mod == "bot" or mod.startswith("bot."):
                                violations.append(f"{rel}:{node.lineno} dynamic import {mod!r}")
                        else:
                            violations.append(f"{rel}:{node.lineno} dynamic import with non-literal target")

            if isinstance(node, ast.If) and _is_verified_type_checking_guard(node.test, tc_scopes):
                cur_dyn = _walk_node(node.test, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                dyn_scopes = [*dyn_scopes[:-1], cur_dyn]
                _walk_body(node.body, tc_scopes, dyn_scopes, True, blocked, scope_summary=None, pending_fns=pending_fns)
                else_out = _walk_body(node.orelse, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns) if node.orelse else _copy_map(cur_dyn)
                return _merge_maps(cur_dyn, else_out)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cur_dyn[node.name] = {"other"}
                for dec in node.decorator_list:
                    cur_dyn = _walk_node(dec, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                for default in node.args.defaults:
                    cur_dyn = _walk_node(default, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                for default in node.args.kw_defaults:
                    if default is not None:
                        cur_dyn = _walk_node(default, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                if pending_fns is not None:
                    pending_fns.append((node, in_tc))
                else:
                    fn_tc: dict[str, str] = {}
                    fn_dyn: dict[str, set[str]] = {}
                    all_args = [
                        *node.args.posonlyargs,
                        *node.args.args,
                        *node.args.kwonlyargs,
                        *([node.args.vararg] if node.args.vararg else []),
                        *([node.args.kwarg] if node.args.kwarg else []),
                    ]
                    for arg in all_args:
                        fn_tc[arg.arg] = "other"
                        fn_dyn[arg.arg] = {"other"}
                    for local_name in _collect_direct_scope_locals(node.body):
                        fn_dyn[local_name] = {"other"}
                    fn_blocked = _collect_direct_scope_non_typing_rebinds(node.body) | set(fn_tc.keys())
                    for name in fn_blocked:
                        fn_tc[name] = "other"
                    _walk_scope(node.body, [*tc_scopes, fn_tc], [*dyn_scopes, fn_dyn], in_tc, fn_blocked)
                return cur_dyn
            if isinstance(node, ast.ClassDef):
                cur_dyn[node.name] = {"other"}
                for dec in node.decorator_list:
                    cur_dyn = _walk_node(dec, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                for base in node.bases:
                    cur_dyn = _walk_node(base, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                for kw in node.keywords:
                    cur_dyn = _walk_node(kw, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                cls_blocked = _collect_direct_scope_non_typing_rebinds(node.body)
                cls_tc = {name: "other" for name in cls_blocked}
                _walk_body(node.body, [*tc_scopes, cls_tc], [*dyn_scopes, {}], in_tc, cls_blocked, scope_summary=None, pending_fns=pending_fns)
                return cur_dyn
            if isinstance(node, ast.If):
                cur_dyn = _walk_node(node.test, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                dyn_scopes = [*dyn_scopes[:-1], cur_dyn]
                b_out = _walk_body(node.body, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                e_out = _walk_body(node.orelse, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns) if node.orelse else _copy_map(cur_dyn)
                return _merge_maps(b_out, e_out)
            if isinstance(node, (ast.For, ast.AsyncFor)):
                cur_dyn = _walk_node(node.iter, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                dyn_scopes = [*dyn_scopes[:-1], cur_dyn]
                iter_has_dyn = (not in_tc) and _expr_has_dyn_import(node.iter, dyn_scopes)
                b_in = _copy_map(cur_dyn)
                _bind_dyn_flag(node.target, iter_has_dyn, b_in)
                b_out = _walk_body(node.body, tc_scopes, [*dyn_scopes[:-1], b_in], in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                e_out = _walk_body(node.orelse, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns) if node.orelse else _copy_map(cur_dyn)
                return _merge_maps(cur_dyn, b_out, e_out)
            if isinstance(node, ast.While):
                cur_dyn = _walk_node(node.test, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                dyn_scopes = [*dyn_scopes[:-1], cur_dyn]
                b_out = _walk_body(node.body, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                e_out = _walk_body(node.orelse, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns) if node.orelse else _copy_map(cur_dyn)
                return _merge_maps(cur_dyn, b_out, e_out)
            if isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    cur_dyn = _walk_node(item, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                    dyn_scopes = [*dyn_scopes[:-1], cur_dyn]
                return _walk_body(node.body, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
            if isinstance(node, (ast.Try, ast.TryStar)):
                b_out = _walk_body(node.body, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                branches = [b_out]
                h_in = _merge_maps(cur_dyn, b_out)
                for h in node.handlers:
                    if h.type is not None:
                        _walk_node(h.type, tc_scopes, [*dyn_scopes[:-1], h_in], in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                    h_scope = _copy_map(h_in)
                    if h.name:
                        tc_scopes[-1][h.name] = "other"
                        h_scope[h.name] = {"other"}
                    branches.append(_walk_body(h.body, tc_scopes, [*dyn_scopes[:-1], h_scope], in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns))
                if node.orelse:
                    branches.append(_walk_body(node.orelse, tc_scopes, [*dyn_scopes[:-1], b_out], in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns))
                merged = _merge_maps(*branches)
                if node.finalbody:
                    merged = _walk_body(node.finalbody, tc_scopes, [*dyn_scopes[:-1], merged], in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                return merged
            if isinstance(node, ast.Lambda):
                for default in node.args.defaults:
                    cur_dyn = _walk_node(default, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                for default in node.args.kw_defaults:
                    if default is not None:
                        cur_dyn = _walk_node(default, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
                if pending_fns is not None:
                    pending_fns.append((node, in_tc))
                else:
                    lam_dyn: dict[str, set[str]] = {}
                    for arg in (
                        *node.args.posonlyargs,
                        *node.args.args,
                        *node.args.kwonlyargs,
                        *([node.args.vararg] if node.args.vararg else []),
                        *([node.args.kwarg] if node.args.kwarg else []),
                    ):
                        lam_dyn[arg.arg] = {"other"}
                    _walk_node(node.body, tc_scopes, [*dyn_scopes, lam_dyn], in_tc, blocked, None)
                return cur_dyn
            if isinstance(node, ast.IfExp):
                cur_dyn = _walk_node(node.test, tc_scopes, dyn_scopes, in_tc, blocked, walrus_ctx, walrus_definite)
                b_out = _walk_node(node.body, tc_scopes, [*dyn_scopes[:-1], _copy_map(cur_dyn)], in_tc, blocked, walrus_ctx, False)
                e_out = _walk_node(node.orelse, tc_scopes, [*dyn_scopes[:-1], _copy_map(cur_dyn)], in_tc, blocked, walrus_ctx, False)
                return _merge_maps(b_out, e_out)
            if isinstance(node, ast.BoolOp):
                if node.values:
                    cur_dyn = _walk_node(node.values[0], tc_scopes, dyn_scopes, in_tc, blocked, walrus_ctx, walrus_definite)
                    for val in node.values[1:]:
                        v_out = _walk_node(val, tc_scopes, [*dyn_scopes[:-1], _copy_map(cur_dyn)], in_tc, blocked, walrus_ctx, False)
                        cur_dyn = _merge_maps(cur_dyn, v_out)
                return cur_dyn
            if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
                is_outer = walrus_ctx is None
                must_map, may_map = walrus_ctx if walrus_ctx is not None else ({}, {})
                active_ctx = (must_map, may_map)
                is_gen = isinstance(node, ast.GeneratorExp)
                comp_dyn: dict[str, set[str]] = {}
                comp_scopes = [*dyn_scopes, comp_dyn]
                body_definite = walrus_definite and (not is_gen)
                for idx, gen in enumerate(node.generators):
                    iter_def = walrus_definite if idx == 0 else body_definite
                    comp_dyn = _walk_node(gen.iter, tc_scopes, comp_scopes, in_tc, blocked, active_ctx, iter_def)
                    comp_scopes[-1] = comp_dyn
                    gen_has_dyn = (not in_tc) and _expr_has_dyn_import(gen.iter, comp_scopes)
                    _bind_dyn_flag(gen.target, gen_has_dyn, comp_dyn)
                    if gen.ifs or not _is_statically_nonempty_iter(gen.iter):
                        body_definite = False
                    for cond in gen.ifs:
                        comp_dyn = _walk_node(cond, tc_scopes, comp_scopes, in_tc, blocked, active_ctx, False)
                        comp_scopes[-1] = comp_dyn
                if isinstance(node, ast.DictComp):
                    comp_dyn = _walk_node(node.key, tc_scopes, comp_scopes, in_tc, blocked, active_ctx, body_definite)
                    comp_scopes[-1] = comp_dyn
                    comp_dyn = _walk_node(node.value, tc_scopes, comp_scopes, in_tc, blocked, active_ctx, body_definite)
                else:
                    comp_dyn = _walk_node(node.elt, tc_scopes, comp_scopes, in_tc, blocked, active_ctx, body_definite)
                out_dyn = _copy_map(cur_dyn)
                if is_outer:
                    for k, tag in must_map.items():
                        out_dyn[k] = set(tag)
                    for k, tag in may_map.items():
                        out_dyn.setdefault(k, set()).update(tag)
                return out_dyn
            if isinstance(node, ast.Match):
                cur_dyn = _walk_node(node.subject, tc_scopes, dyn_scopes, in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                dyn_scopes = [*dyn_scopes[:-1], cur_dyn]
                subj_has_dyn = (not in_tc) and _expr_has_dyn_import(node.subject, dyn_scopes)
                cap_tag = {"dyn_import"} if subj_has_dyn else {"other"}
                branches = [_copy_map(cur_dyn)]
                for case in node.cases:
                    c_scope = _copy_map(cur_dyn)
                    for pat in ast.walk(case.pattern):
                        if isinstance(pat, (ast.MatchAs, ast.MatchStar)) and pat.name:
                            tc_scopes[-1][pat.name] = "other"
                            c_scope[pat.name] = set(cap_tag)
                        elif isinstance(pat, ast.MatchMapping) and pat.rest:
                            tc_scopes[-1][pat.rest] = "other"
                            c_scope[pat.rest] = set(cap_tag)
                    if case.guard is not None:
                        _walk_node(case.guard, tc_scopes, [*dyn_scopes[:-1], c_scope], in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns)
                    branches.append(_walk_body(case.body, tc_scopes, [*dyn_scopes[:-1], c_scope], in_tc, blocked, scope_summary=scope_summary, pending_fns=pending_fns))
                return _merge_maps(*branches)
            for child in ast.iter_child_nodes(node):
                cur_dyn = _walk_node(child, tc_scopes, [*dyn_scopes[:-1], cur_dyn], in_tc, blocked, walrus_ctx, walrus_definite, scope_summary, pending_fns)
            return cur_dyn

        mod_blocked = _collect_direct_scope_non_typing_rebinds(tree.body)
        mod_tc = {name: "other" for name in mod_blocked}
        mod_dyn: dict[str, set[str]] = {"__import__": {"dyn_import"}}
        _walk_scope(tree.body, [mod_tc], [mod_dyn], False, mod_blocked)
        return violations

    def test_acgnbot_has_zero_runtime_import_bot(self) -> None:
        # 驗證掃描器本身能攔截函式／控制流內的延遲匯入，同時放行 TYPE_CHECKING
        sample = ast.parse(
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    import bot\n"
            "def f():\n"
            "    try:\n"
            "        from bot import ACGNStockBot\n"
            "    except Exception:\n"
            "        import bot\n"
        )
        self.assertEqual(len(self._find_runtime_bot_imports(sample, "<sample>")), 2)

        sample_match_trystar = ast.parse(
            "from typing import TYPE_CHECKING as TC\n"
            "def h1(value):\n"
            "    match value:\n"
            "        case 1:\n"
            "            import unrelated_module as TC\n"
            "    if TC:\n"
            "        import bot\n"
            "def h2(value):\n"
            "    match value:\n"
            "        case TC:\n"
            "            pass\n"
            "    if TC:\n"
            "        from bot import bot as b\n"
            "def h3():\n"
            "    try:\n"
            "        pass\n"
            "    except* Exception as TC:\n"
            "        pass\n"
            "    if TC:\n"
            "        import bot\n"
        )
        self.assertEqual(len(self._find_runtime_bot_imports(sample_match_trystar, "<match_trystar>")), 3)

        sample_dynamic = ast.parse(
            "import importlib\n"
            "from importlib import import_module as im\n"
            "from builtins import __import__ as import_bot\n"
            "loader = __import__\n"
            "def f1():\n"
            "    __import__('bot')\n"
            "    importlib.import_module('bot.sub')\n"
            "    loader('bot')\n"
            "    im('bot')\n"
            "    import_bot('bot')\n"
            "    mod = 'bot'\n"
            "    importlib.import_module(mod)\n"
            "    importlib.import_module('json')\n"
            "def first():\n"
            "    from importlib import import_module as scoped_loader\n"
            "def second():\n"
            "    scoped_loader = safe_function\n"
            "    scoped_loader('bot')\n"
            "def branch_if(flag):\n"
            "    if flag:\n"
            "        fn = __import__\n"
            "    else:\n"
            "        fn = safe_function\n"
            "    fn('bot')\n"
            "def branch_match(x):\n"
            "    match x:\n"
            "        case 1:\n"
            "            fn = __import__\n"
            "        case _:\n"
            "            fn = safe_function\n"
            "    fn('bot')\n"
            "def branch_try():\n"
            "    try:\n"
            "        fn = __import__\n"
            "    except Exception:\n"
            "        fn = safe_function\n"
            "    fn('bot')\n"
            "def via_for():\n"
            "    for loader in (__import__,):\n"
            "        loader('bot')\n"
            "def via_match():\n"
            "    match __import__:\n"
            "        case loader:\n"
            "            loader('bot')\n"
            "def via_unpack():\n"
            "    (loader,) = (__import__,)\n"
            "    loader('bot')\n"
            "def via_comprehensions():\n"
            "    for loader in (__import__ for _ in range(1)):\n"
            "        loader('bot')\n"
            "    for loader in [__import__ for _ in range(1)]:\n"
            "        loader('bot')\n"
            "    for loader in {__import__ for _ in range(1)}:\n"
            "        loader('bot')\n"
            "    for loader in {'k': importlib.import_module for _ in range(1)}.values():\n"
            "        loader('bot')\n"
            "    for loader in (fn for fn in (__import__,)):\n"
            "        loader('bot')\n"
            "    _ = [fn('bot') for fn in (__import__ for _ in range(1))]\n"
            "def via_comp_walrus():\n"
            "    [(loader := __import__) for _ in (0,)]\n"
            "    loader('bot')\n"
            "    [[(loader2 := importlib.import_module) for _ in (0,)] for _ in (0,)]\n"
            "    loader2('bot')\n"
            "def via_comp_walrus_controls():\n"
            "    fn = safe_function\n"
            "    [(fn := safe_function) for _ in (0,)]\n"
            "    fn('bot')\n"
            "    _ = [fn for fn in (__import__,)]\n"
            "    fn('bot')\n"
            "    [(tmp := __import__) for _ in (0,)]\n"
            "    tmp = safe_function\n"
            "    tmp('bot')\n"
            "    rebound_loader = __import__\n"
            "    [(rebound_loader := safe_function) for _ in (0,)]\n"
            "    rebound_loader('bot')\n"
            "def via_lazy_and_conditional_walrus(cond):\n"
            "    l_gen = __import__\n"
            "    gen = ((l_gen := safe_function) for _ in (0,))\n"
            "    l_gen('bot')\n"
            "    l_empty = __import__\n"
            "    [(l_empty := safe_function) for _ in ()]\n"
            "    l_empty('bot')\n"
            "    l_filt = __import__\n"
            "    [(l_filt := safe_function) for _ in (0,) if cond]\n"
            "    l_filt('bot')\n"
            "def via_shadowed_range(range):\n"
            "    loader = __import__\n"
            "    [(loader := safe_function) for _ in range(1)]\n"
            "    loader('bot')\n"
            "def via_late_global_import():\n"
            "    late_loader('bot')\n"
            "def via_late_global_import_shadowed(late_loader):\n"
            "    late_loader('bot')\n"
            "def via_late_global_import_local():\n"
            "    late_loader = safe_function\n"
            "    late_loader('bot')\n"
            "late_loader = __import__\n"
            "def via_late_closure_import():\n"
            "    def inner():\n"
            "        late_im('bot')\n"
            "    late_im = importlib.import_module\n"
        )
        self.assertEqual(len(self._find_runtime_bot_imports(sample_dynamic, "<dynamic>")), 26)

        violations: list[str] = []
        for path in sorted(ACGNBOT_DIR.rglob("*.py")):
            tree = _parse_ast(path)
            violations.extend(self._find_runtime_bot_imports(tree, str(path.relative_to(REPO_ROOT))))

        self.assertEqual(violations, [], f"偵測到 acgnbot/ 執行期反向 import bot: {violations}")


class TestModularizationRuntimeContracts(unittest.TestCase):
    """執行期 MRO、Mixin 遮蔽、Protocol 隔離與 apply_loop_intervals 契約測試。"""

    def test_mro_and_protocol_not_in_runtime_mro(self) -> None:
        bot_mod = _load_bot_module()
        import discord
        from acgnbot.protocols import BotHost

        mro = bot_mod.ACGNStockBot.__mro__
        self.assertIs(mro[1], discord.Client, "ACGNStockBot.__mro__[1] 必須維持為 discord.Client")
        self.assertNotIn(BotHost, mro, "BotHost 不可進入執行期 MRO")

    @staticmethod
    def _audit_mro_collisions(bot_cls: type, client_cls: type) -> list[str]:
        issues: list[str] = []
        client_mro_set = set(client_cls.__mro__)
        mixins = [c for c in bot_cls.__mro__[1:] if c not in client_mro_set]

        # 涵蓋完整繼承鏈（包含 object 的特殊方法）
        client_and_object_attrs: set[str] = set()
        for c in client_cls.__mro__:
            for name in c.__dict__:
                if name not in ALLOWED_CLASS_METADATA_DUNDERS:
                    client_and_object_attrs.add(name)

        bot_own_attrs = {
            name for name in bot_cls.__dict__ if name not in ALLOWED_CLASS_METADATA_DUNDERS
        }
        for name in sorted(bot_own_attrs):
            if name.startswith("__") and name.endswith("__") and name not in ALLOWED_BOT_DUNDERS:
                issues.append(f"{bot_cls.__name__} 禁止未列管特殊方法 {name}")

        unexpected_bot_overrides = (bot_own_attrs & client_and_object_attrs) - ALLOWED_CLIENT_OVERRIDES - ALLOWED_BOT_DUNDERS
        for name in sorted(unexpected_bot_overrides):
            issues.append(f"{bot_cls.__name__} 未預期覆寫 {client_cls.__name__}/object.{name}")

        seen_by_mixin: dict[str, str] = {}
        for mixin in mixins:
            for name in mixin.__dict__:
                if name in ALLOWED_CLASS_METADATA_DUNDERS:
                    continue
                if name.startswith("__") and name.endswith("__") and name not in ALLOWED_MIXIN_DUNDERS:
                    issues.append(f"Mixin {mixin.__name__} 禁止定義特殊方法或 __slots__: {name}")
                if name in client_and_object_attrs:
                    issues.append(f"Mixin {mixin.__name__}.{name} 與 {client_cls.__name__}/object 撞名")
                if name in bot_own_attrs:
                    issues.append(f"Mixin {mixin.__name__}.{name} 與 {bot_cls.__name__} 同名，會被靜默遮蔽")
                if name in seen_by_mixin:
                    issues.append(f"Mixin 方法撞名: {mixin.__name__}.{name} 與 {seen_by_mixin[name]}.{name}")
                else:
                    seen_by_mixin[name] = mixin.__name__
        return issues

    def test_full_inheritance_chain_no_unexpected_shadowing(self) -> None:
        bot_mod = _load_bot_module()
        import discord

        # 自我檢測：Mixin 定義 __slots__／__getattribute__／__setattr__，
        # 或 Bot 定義未列管的 object 特殊方法（如 __getattribute__），皆必須被攔截
        class _FakeClient:
            def close(self):
                pass

        class _BadMixin:
            __slots__ = ()

            def __getattribute__(self, name):
                return super().__getattribute__(name)

            def __setattr__(self, name, value):
                super().__setattr__(name, value)

        class _BadBot(_FakeClient, _BadMixin):
            def __getattribute__(self, name):
                return super().__getattribute__(name)

        bad_issues = self._audit_mro_collisions(_BadBot, _FakeClient)
        self.assertTrue(any("__slots__" in msg for msg in bad_issues), f"未攔截 __slots__: {bad_issues}")
        self.assertTrue(any("Mixin _BadMixin" in msg and "__getattribute__" in msg for msg in bad_issues), bad_issues)
        self.assertTrue(any("Mixin _BadMixin" in msg and "__setattr__" in msg for msg in bad_issues), bad_issues)
        self.assertTrue(any("_BadBot" in msg and "__getattribute__" in msg for msg in bad_issues), bad_issues)

        issues = self._audit_mro_collisions(bot_mod.ACGNStockBot, discord.Client)
        self.assertEqual(issues, [], f"繼承鏈存在未預期衝突或禁止的特殊方法: {issues}")

    def test_apply_loop_intervals_updates_variable_loops_and_keeps_watchdog_fixed(self) -> None:
        bot_mod = _load_bot_module()

        class _SpyLoop:
            def __init__(self, *, seconds=0, minutes=0, hours=0):
                self.seconds = seconds
                self.minutes = minutes
                self.hours = hours
                self.calls: list[dict] = []

            def change_interval(self, **kwargs):
                self.calls.append(dict(kwargs))
                if "seconds" in kwargs:
                    self.seconds = kwargs["seconds"]
                if "minutes" in kwargs:
                    self.minutes = kwargs["minutes"]
                if "hours" in kwargs:
                    self.hours = kwargs["hours"]

        fake = types.SimpleNamespace(
            scheduled_push_loop=_SpyLoop(seconds=60),
            refresh_company_catalog_loop=_SpyLoop(minutes=15),
            refresh_rank_users_loop=_SpyLoop(hours=6),
            vip_watch_loop=_SpyLoop(minutes=15),
            daily_db_backup_loop=_SpyLoop(hours=24),
            ddp_sync_watchdog_loop=_SpyLoop(seconds=30),
        )
        cfg = {
            "schedule_check_sec": 45,
            "catalog_refresh_min": 20,
            "rank_sync_hours": 12,
            "vip_watch_min": 2,
            "ddp_disconnect_grace_sec": 30,
        }

        with patch.object(bot_mod, "DB_BACKUP_INTERVAL_HOURS", 8):
            out = bot_mod.ACGNStockBot.apply_loop_intervals(fake, cfg)

        self.assertEqual(out, cfg)
        self.assertEqual(fake.scheduled_push_loop.seconds, 45)
        self.assertEqual(fake.refresh_company_catalog_loop.minutes, 20)
        self.assertEqual(fake.refresh_rank_users_loop.hours, 12)
        self.assertEqual(fake.vip_watch_loop.minutes, 3)
        self.assertEqual(fake.daily_db_backup_loop.hours, 8)
        self.assertEqual(fake.ddp_sync_watchdog_loop.seconds, 30)
        self.assertEqual(fake.ddp_sync_watchdog_loop.calls, [])

        with patch.object(bot_mod, "DB_BACKUP_INTERVAL_HOURS", 72):
            bot_mod.ACGNStockBot.apply_loop_intervals(fake, cfg)
        self.assertEqual(fake.daily_db_backup_loop.hours, 24)

    def test_real_loop_descriptors_and_post_apply_intervals(self) -> None:
        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot
        inst = bot_mod.bot

        def _defining_class(cls: type, attr: str) -> type | None:
            for base in cls.__mro__:
                if attr in base.__dict__:
                    return base
            return None

        for loop_name, before_name in EXPECTED_LOOPS.items():
            desc = getattr(bot_cls, loop_name, None)
            self.assertIsNotNone(desc, f"ACGNStockBot 缺少 Loop: {loop_name}")
            self.assertIs(getattr(bot_cls, loop_name), desc, f"{loop_name} descriptor 身分不穩定")

            loop_owner = _defining_class(bot_cls, loop_name)
            before_owner = _defining_class(bot_cls, before_name)
            self.assertIsNotNone(loop_owner, f"找不到 {loop_name} 的定義類別")
            self.assertIs(
                loop_owner,
                before_owner,
                f"{loop_name}（定義於 {loop_owner}）與 {before_name}（定義於 {before_owner}）必須成對位於同一類別",
            )

            coro = getattr(desc, "coro", getattr(desc, "fn", None))
            self.assertTrue(inspect.iscoroutinefunction(coro), f"{loop_name} 的 coro 必須為 async 函式")
            self.assertEqual(coro.__name__, loop_name, f"{loop_name} 的 coro 名稱不符: {coro.__name__}")

            before_attr = getattr(bot_cls, before_name, None)
            self.assertTrue(inspect.iscoroutinefunction(before_attr), f"{before_name} 必須為 async 函式")
            self.assertEqual(before_attr.__name__, before_name)

            before_cb = getattr(desc, "_before_loop", None)
            self.assertIs(before_cb, before_attr, f"{loop_name}._before_loop 必須綁定原始 {before_name} 函式")

            inst_loop = getattr(inst, loop_name)
            self.assertIs(getattr(inst, loop_name), inst_loop, f"實例上的 {loop_name} 不可重複重建")
            inst_coro = getattr(inst_loop, "coro", getattr(inst_loop, "fn", None))
            self.assertIs(inst_coro, coro, f"實例上的 {loop_name} coro 與類別 descriptor 身分不一致")
            self.assertIs(
                getattr(inst_loop, "_before_loop", None),
                before_attr,
                f"實例上的 {loop_name}._before_loop 與 {before_name} 身分不一致",
            )

        if hasattr(bot_cls.ddp_sync_watchdog_loop, "coro"):
            from discord.ext import tasks

            for loop_name in EXPECTED_LOOPS:
                self.assertIsInstance(getattr(bot_cls, loop_name), tasks.Loop)
                self.assertIsInstance(getattr(inst, loop_name), tasks.Loop)
            self.assertEqual(bot_cls.ddp_sync_watchdog_loop.seconds, 30)
            orig_cfg = {
                "schedule_check_sec": int(inst.scheduled_push_loop.seconds),
                "catalog_refresh_min": int(inst.refresh_company_catalog_loop.minutes),
                "rank_sync_hours": int(inst.refresh_rank_users_loop.hours),
                "vip_watch_min": int(inst.vip_watch_loop.minutes),
                "ddp_disconnect_grace_sec": 30,
            }
            orig_backup_hours = int(inst.daily_db_backup_loop.hours)
            test_cfg = {
                "schedule_check_sec": 50,
                "catalog_refresh_min": 25,
                "rank_sync_hours": 8,
                "vip_watch_min": 9,
                "ddp_disconnect_grace_sec": 30,
            }
            try:
                with patch.object(bot_mod, "DB_BACKUP_INTERVAL_HOURS", 6):
                    inst.apply_loop_intervals(test_cfg)
                self.assertEqual(inst.scheduled_push_loop.seconds, 50)
                self.assertEqual(inst.refresh_company_catalog_loop.minutes, 25)
                self.assertEqual(inst.refresh_rank_users_loop.hours, 8)
                self.assertEqual(inst.vip_watch_loop.minutes, 9)
                self.assertEqual(inst.daily_db_backup_loop.hours, 6)
                self.assertEqual(inst.ddp_sync_watchdog_loop.seconds, 30)
            finally:
                inst.apply_loop_intervals(orig_cfg)
                inst.daily_db_backup_loop.change_interval(hours=orig_backup_hours)


    def test_phase6b_operational_lifecycle_mixin_ownership(self) -> None:
        """Phase 6B: 27 個維運生命週期方法必須歸屬於 OperationalLifecycleMixin，且動態設定可隨 bot_mod 覆寫。"""
        from acgnbot import operational_lifecycle as op_mod
        from acgnbot.operational_lifecycle import OperationalLifecycleMixin

        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot
        self.assertIn(OperationalLifecycleMixin, bot_cls.__mro__)
        self.assertIs(bot_cls.__mro__[1], bot_mod.discord.Client)

        expected_methods = (
            "get_system_notify_config",
            "set_system_notify_config",
            "_send_system_status_notice",
            "_read_linux_boot_id",
            "_read_git_short_sha",
            "_format_restart_marker",
            "_read_restart_reason_marker",
            "_detect_shutdown_reason",
            "_resolve_startup_restart_reason",
            "_notify_startup_ready",
            "_notify_owners_dm",
            "_get_db_backup_lock",
            "_run_gcloud_subprocess",
            "_sync_backup_to_gcs",
            "_prune_gcs_backups",
            "_record_backup_health",
            "_handle_corrupt_gcs_queue",
            "_load_pending_gcs_uploads",
            "_get_pending_gcs_upload_filenames",
            "_save_pending_gcs_uploads",
            "_enqueue_pending_gcs_upload",
            "_remove_pending_gcs_upload",
            "_retry_pending_gcs_uploads",
            "run_db_backup",
            "daily_db_backup_loop",
            "_before_daily_db_backup_loop",
            "_write_health_status",
        )
        self.assertEqual(len(expected_methods), 27)
        for name in expected_methods:
            self.assertIn(name, OperationalLifecycleMixin.__dict__, f"缺少於 Mixin: {name}")
            self.assertNotIn(name, bot_cls.__dict__, f"應已自 ACGNStockBot 移出: {name}")

        with (
            patch.object(bot_mod, "GCS_BACKUP_BUCKET", "gs://phase6b-test-bucket"),
            patch.object(bot_mod, "GCS_BACKUP_PRUNE_ENABLED", False),
            patch.object(bot_mod, "DB_BACKUP_RETENTION_DAYS", 42),
            patch.object(bot_mod, "DB_BACKUP_INTERVAL_HOURS", 12),
        ):
            self.assertEqual(op_mod._get_gcs_backup_bucket(), "gs://phase6b-test-bucket")
            self.assertFalse(op_mod._get_gcs_backup_prune_enabled())
            self.assertEqual(op_mod._get_db_backup_retention_days(), 42)
            self.assertEqual(op_mod._get_db_backup_interval_hours(), 12)


    def test_protocols_bothost_method_signatures_match_runtime(self) -> None:
        """BotHost 與 Mixin 靜態 Host Protocol 必須符合 typing 規格、與實作簽名完全一致且涵蓋所有 self 存取。"""
        import discord
        from typing import Any, Protocol
        from acgnbot.operational_lifecycle import OperationalLifecycleMixin
        from acgnbot.protocols import BotHost
        from storage import SubscriptionStore

        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot
        client_mro = set(discord.Client.__mro__)
        discord_client_methods = {
            "get_channel",
            "fetch_channel",
            "get_user",
            "fetch_user",
            "wait_until_ready",
            "is_ready",
            "is_closed",
        }

        def _norm_ann(ann: Any) -> str:
            if ann is inspect.Parameter.empty or ann is None:
                return ""
            if isinstance(ann, type):
                s = ann.__name__
            else:
                s = str(ann)
            s = s.strip().replace(" ", "")
            s = s.replace("dict[str,Any]", "dict").replace("_T", "Any")
            return s

        def _compare_method_pair(
            name: str,
            proto_raw: Any,
            rt_raw: Any,
        ) -> list[str]:
            diffs: list[str] = []
            proto_is_static = isinstance(proto_raw, staticmethod)
            rt_is_static = isinstance(rt_raw, staticmethod)
            if proto_is_static != rt_is_static:
                diffs.append(f"{name}: staticmethod 不一致 (Protocol={proto_is_static}, runtime={rt_is_static})")
            proto_fn = proto_raw.__func__ if proto_is_static else proto_raw
            rt_fn = rt_raw.__func__ if rt_is_static else rt_raw
            proto_async = inspect.iscoroutinefunction(proto_fn)
            rt_async = inspect.iscoroutinefunction(rt_fn)
            if proto_async != rt_async:
                diffs.append(f"{name}: async/sync 不一致 (Protocol={proto_async}, runtime={rt_async})")
            proto_sig = inspect.signature(proto_fn)
            rt_sig = inspect.signature(rt_fn)
            p_params = [
                (
                    p.name,
                    p.kind,
                    "" if p.name == "self" else _norm_ann(p.annotation),
                    p.default is not inspect.Parameter.empty,
                    None if p.default is inspect.Parameter.empty else p.default,
                )
                for p in proto_sig.parameters.values()
            ]
            r_params = [
                (
                    p.name,
                    p.kind,
                    "" if p.name == "self" else _norm_ann(p.annotation),
                    p.default is not inspect.Parameter.empty,
                    None if p.default is inspect.Parameter.empty else p.default,
                )
                for p in rt_sig.parameters.values()
            ]
            if p_params != r_params:
                diffs.append(f"{name}: 參數簽名或型別不一致 (Protocol={proto_sig}, runtime={rt_sig})")
            p_ret = _norm_ann(proto_sig.return_annotation)
            r_ret = _norm_ann(rt_sig.return_annotation)
            if p_ret != r_ret:
                diffs.append(f"{name}: 回傳型別不一致 (Protocol={proto_sig.return_annotation!r}, runtime={rt_sig.return_annotation!r})")
            return diffs

        # 自我檢測：參數、async、staticmethod、回傳型別，以及「僅參數型別不同」皆須被攔截
        def _sample_proto(self, a: int, *, flag: bool = True) -> int: ...
        async def _sample_rt(self, a: int) -> None: ...
        self_check_diffs = _compare_method_pair("_sample", _sample_proto, _sample_rt)
        self.assertGreaterEqual(len(self_check_diffs), 3, f"簽名比對自我檢測漏報: {self_check_diffs}")

        def _ann_only_proto(self, user_id: int) -> None: ...
        def _ann_only_rt(self, user_id: str) -> None: ...
        ann_only_diffs = _compare_method_pair("_ann_only", _ann_only_proto, _ann_only_rt)
        self.assertEqual(len(ann_only_diffs), 1, f"僅參數型別不同時必須攔截: {ann_only_diffs}")

        # 1. 驗證 BotHost 上宣告的每個非 discord.Client 方法皆與 ACGNStockBot / Mixin 一致
        proto_tree = _parse_ast(ACGNBOT_DIR / "protocols.py")
        proto_method_names: list[str] = []
        bothost_members: set[str] = set()
        for node in proto_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "BotHost":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        proto_method_names.append(item.name)
                        bothost_members.add(item.name)
                    elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        bothost_members.add(item.target.id)

        self.assertGreater(len(proto_method_names), 0, "BotHost 應宣告共用方法契約")
        mismatches: list[str] = []
        for name in proto_method_names:
            if name in discord_client_methods:
                continue
            proto_raw = BotHost.__dict__.get(name)
            self.assertIsNotNone(proto_raw, f"BotHost.__dict__ 缺少 {name}")
            rt_raw = None
            for base in bot_cls.__mro__:
                if base in client_mro:
                    continue
                if name in base.__dict__:
                    rt_raw = base.__dict__[name]
                    break
            if rt_raw is None:
                mismatches.append(f"{name}: ACGNStockBot 及其 Mixin 找不到對應實作")
                continue
            mismatches.extend(_compare_method_pair(name, proto_raw, rt_raw))

        self.assertEqual(mismatches, [], f"BotHost 與執行期實作介面不一致: {mismatches}")

        # 2. 驗證 OperationalLifecycleMixin 保持純 object 基底，且 _OperationalLifecycleHost 僅繼承 Protocol 並可實際建構
        self.assertEqual(OperationalLifecycleMixin.__bases__, (object,))
        op_src = (ACGNBOT_DIR / "operational_lifecycle.py").read_text(encoding="utf-8")
        op_tree = ast.parse(op_src)
        host_cls_node: ast.ClassDef | None = None
        for node in op_tree.body:
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                for stmt in node.body:
                    if isinstance(stmt, ast.ClassDef) and stmt.name == "_OperationalLifecycleHost":
                        host_cls_node = stmt
        self.assertIsNotNone(
            host_cls_node,
            "operational_lifecycle.py 須於 if TYPE_CHECKING 定義 _OperationalLifecycleHost Protocol",
        )
        assert host_cls_node is not None
        base_names = tuple(b.id for b in host_cls_node.bases if isinstance(b, ast.Name))
        self.assertEqual(
            base_names,
            ("BotHost", "Protocol"),
            f"_OperationalLifecycleHost 僅可繼承 (BotHost, Protocol)，禁止繼承普通 class: {base_names}",
        )

        # 實際以 typing.Protocol metaclass 執行類別定義，驗證零 NameError 且完全符合 PEP 544 規格
        host_mod = ast.Module(
            body=[
                ast.ImportFrom(
                    module="__future__",
                    names=[ast.alias(name="annotations")],
                    level=0,
                ),
                host_cls_node,
            ],
            type_ignores=[],
        )
        ast.fix_missing_locations(host_mod)
        host_ns: dict[str, Any] = {
            "Any": Any,
            "BotHost": BotHost,
            "Protocol": Protocol,
            "SubscriptionStore": SubscriptionStore,
        }
        exec(compile(host_mod, "<_OperationalLifecycleHost>", "exec"), host_ns)
        host_proto_cls = host_ns["_OperationalLifecycleHost"]
        self.assertTrue(issubclass(host_proto_cls, Protocol))

        # 驗證 _OperationalLifecycleHost 宣告的所有內部方法與 OperationalLifecycleMixin 實作簽名一致
        host_mismatches: list[str] = []
        host_members: set[str] = set(bothost_members)
        for item in host_cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                host_members.add(item.name)
                p_raw = host_proto_cls.__dict__.get(item.name)
                r_raw = OperationalLifecycleMixin.__dict__.get(item.name)
                if r_raw is None:
                    host_mismatches.append(f"{item.name}: OperationalLifecycleMixin 找不到對應實作")
                    continue
                host_mismatches.extend(_compare_method_pair(item.name, p_raw, r_raw))
        self.assertEqual(
            host_mismatches,
            [],
            f"_OperationalLifecycleHost 與 OperationalLifecycleMixin 簽名不一致: {host_mismatches}",
        )

        # 驗證 OperationalLifecycleMixin 所有實例方法皆標註 _OperationalLifecycleHost，且 self.* 存取全數受契約涵蓋
        untyped_self_methods: list[str] = []
        uncovered_self_attrs: set[str] = set()
        for node in op_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "OperationalLifecycleMixin":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        is_static = any(
                            isinstance(d, ast.Name) and d.id == "staticmethod"
                            for d in item.decorator_list
                        )
                        if not is_static:
                            first_arg = item.args.args[0] if item.args.args else None
                            ann_name = (
                                first_arg.annotation.id
                                if first_arg is not None and isinstance(first_arg.annotation, ast.Name)
                                else None
                            )
                            if ann_name not in {"_OperationalLifecycleHost", "BotHost"}:
                                untyped_self_methods.append(item.name)
                        for sub in ast.walk(item):
                            if (
                                isinstance(sub, ast.Attribute)
                                and isinstance(sub.value, ast.Name)
                                and sub.value.id == "self"
                                and sub.attr not in host_members
                            ):
                                uncovered_self_attrs.add(sub.attr)
                            elif (
                                isinstance(sub, ast.Call)
                                and isinstance(sub.func, ast.Name)
                                and sub.func.id == "getattr"
                                and len(sub.args) >= 2
                                and isinstance(sub.args[0], ast.Name)
                                and sub.args[0].id == "self"
                                and isinstance(sub.args[1], ast.Constant)
                                and isinstance(sub.args[1].value, str)
                                and sub.args[1].value not in host_members
                            ):
                                uncovered_self_attrs.add(sub.args[1].value)
        self.assertEqual(
            untyped_self_methods,
            [],
            f"OperationalLifecycleMixin 實例方法缺少 BotHost 型別標註: {untyped_self_methods}",
        )
        self.assertEqual(
            sorted(uncovered_self_attrs),
            [],
            f"OperationalLifecycleMixin 存在未宣告於 BotHost/_OperationalLifecycleHost 的 self 成員: {sorted(uncovered_self_attrs)}",
        )

    def test_protocols_bothost_attribute_annotations_match_runtime(self) -> None:
        """BotHost 所有屬性宣告必須存在於 ACGNStockBot，且型別／可空性須與 __init__ 標註一致。"""
        import discord

        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot
        client_mro = set(discord.Client.__mro__)

        def _norm_type_expr(expr: str) -> str:
            parts = [p.strip() for p in expr.replace(" ", "").split("|")]
            if len(parts) > 1:
                return "|".join(sorted(parts))
            return parts[0]

        def _compare_attr_type(name: str, proto_ann: str, init_ann: str | None) -> str | None:
            if init_ann is None:
                return None
            if _norm_type_expr(proto_ann) != _norm_type_expr(init_ann):
                return f"{name}: 屬性型別不一致 (BotHost={proto_ann!r}, ACGNStockBot.__init__={init_ann!r})"
            return None

        # 自我檢測：可空性差異（如 set[int] vs set[int] | None）必須被攔截
        self.assertIsNotNone(_compare_attr_type("_owner_ids", "set[int]", "set[int] | None"))
        self.assertIsNone(_compare_attr_type("_owner_ids", "set[int] | None", "None | set[int]"))

        proto_tree = _parse_ast(ACGNBOT_DIR / "protocols.py")
        proto_attrs: dict[str, str] = {}
        for node in proto_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "BotHost":
                for item in node.body:
                    if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        proto_attrs[item.target.id] = ast.unparse(item.annotation)

        self.assertGreater(len(proto_attrs), 0, "BotHost 應宣告宿主屬性契約")

        bot_tree = _parse_ast(REPO_ROOT / "bot.py")
        init_ann: dict[str, str] = {}
        init_assigned: set[str] = set()
        for node in bot_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "ACGNStockBot":
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name == "__init__":
                        for sub in ast.walk(item):
                            if (
                                isinstance(sub, ast.AnnAssign)
                                and isinstance(sub.target, ast.Attribute)
                                and isinstance(sub.target.value, ast.Name)
                                and sub.target.value.id == "self"
                            ):
                                init_ann[sub.target.attr] = ast.unparse(sub.annotation)
                                init_assigned.add(sub.target.attr)
                            elif isinstance(sub, ast.Assign):
                                for target in sub.targets:
                                    if (
                                        isinstance(target, ast.Attribute)
                                        and isinstance(target.value, ast.Name)
                                        and target.value.id == "self"
                                    ):
                                        init_assigned.add(target.attr)

        class_defined_attrs: set[str] = set()
        for base in bot_cls.__mro__:
            if base in client_mro:
                continue
            class_defined_attrs.update(base.__dict__.keys())

        issues: list[str] = []
        for name, proto_ann in proto_attrs.items():
            if name not in init_assigned and name not in class_defined_attrs:
                issues.append(f"{name}: ACGNStockBot.__init__ 或 Mixin 找不到對應屬性／Loop 描述器")
                continue
            diff = _compare_attr_type(name, proto_ann, init_ann.get(name))
            if diff is not None:
                issues.append(diff)

        self.assertEqual(issues, [], f"BotHost 屬性契約與 ACGNStockBot 不一致: {issues}")

    def test_phase7_admin_commands_ownership_and_dynamic_wiring(self) -> None:
        """Phase 7: 14 個管理符號必須歸屬於 acgnbot.admin_commands，bot.py 僅保留薄 wrapper 與 re-export，且支援動態 monkeypatch。"""
        from acgnbot import admin_commands as admin_mod

        bot_mod = _load_bot_module()

        expected_impl_symbols = (
            "cmd_sync_rank_users",
            "cmd_db_optimize",
            "_read_file_bytes",
            "cmd_db_backup",
            "blacklist_user_autocomplete",
            "cmd_blacklist",
            "bound_account_autocomplete",
            "cmd_force_bind",
            "cmd_force_unbind",
            "BlacklistReasonModal",
            "BlacklistManageView",
            "ctx_manage_blacklist",
            "ForceUnbindConfirmView",
            "ctx_force_unbind",
        )
        self.assertEqual(len(expected_impl_symbols), 14)
        for name in expected_impl_symbols:
            obj = getattr(admin_mod, name, None)
            self.assertIsNotNone(obj, f"acgnbot.admin_commands 缺少符號: {name}")
            self.assertEqual(
                getattr(obj, "__module__", None),
                "acgnbot.admin_commands",
                f"符號 {name} 應定義於 acgnbot.admin_commands",
            )

        reexported_symbols = (
            "_read_file_bytes",
            "blacklist_user_autocomplete",
            "bound_account_autocomplete",
            "BlacklistReasonModal",
            "BlacklistManageView",
            "ForceUnbindConfirmView",
        )
        for name in reexported_symbols:
            self.assertIs(
                getattr(bot_mod, name),
                getattr(admin_mod, name),
                f"bot.py 應直接 re-export acgnbot.admin_commands.{name}",
            )

        thin_wrapper_names = (
            "cmd_sync_rank_users",
            "cmd_db_optimize",
            "cmd_db_backup",
            "cmd_blacklist",
            "cmd_force_bind",
            "cmd_force_unbind",
            "ctx_manage_blacklist",
            "ctx_force_unbind",
        )
        bot_tree = _parse_ast(REPO_ROOT / "bot.py")
        top_funcs = {
            node.name: node
            for node in bot_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        top_classes = {
            node.name for node in bot_tree.body if isinstance(node, ast.ClassDef)
        }
        for cls_name in ("BlacklistReasonModal", "BlacklistManageView", "ForceUnbindConfirmView"):
            self.assertNotIn(cls_name, top_classes, f"{cls_name} 應已自 bot.py 移出")
        for helper_name in ("_read_file_bytes", "blacklist_user_autocomplete", "bound_account_autocomplete"):
            self.assertNotIn(helper_name, top_funcs, f"{helper_name} 應已自 bot.py 移出")

        for fn_name in thin_wrapper_names:
            node = top_funcs.get(fn_name)
            self.assertIsNotNone(node, f"bot.py 應保留薄 wrapper: {fn_name}")
            self.assertIsInstance(node, ast.AsyncFunctionDef)
            self.assertEqual(
                len(node.body),
                1,
                f"bot.py 的 {fn_name} 應為單行委派薄 wrapper",
            )
            stmt = node.body[0]
            self.assertIsInstance(stmt, ast.Expr)
            self.assertIsInstance(stmt.value, ast.Await)
            call = stmt.value.value
            self.assertIsInstance(call, ast.Call)
            self.assertIsInstance(call.func, ast.Attribute)
            self.assertIsInstance(call.func.value, ast.Name)
            self.assertEqual(call.func.value.id, "_admin_commands_mod")
            self.assertEqual(call.func.attr, fn_name)

        sentinel_bot = object()
        with (
            patch.object(bot_mod, "bot", sentinel_bot),
            patch.object(bot_mod, "SYNC_RANK_GLOBAL_COOLDOWN_SEC", 123.5),
        ):
            self.assertIs(admin_mod._get_bot(), sentinel_bot)
            self.assertEqual(admin_mod._get_sync_rank_global_cooldown_sec(), 123.5)

        with self.assertRaises(TypeError):
            admin_mod.install(get_bot=lambda: sentinel_bot)  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            admin_mod.install(get_sync_rank_global_cooldown_sec=lambda: 600.0)  # type: ignore[call-arg]

    def test_phase8_foundation_runtime_mixin_ownership_and_contracts(self) -> None:
        """Phase 8: 31 個新創投資執行期方法必須歸屬於 FoundationRuntimeMixin，符合 PEP 544 Protocol 契約且支援動態 monkeypatch。"""
        import asyncio
        import discord
        from typing import Any, Protocol
        from acgnbot import foundation_runtime as fr_mod
        from acgnbot.foundation_runtime import FoundationRuntimeMixin
        from acgnbot.protocols import BotHost

        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot

        # 1. MRO 與 Mixin 結構契約
        self.assertIn(FoundationRuntimeMixin, bot_cls.__mro__)
        self.assertIs(bot_cls.__mro__[1], discord.Client)
        self.assertEqual(FoundationRuntimeMixin.__bases__, (object,))
        self.assertNotIn("__init__", FoundationRuntimeMixin.__dict__)

        expected_methods = (
            "_load_tracked_foundations",
            "_save_tracked_foundations",
            "_persist_tracked_foundation",
            "_prune_expired_tracked_foundations",
            "_remove_tracked_foundation",
            "_ensure_foundation_end_task",
            "_reschedule_foundation_end_check",
            "schedule_foundation_end_check",
            "schedule_foundation_end_check_async",
            "_bootstrap_foundation_schedules",
            "_wait_and_check_foundation_result",
            "_on_realtime_foundation_added",
            "_handle_foundation_invest_settlement",
            "_get_foundation_invest_lock",
            "remove_foundation_invest_alert_locked",
            "_clean_foundation_invest_list",
            "_ensure_foundation_snapshot_state",
            "_load_foundation_invest_snapshots",
            "_save_foundation_invest_snapshots",
            "_load_foundation_invest_sub_baselines_from_db",
            "_save_foundation_invest_sub_baselines_to_db",
            "_upsert_foundation_invest_alert_with_baseline",
            "_record_foundation_invest_sub_baseline",
            "_prune_foundation_invest_sub_baselines",
            "_get_foundation_invest_sub_baselines",
            "_update_foundation_invest_snapshot",
            "_remove_foundation_invest_snapshot",
            "_flush_dirty_foundation_invest_snapshots",
            "_restore_foundation_invest_snapshots_for_realtime",
            "_retry_foundation_invest_snapshots_if_needed",
            "_on_realtime_foundation_changed",
        )
        self.assertEqual(len(expected_methods), 31)
        for name in expected_methods:
            self.assertIn(
                name,
                FoundationRuntimeMixin.__dict__,
                f"FoundationRuntimeMixin 缺少預期方法: {name}",
            )
            self.assertNotIn(
                name,
                bot_cls.__dict__,
                f"ACGNStockBot 不應再保留已抽離的方法: {name}",
            )
            self.assertTrue(hasattr(bot_cls, name), f"ACGNStockBot 應繼承方法: {name}")

        # 2. PEP 544 _FoundationRuntimeHost 靜態契約與 self.* 存取覆蓋驗證
        proto_tree = _parse_ast(ACGNBOT_DIR / "protocols.py")
        bothost_members: set[str] = set()
        for node in proto_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "BotHost":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        bothost_members.add(item.name)
                    elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        bothost_members.add(item.target.id)

        fr_tree = _parse_ast(ACGNBOT_DIR / "foundation_runtime.py")
        host_cls_node: ast.ClassDef | None = None
        for node in fr_tree.body:
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                for stmt in node.body:
                    if isinstance(stmt, ast.ClassDef) and stmt.name == "_FoundationRuntimeHost":
                        host_cls_node = stmt
        self.assertIsNotNone(
            host_cls_node,
            "foundation_runtime.py 須於 if TYPE_CHECKING 定義 _FoundationRuntimeHost Protocol",
        )
        assert host_cls_node is not None
        base_names = tuple(b.id for b in host_cls_node.bases if isinstance(b, ast.Name))
        self.assertEqual(
            base_names,
            ("BotHost", "Protocol"),
            f"_FoundationRuntimeHost 僅可繼承 (BotHost, Protocol): {base_names}",
        )

        host_mod = ast.Module(
            body=[
                ast.ImportFrom(
                    module="__future__",
                    names=[ast.alias(name="annotations")],
                    level=0,
                ),
                host_cls_node,
            ],
            type_ignores=[],
        )
        ast.fix_missing_locations(host_mod)
        host_ns: dict[str, Any] = {
            "Any": Any,
            "asyncio": asyncio,
            "BotHost": BotHost,
            "Protocol": Protocol,
        }
        exec(compile(host_mod, "<_FoundationRuntimeHost>", "exec"), host_ns)
        host_proto_cls = host_ns["_FoundationRuntimeHost"]
        self.assertTrue(issubclass(host_proto_cls, Protocol))

        def _norm_ann(ann: Any) -> str:
            if ann is inspect.Parameter.empty or ann is None:
                return ""
            if isinstance(ann, type):
                s = ann.__name__
            else:
                s = str(ann)
            return s.strip().replace(" ", "")

        host_mismatches: list[str] = []
        host_members: set[str] = set(bothost_members)
        for item in host_cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                host_members.add(item.name)
                p_raw = host_proto_cls.__dict__.get(item.name)
                r_raw = FoundationRuntimeMixin.__dict__.get(item.name)
                if r_raw is None:
                    host_mismatches.append(f"{item.name}: FoundationRuntimeMixin 找不到對應實作")
                    continue
                p_static = isinstance(p_raw, staticmethod)
                r_static = isinstance(r_raw, staticmethod)
                if p_static != r_static:
                    host_mismatches.append(f"{item.name}: staticmethod 不一致")
                p_fn = p_raw.__func__ if p_static else p_raw
                r_fn = r_raw.__func__ if r_static else r_raw
                if inspect.iscoroutinefunction(p_fn) != inspect.iscoroutinefunction(r_fn):
                    host_mismatches.append(f"{item.name}: async/sync 不一致")
                p_sig = inspect.signature(p_fn)
                r_sig = inspect.signature(r_fn)
                p_params = [
                    (
                        p.name,
                        p.kind,
                        "" if p.name == "self" else _norm_ann(p.annotation),
                        p.default is not inspect.Parameter.empty,
                        None if p.default is inspect.Parameter.empty else p.default,
                    )
                    for p in p_sig.parameters.values()
                ]
                r_params = [
                    (
                        p.name,
                        p.kind,
                        "" if p.name == "self" else _norm_ann(p.annotation),
                        p.default is not inspect.Parameter.empty,
                        None if p.default is inspect.Parameter.empty else p.default,
                    )
                    for p in r_sig.parameters.values()
                ]
                if p_params != r_params:
                    host_mismatches.append(f"{item.name}: 參數簽名或型別不一致 (Protocol={p_sig}, runtime={r_sig})")
                if _norm_ann(p_sig.return_annotation) != _norm_ann(r_sig.return_annotation):
                    host_mismatches.append(
                        f"{item.name}: 回傳型別不一致 (Protocol={p_sig.return_annotation!r}, runtime={r_sig.return_annotation!r})"
                    )
        self.assertEqual(
            host_mismatches,
            [],
            f"_FoundationRuntimeHost 與 FoundationRuntimeMixin 簽名不一致: {host_mismatches}",
        )

        untyped_self_methods: list[str] = []
        uncovered_self_attrs: set[str] = set()
        for node in fr_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "FoundationRuntimeMixin":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        is_static = any(
                            isinstance(d, ast.Name) and d.id == "staticmethod"
                            for d in item.decorator_list
                        )
                        if not is_static:
                            first_arg = item.args.args[0] if item.args.args else None
                            ann_name = (
                                first_arg.annotation.id
                                if first_arg is not None and isinstance(first_arg.annotation, ast.Name)
                                else None
                            )
                            if ann_name not in {"_FoundationRuntimeHost", "BotHost"}:
                                untyped_self_methods.append(item.name)
                        for sub in ast.walk(item):
                            if (
                                isinstance(sub, ast.Attribute)
                                and isinstance(sub.value, ast.Name)
                                and sub.value.id == "self"
                                and sub.attr not in host_members
                            ):
                                uncovered_self_attrs.add(sub.attr)
                            elif (
                                isinstance(sub, ast.Call)
                                and isinstance(sub.func, ast.Name)
                                and sub.func.id == "getattr"
                                and len(sub.args) >= 2
                                and isinstance(sub.args[0], ast.Name)
                                and sub.args[0].id == "self"
                                and isinstance(sub.args[1], ast.Constant)
                                and isinstance(sub.args[1].value, str)
                                and sub.args[1].value not in host_members
                            ):
                                uncovered_self_attrs.add(sub.args[1].value)
        self.assertEqual(
            untyped_self_methods,
            [],
            f"FoundationRuntimeMixin 實例方法缺少 _FoundationRuntimeHost 型別標註: {untyped_self_methods}",
        )
        self.assertEqual(
            sorted(uncovered_self_attrs),
            [],
            f"FoundationRuntimeMixin 存在未宣告於 BotHost/_FoundationRuntimeHost 的 self 成員: {sorted(uncovered_self_attrs)}",
        )

        # 3. 動態委派相容性：monkeypatch bot._resolve_foundation_user_names 必須即時生效
        async def _fake_resolve(uids: set[str]) -> dict[str, str]:
            return {u: f"patched:{u}" for u in uids}

        with patch.object(bot_mod, "_resolve_foundation_user_names", side_effect=_fake_resolve):
            resolved = asyncio.run(fr_mod._resolve_foundation_user_names({"u1"}))
        self.assertEqual(resolved, {"u1": "patched:u1"})


    def test_phase9_museum_sync_and_commands_ownership_and_contracts(self) -> None:
        """Phase 9: 17 個博物館同步方法與 7 個季報／博物館指令必須歸屬於新模組，符合 PEP 544 Protocol 與動態注入契約。"""
        import asyncio
        import discord
        from typing import Any, Protocol
        from acgnbot import museum_commands as mc_mod
        from acgnbot import museum_sync as ms_mod
        from acgnbot.museum_sync import MuseumSyncMixin
        from acgnbot.protocols import BotHost

        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot

        # 1. MuseumSyncMixin MRO 與結構契約
        self.assertIn(MuseumSyncMixin, bot_cls.__mro__)
        self.assertIs(bot_cls.__mro__[1], discord.Client)
        self.assertEqual(MuseumSyncMixin.__bases__, (object,))
        self.assertNotIn("__init__", MuseumSyncMixin.__dict__)

        expected_sync_methods = (
            "_migrate_legacy_museum_baseline",
            "_get_museum_cache_lock",
            "_preload_museum_rounds",
            "get_verified_museum_rounds",
            "is_museum_prefetch_running",
            "start_museum_prefetch",
            "_run_museum_disk_prefetch",
            "_load_verified_museum_round_keys",
            "_save_verified_museum_round_keys",
            "_load_silent_museum_baseline_keys",
            "_save_silent_museum_baseline_keys",
            "_load_pending_museum_announcements",
            "_serialize_pending_museum_announcements",
            "_save_pending_museum_announcements",
            "_complete_announced_museum_round",
            "_flush_pending_museum_announcement",
            "_check_and_run_museum_refresh",
        )
        self.assertEqual(len(expected_sync_methods), 17)
        for name in expected_sync_methods:
            self.assertIn(name, MuseumSyncMixin.__dict__, f"MuseumSyncMixin 缺少預期方法: {name}")
            self.assertNotIn(name, bot_cls.__dict__, f"ACGNStockBot 不應再保留已抽離的方法: {name}")
            self.assertTrue(hasattr(bot_cls, name), f"ACGNStockBot 應繼承方法: {name}")

        # 2. PEP 544 _MuseumSyncHost 靜態契約與 self.* 存取覆蓋驗證
        proto_tree = _parse_ast(ACGNBOT_DIR / "protocols.py")
        bothost_members: set[str] = set()
        for node in proto_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "BotHost":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        bothost_members.add(item.name)
                    elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        bothost_members.add(item.target.id)

        ms_tree = _parse_ast(ACGNBOT_DIR / "museum_sync.py")
        host_cls_node: ast.ClassDef | None = None
        for node in ms_tree.body:
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                for stmt in node.body:
                    if isinstance(stmt, ast.ClassDef) and stmt.name == "_MuseumSyncHost":
                        host_cls_node = stmt
        self.assertIsNotNone(host_cls_node, "museum_sync.py 須於 if TYPE_CHECKING 定義 _MuseumSyncHost Protocol")
        assert host_cls_node is not None
        base_names = tuple(b.id for b in host_cls_node.bases if isinstance(b, ast.Name))
        self.assertEqual(base_names, ("BotHost", "Protocol"))

        host_mod = ast.Module(
            body=[
                ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
                host_cls_node,
            ],
            type_ignores=[],
        )
        ast.fix_missing_locations(host_mod)
        host_ns: dict[str, Any] = {
            "Any": Any,
            "asyncio": asyncio,
            "BotHost": BotHost,
            "Protocol": Protocol,
        }
        exec(compile(host_mod, "<_MuseumSyncHost>", "exec"), host_ns)
        host_proto_cls = host_ns["_MuseumSyncHost"]
        self.assertTrue(issubclass(host_proto_cls, Protocol))

        def _norm_ann(ann: Any) -> str:
            if ann is inspect.Parameter.empty or ann is None:
                return ""
            s = ann.__name__ if isinstance(ann, type) else str(ann)
            return s.strip().replace(" ", "")

        host_mismatches: list[str] = []
        host_members: set[str] = set(bothost_members)
        for item in host_cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                host_members.add(item.name)
                p_raw = host_proto_cls.__dict__.get(item.name)
                r_raw = MuseumSyncMixin.__dict__.get(item.name)
                if r_raw is None:
                    host_mismatches.append(f"{item.name}: MuseumSyncMixin 找不到對應實作")
                    continue
                p_static = isinstance(p_raw, staticmethod)
                r_static = isinstance(r_raw, staticmethod)
                if p_static != r_static:
                    host_mismatches.append(f"{item.name}: staticmethod 不一致")
                p_fn = p_raw.__func__ if p_static else p_raw
                r_fn = r_raw.__func__ if r_static else r_raw
                if inspect.iscoroutinefunction(p_fn) != inspect.iscoroutinefunction(r_fn):
                    host_mismatches.append(f"{item.name}: async/sync 不一致")
                p_sig = inspect.signature(p_fn)
                r_sig = inspect.signature(r_fn)
                p_params = [
                    (
                        p.name,
                        p.kind,
                        "" if p.name == "self" else _norm_ann(p.annotation),
                        p.default is not inspect.Parameter.empty,
                        None if p.default is inspect.Parameter.empty else p.default,
                    )
                    for p in p_sig.parameters.values()
                ]
                r_params = [
                    (
                        p.name,
                        p.kind,
                        "" if p.name == "self" else _norm_ann(p.annotation),
                        p.default is not inspect.Parameter.empty,
                        None if p.default is inspect.Parameter.empty else p.default,
                    )
                    for p in r_sig.parameters.values()
                ]
                if p_params != r_params:
                    host_mismatches.append(f"{item.name}: 參數簽名或型別不一致 (Protocol={p_sig}, runtime={r_sig})")
                if _norm_ann(p_sig.return_annotation) != _norm_ann(r_sig.return_annotation):
                    host_mismatches.append(
                        f"{item.name}: 回傳型別不一致 (Protocol={p_sig.return_annotation!r}, runtime={r_sig.return_annotation!r})"
                    )
        self.assertEqual(host_mismatches, [], f"_MuseumSyncHost 與 MuseumSyncMixin 簽名不一致: {host_mismatches}")

        untyped_self_methods: list[str] = []
        uncovered_self_attrs: set[str] = set()
        for node in ms_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "MuseumSyncMixin":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        is_static = any(
                            isinstance(d, ast.Name) and d.id == "staticmethod"
                            for d in item.decorator_list
                        )
                        if not is_static:
                            first_arg = item.args.args[0] if item.args.args else None
                            ann_name = (
                                first_arg.annotation.id
                                if first_arg is not None and isinstance(first_arg.annotation, ast.Name)
                                else None
                            )
                            if ann_name not in {"_MuseumSyncHost", "BotHost"}:
                                untyped_self_methods.append(item.name)
                        for sub in ast.walk(item):
                            if (
                                isinstance(sub, ast.Attribute)
                                and isinstance(sub.value, ast.Name)
                                and sub.value.id == "self"
                                and sub.attr not in host_members
                            ):
                                uncovered_self_attrs.add(sub.attr)
                            elif (
                                isinstance(sub, ast.Call)
                                and isinstance(sub.func, ast.Name)
                                and sub.func.id == "getattr"
                                and len(sub.args) >= 2
                                and isinstance(sub.args[0], ast.Name)
                                and sub.args[0].id == "self"
                                and isinstance(sub.args[1], ast.Constant)
                                and isinstance(sub.args[1].value, str)
                                and sub.args[1].value not in host_members
                            ):
                                uncovered_self_attrs.add(sub.args[1].value)
        self.assertEqual(untyped_self_methods, [], f"MuseumSyncMixin 實例方法缺少 _MuseumSyncHost 型別標註: {untyped_self_methods}")
        self.assertEqual(sorted(uncovered_self_attrs), [], f"MuseumSyncMixin 存在未宣告於 BotHost/_MuseumSyncHost 的 self 成員: {sorted(uncovered_self_attrs)}")

        # 3. 6 個歷史博物館指令歸屬於 acgnbot.museum_commands，且 bot.py 僅保留單行薄 wrapper（cmd_season_report 歸屬於 user_commands）
        expected_cmd_names = (
            "cmd_museum_top3",
            "cmd_museum_stock",
            "cmd_museum_player",
            "cmd_museum_history",
            "cmd_museum_career",
            "cmd_museum_gacha",
        )
        self.assertEqual(len(expected_cmd_names), 6)
        self.assertFalse(hasattr(mc_mod, "cmd_season_report"))
        for name in expected_cmd_names:
            obj = getattr(mc_mod, name, None)
            self.assertIsNotNone(obj, f"acgnbot.museum_commands 缺少指令實作: {name}")
            self.assertEqual(getattr(obj, "__module__", None), "acgnbot.museum_commands")

        bot_tree = _parse_ast(REPO_ROOT / "bot.py")
        top_funcs = {
            node.name: node
            for node in bot_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        for fn_name in expected_cmd_names:
            node = top_funcs.get(fn_name)
            self.assertIsNotNone(node, f"bot.py 應保留薄 wrapper: {fn_name}")
            self.assertIsInstance(node, ast.AsyncFunctionDef)
            self.assertEqual(len(node.body), 1, f"bot.py 的 {fn_name} 應為單行委派薄 wrapper")
            stmt = node.body[0]
            self.assertIsInstance(stmt, ast.Expr)
            self.assertIsInstance(stmt.value, ast.Await)
            call = stmt.value.value
            self.assertIsInstance(call, ast.Call)
            self.assertIsInstance(call.func, ast.Attribute)
            self.assertIsInstance(call.func.value, ast.Name)
            self.assertEqual(call.func.value.id, "_museum_commands_mod")
            self.assertEqual(call.func.attr, fn_name)

        # 4. 動態注入與 monkeypatch 相容性驗證，以及 install() 必填參數防呆
        sentinel_bot = object()
        sentinel_embeds = ["patched_embed"]
        sentinel_view = object()
        with (
            patch.object(bot_mod, "bot", sentinel_bot),
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=sentinel_embeds),
            patch.object(bot_mod, "MuseumTop3View", return_value=sentinel_view),
            patch.object(bot_mod, "MUSEUM_PREFETCH_ENABLED", False),
            patch.object(bot_mod, "MUSEUM_PREFETCH_DELAY_SEC", 9.5),
            patch.object(bot_mod, "MUSEUM_SITES_CHECK_HOURS", 12),
        ):
            self.assertIs(mc_mod._get_bot(), sentinel_bot)
            self.assertIs(ms_mod._build_museum_top3_embeds(), sentinel_embeds)
            self.assertIs(ms_mod._museum_top3_view_cls(), sentinel_view)
            self.assertIs(mc_mod._build_museum_top3_embeds(), sentinel_embeds)
            self.assertIs(mc_mod._museum_top3_view_cls(), sentinel_view)
            self.assertFalse(ms_mod._get_museum_prefetch_enabled())
            self.assertEqual(ms_mod._get_museum_prefetch_delay_sec(), 9.5)
            self.assertEqual(ms_mod._get_museum_sites_check_hours(), 12)

        with self.assertRaises(TypeError):
            ms_mod.install(build_museum_top3_embeds=lambda *a, **k: [])  # type: ignore[call-arg]
        with self.assertRaises(TypeError):
            mc_mod.install(get_bot=lambda: sentinel_bot)  # type: ignore[call-arg]


    def test_phase10_ddp_health_and_round_scheduler_ownership_and_contracts(self) -> None:
        """Phase 10: 13 個 DDP 健康監控方法與 5 個賽季排程方法必須歸屬於對應 Mixin，符合 PEP 544 Protocol 與動態注入契約。"""
        import asyncio
        import discord
        from typing import Any, Protocol
        from acgnbot import round_scheduler as rs_mod
        from acgnbot.ddp_health import DDPHealthMixin
        from acgnbot.protocols import BotHost
        from acgnbot.round_scheduler import RoundSchedulerMixin

        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot

        proto_tree = _parse_ast(ACGNBOT_DIR / "protocols.py")
        bothost_members: set[str] = set()
        for node in proto_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "BotHost":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        bothost_members.add(item.name)
                    elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        bothost_members.add(item.target.id)

        def _norm_ann(ann: Any) -> str:
            if ann is inspect.Parameter.empty or ann is None:
                return ""
            s = ann.__name__ if isinstance(ann, type) else str(ann)
            return s.strip().replace(" ", "")

        def _verify_mixin(
            mixin_cls: type,
            rel_file: str,
            host_proto_name: str,
            expected_methods: tuple[str, ...],
        ) -> None:
            self.assertIn(mixin_cls, bot_cls.__mro__)
            self.assertIs(bot_cls.__mro__[1], discord.Client)
            self.assertEqual(mixin_cls.__bases__, (object,))
            self.assertNotIn("__init__", mixin_cls.__dict__)

            for name in expected_methods:
                self.assertIn(name, mixin_cls.__dict__, f"{mixin_cls.__name__} 缺少預期方法: {name}")
                self.assertNotIn(name, bot_cls.__dict__, f"ACGNStockBot 不應再保留已抽離的方法: {name}")
                self.assertTrue(hasattr(bot_cls, name), f"ACGNStockBot 應繼承方法: {name}")

            mod_tree = _parse_ast(ACGNBOT_DIR / rel_file)
            host_cls_node: ast.ClassDef | None = None
            for node in mod_tree.body:
                if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                    for stmt in node.body:
                        if isinstance(stmt, ast.ClassDef) and stmt.name == host_proto_name:
                            host_cls_node = stmt
            self.assertIsNotNone(host_cls_node, f"{rel_file} 須於 if TYPE_CHECKING 定義 {host_proto_name} Protocol")
            assert host_cls_node is not None
            base_names = tuple(b.id for b in host_cls_node.bases if isinstance(b, ast.Name))
            self.assertEqual(base_names, ("BotHost", "Protocol"))

            host_mod = ast.Module(
                body=[
                    ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
                    host_cls_node,
                ],
                type_ignores=[],
            )
            ast.fix_missing_locations(host_mod)
            host_ns: dict[str, Any] = {
                "Any": Any,
                "asyncio": asyncio,
                "BotHost": BotHost,
                "Protocol": Protocol,
            }
            exec(compile(host_mod, f"<{host_proto_name}>", "exec"), host_ns)
            host_proto_cls = host_ns[host_proto_name]
            self.assertTrue(issubclass(host_proto_cls, Protocol))

            host_mismatches: list[str] = []
            host_members: set[str] = set(bothost_members)
            for item in host_cls_node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    host_members.add(item.name)
                    p_raw = host_proto_cls.__dict__.get(item.name)
                    r_raw = mixin_cls.__dict__.get(item.name)
                    if r_raw is None:
                        host_mismatches.append(f"{item.name}: {mixin_cls.__name__} 找不到對應實作")
                        continue
                    p_static = isinstance(p_raw, staticmethod)
                    r_static = isinstance(r_raw, staticmethod)
                    if p_static != r_static:
                        host_mismatches.append(f"{item.name}: staticmethod 不一致")
                    p_fn = p_raw.__func__ if p_static else p_raw
                    r_fn = r_raw.__func__ if r_static else r_raw
                    if inspect.iscoroutinefunction(p_fn) != inspect.iscoroutinefunction(r_fn):
                        host_mismatches.append(f"{item.name}: async/sync 不一致")
                    p_sig = inspect.signature(p_fn)
                    r_sig = inspect.signature(r_fn)
                    p_params = [
                        (
                            p.name,
                            p.kind,
                            "" if p.name == "self" else _norm_ann(p.annotation),
                            p.default is not inspect.Parameter.empty,
                            None if p.default is inspect.Parameter.empty else p.default,
                        )
                        for p in p_sig.parameters.values()
                    ]
                    r_params = [
                        (
                            p.name,
                            p.kind,
                            "" if p.name == "self" else _norm_ann(p.annotation),
                            p.default is not inspect.Parameter.empty,
                            None if p.default is inspect.Parameter.empty else p.default,
                        )
                        for p in r_sig.parameters.values()
                    ]
                    if p_params != r_params:
                        host_mismatches.append(f"{item.name}: 參數簽名或型別不一致 (Protocol={p_sig}, runtime={r_sig})")
                    if _norm_ann(p_sig.return_annotation) != _norm_ann(r_sig.return_annotation):
                        host_mismatches.append(
                            f"{item.name}: 回傳型別不一致 (Protocol={p_sig.return_annotation!r}, runtime={r_sig.return_annotation!r})"
                        )
            self.assertEqual(host_mismatches, [], f"{host_proto_name} 與 {mixin_cls.__name__} 簽名不一致: {host_mismatches}")

            untyped_self_methods: list[str] = []
            uncovered_self_attrs: set[str] = set()
            for node in mod_tree.body:
                if isinstance(node, ast.ClassDef) and node.name == mixin_cls.__name__:
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            is_static = any(
                                isinstance(d, ast.Name) and d.id == "staticmethod"
                                for d in item.decorator_list
                            )
                            if not is_static:
                                first_arg = item.args.args[0] if item.args.args else None
                                ann_name = (
                                    first_arg.annotation.id
                                    if first_arg is not None and isinstance(first_arg.annotation, ast.Name)
                                    else None
                                )
                                if ann_name not in {host_proto_name, "BotHost"}:
                                    untyped_self_methods.append(item.name)
                            for sub in ast.walk(item):
                                if (
                                    isinstance(sub, ast.Attribute)
                                    and isinstance(sub.value, ast.Name)
                                    and sub.value.id == "self"
                                    and sub.attr not in host_members
                                ):
                                    uncovered_self_attrs.add(sub.attr)
                                elif (
                                    isinstance(sub, ast.Call)
                                    and isinstance(sub.func, ast.Name)
                                    and sub.func.id == "getattr"
                                    and len(sub.args) >= 2
                                    and isinstance(sub.args[0], ast.Name)
                                    and sub.args[0].id == "self"
                                    and isinstance(sub.args[1], ast.Constant)
                                    and isinstance(sub.args[1].value, str)
                                    and sub.args[1].value not in host_members
                                ):
                                    uncovered_self_attrs.add(sub.args[1].value)
            self.assertEqual(untyped_self_methods, [], f"{mixin_cls.__name__} 實例方法缺少 {host_proto_name} 型別標註: {untyped_self_methods}")
            self.assertEqual(sorted(uncovered_self_attrs), [], f"{mixin_cls.__name__} 存在未宣告於 BotHost/{host_proto_name} 的 self 成員: {sorted(uncovered_self_attrs)}")

        ddp_methods = (
            "_on_realtime_connection_state",
            "_calc_ddp_sync_timeout_sec",
            "_cancel_ddp_disconnect_grace_task",
            "reschedule_ddp_disconnect_grace_timer",
            "_is_ddp_recovery_valid",
            "_send_ddp_recovery_notice",
            "_send_deferred_ddp_recovery_notice",
            "_ddp_disconnect_grace_worker",
            "_dispatch_ddp_disconnect_alert",
            "_check_ddp_sync_watchdog",
            "_on_rate_limited",
            "ddp_sync_watchdog_loop",
            "before_ddp_sync_watchdog",
        )
        self.assertEqual(len(ddp_methods), 13)
        _verify_mixin(DDPHealthMixin, "ddp_health.py", "_DDPHealthHost", ddp_methods)

        round_methods = (
            "_compute_next_round_wake",
            "_establish_post_round_baseline_backup",
            "_sync_round_state_once",
            "_flush_pending_new_round_unsub_notices",
            "_run_round_scheduler",
        )
        self.assertEqual(len(round_methods), 5)
        _verify_mixin(RoundSchedulerMixin, "round_scheduler.py", "_RoundSchedulerHost", round_methods)

        # 驗證 ddp_sync_watchdog_loop 仍固定為 30 秒且不受 /set_intervals 覆寫
        self.assertEqual(getattr(DDPHealthMixin.ddp_sync_watchdog_loop, "seconds", None), 30)

        # 驗證 RoundSchedulerMixin 動態讀取 MUSEUM_SITES_CHECK_HOURS 與 install() 必填參數防呆
        with patch.object(bot_mod, "MUSEUM_SITES_CHECK_HOURS", 18):
            self.assertEqual(rs_mod._get_museum_sites_check_hours(), 18)
        with self.assertRaises(TypeError):
            rs_mod.install()  # type: ignore[call-arg]


    def test_phase11_realtime_dispatcher_and_user_commands_ownership_and_contracts(self) -> None:
        """Phase 11: 33 個即時派發方法歸屬於 RealtimeDispatcherMixin；35 個玩家指令、5 個右鍵選單與 2 個輔助符號歸屬於 acgnbot.user_commands。"""
        import asyncio
        import discord
        from typing import Any, Protocol
        from acgnbot import user_commands as uc_mod
        from acgnbot.protocols import BotHost
        from acgnbot.realtime_dispatcher import RealtimeDispatcherMixin

        bot_mod = _load_bot_module()
        bot_cls = bot_mod.ACGNStockBot

        # 1. RealtimeDispatcherMixin MRO 與結構契約
        self.assertIn(RealtimeDispatcherMixin, bot_cls.__mro__)
        self.assertIs(bot_cls.__mro__[1], discord.Client)
        self.assertEqual(RealtimeDispatcherMixin.__bases__, (object,))
        self.assertNotIn("__init__", RealtimeDispatcherMixin.__dict__)

        expected_rt_methods = (
            "_retry_pending_deliveries",
            "scheduled_push_loop",
            "before_scheduled_push",
            "vip_watch_loop",
            "before_vip_watch",
            "_on_realtime_company_changed",
            "_on_realtime_company_changed_locked",
            "_load_log_watermarks",
            "_save_log_watermarks",
            "_record_log_watermark",
            "_record_subscriber_start_watermarks",
            "_order_passes_sub_start_watermark",
            "_trade_passes_sub_start_watermark",
            "_load_market_begins",
            "_save_market_begins",
            "_merge_market_begins",
            "_on_realtime_log_ready",
            "_send_catchup_overflow_summary",
            "_get_user_delivery_locks",
            "add_user_to_blacklist_and_sync",
            "_send_channel_notification",
            "_get_delivery_lock",
            "_deliver_to_channel",
            "_on_realtime_order_added",
            "_on_realtime_trade_added",
            "_dispatch_market_event_notice",
            "_get_market_window_leads",
            "_install_market_window_reminder_tasks",
            "_schedule_market_window_reminder",
            "_schedule_market_window_reminder_async",
            "reschedule_market_window_reminders",
            "reschedule_market_window_reminders_async",
            "_on_realtime_variable_changed",
        )
        self.assertEqual(len(expected_rt_methods), 33)
        for name in expected_rt_methods:
            self.assertIn(name, RealtimeDispatcherMixin.__dict__, f"RealtimeDispatcherMixin 缺少預期方法: {name}")
            self.assertNotIn(name, bot_cls.__dict__, f"ACGNStockBot 不應再保留已抽離的方法: {name}")
            self.assertTrue(hasattr(bot_cls, name), f"ACGNStockBot 應繼承方法: {name}")

        # 2. PEP 544 _RealtimeDispatcherHost 靜態契約與 self.* 存取覆蓋驗證
        proto_tree = _parse_ast(ACGNBOT_DIR / "protocols.py")
        bothost_members: set[str] = set()
        for node in proto_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "BotHost":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        bothost_members.add(item.name)
                    elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        bothost_members.add(item.target.id)

        rt_tree = _parse_ast(ACGNBOT_DIR / "realtime_dispatcher.py")
        host_cls_node: ast.ClassDef | None = None
        for node in rt_tree.body:
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
                for stmt in node.body:
                    if isinstance(stmt, ast.ClassDef) and stmt.name == "_RealtimeDispatcherHost":
                        host_cls_node = stmt
        self.assertIsNotNone(host_cls_node, "realtime_dispatcher.py 須於 if TYPE_CHECKING 定義 _RealtimeDispatcherHost Protocol")
        assert host_cls_node is not None
        base_names = tuple(b.id for b in host_cls_node.bases if isinstance(b, ast.Name))
        self.assertEqual(base_names, ("BotHost", "Protocol"))

        host_mod = ast.Module(
            body=[
                ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0),
                host_cls_node,
            ],
            type_ignores=[],
        )
        ast.fix_missing_locations(host_mod)
        host_ns: dict[str, Any] = {
            "Any": Any,
            "asyncio": asyncio,
            "BotHost": BotHost,
            "Protocol": Protocol,
        }
        exec(compile(host_mod, "<_RealtimeDispatcherHost>", "exec"), host_ns)
        host_proto_cls = host_ns["_RealtimeDispatcherHost"]
        self.assertTrue(issubclass(host_proto_cls, Protocol))

        def _norm_ann(ann: Any) -> str:
            if ann is inspect.Parameter.empty or ann is None:
                return ""
            s = ann.__name__ if isinstance(ann, type) else str(ann)
            return s.strip().replace(" ", "")

        host_mismatches: list[str] = []
        host_members: set[str] = set(bothost_members)
        for item in host_cls_node.body:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                host_members.add(item.name)
                p_raw = host_proto_cls.__dict__.get(item.name)
                r_raw = RealtimeDispatcherMixin.__dict__.get(item.name)
                if r_raw is None:
                    host_mismatches.append(f"{item.name}: RealtimeDispatcherMixin 找不到對應實作")
                    continue
                p_static = isinstance(p_raw, staticmethod)
                r_static = isinstance(r_raw, staticmethod)
                if p_static != r_static:
                    host_mismatches.append(f"{item.name}: staticmethod 不一致")
                p_fn = p_raw.__func__ if p_static else p_raw
                r_fn = r_raw.__func__ if r_static else r_raw
                if inspect.iscoroutinefunction(p_fn) != inspect.iscoroutinefunction(r_fn):
                    host_mismatches.append(f"{item.name}: async/sync 不一致")
                p_sig = inspect.signature(p_fn)
                r_sig = inspect.signature(r_fn)
                p_params = [
                    (
                        p.name,
                        p.kind,
                        "" if p.name == "self" else _norm_ann(p.annotation),
                        p.default is not inspect.Parameter.empty,
                        None if p.default is inspect.Parameter.empty else p.default,
                    )
                    for p in p_sig.parameters.values()
                ]
                r_params = [
                    (
                        p.name,
                        p.kind,
                        "" if p.name == "self" else _norm_ann(p.annotation),
                        p.default is not inspect.Parameter.empty,
                        None if p.default is inspect.Parameter.empty else p.default,
                    )
                    for p in r_sig.parameters.values()
                ]
                if p_params != r_params:
                    host_mismatches.append(f"{item.name}: 參數簽名或型別不一致 (Protocol={p_sig}, runtime={r_sig})")
                if _norm_ann(p_sig.return_annotation) != _norm_ann(r_sig.return_annotation):
                    host_mismatches.append(
                        f"{item.name}: 回傳型別不一致 (Protocol={p_sig.return_annotation!r}, runtime={r_sig.return_annotation!r})"
                    )
        self.assertEqual(host_mismatches, [], f"_RealtimeDispatcherHost 與 RealtimeDispatcherMixin 簽名不一致: {host_mismatches}")

        untyped_self_methods: list[str] = []
        uncovered_self_attrs: set[str] = set()
        for node in rt_tree.body:
            if isinstance(node, ast.ClassDef) and node.name == "RealtimeDispatcherMixin":
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        is_static = any(
                            isinstance(d, ast.Name) and d.id == "staticmethod"
                            for d in item.decorator_list
                        )
                        if not is_static:
                            first_arg = item.args.args[0] if item.args.args else None
                            ann_name = (
                                first_arg.annotation.id
                                if first_arg is not None and isinstance(first_arg.annotation, ast.Name)
                                else None
                            )
                            if ann_name not in {"_RealtimeDispatcherHost", "BotHost"}:
                                untyped_self_methods.append(item.name)
                        for sub in ast.walk(item):
                            if (
                                isinstance(sub, ast.Attribute)
                                and isinstance(sub.value, ast.Name)
                                and sub.value.id == "self"
                                and sub.attr not in host_members
                            ):
                                uncovered_self_attrs.add(sub.attr)
                            elif (
                                isinstance(sub, ast.Call)
                                and isinstance(sub.func, ast.Name)
                                and sub.func.id == "getattr"
                                and len(sub.args) >= 2
                                and isinstance(sub.args[0], ast.Name)
                                and sub.args[0].id == "self"
                                and isinstance(sub.args[1], ast.Constant)
                                and isinstance(sub.args[1].value, str)
                                and sub.args[1].value not in host_members
                            ):
                                uncovered_self_attrs.add(sub.args[1].value)
        self.assertEqual(untyped_self_methods, [], f"RealtimeDispatcherMixin 實例方法缺少 _RealtimeDispatcherHost 型別標註: {untyped_self_methods}")
        self.assertEqual(sorted(uncovered_self_attrs), [], f"RealtimeDispatcherMixin 存在未宣告於 BotHost/_RealtimeDispatcherHost 的 self 成員: {sorted(uncovered_self_attrs)}")

        # 3. 35 個使用者斜線指令、5 個右鍵選單與 2 個輔助符號歸屬於 acgnbot.user_commands
        expected_user_cmds = (
            "cmd_season_report",
            "cmd_chart",
            "cmd_stock",
            "cmd_bind",
            "cmd_unbind",
            "cmd_set_display_name",
            "cmd_me",
            "cmd_dividends",
            "cmd_vip_plan",
            "cmd_player",
            "cmd_user_add",
            "cmd_user_remove",
            "cmd_sub_schedule",
            "cmd_unsub_schedule",
            "cmd_sub_price",
            "cmd_unsub_price",
            "cmd_sub_target",
            "cmd_unsub_target",
            "cmd_sub_orders",
            "cmd_unsub_orders",
            "cmd_foundations",
            "cmd_sub_foundation",
            "cmd_unsub_foundation",
            "cmd_sub_foundation_invest",
            "cmd_unsub_foundation_invest",
            "cmd_sub_trades",
            "cmd_unsub_trades",
            "cmd_market_events",
            "cmd_sub_market_events",
            "cmd_unsub_market_events",
            "cmd_sub_vip",
            "cmd_unsub_vip",
            "cmd_unsubscribe",
            "cmd_help",
            "cmd_subscriptions",
            "ctx_parse_acgn_links",
            "ctx_lookup_player_profile",
            "ctx_manage_member_channel_subs",
            "ctx_view_message_chart",
            "ctx_quick_subscribe_message_target",
        )
        self.assertEqual(len(expected_user_cmds), 40)
        for name in expected_user_cmds:
            obj = getattr(uc_mod, name, None)
            self.assertIsNotNone(obj, f"acgnbot.user_commands 缺少指令實作: {name}")
            self.assertEqual(getattr(obj, "__module__", None), "acgnbot.user_commands")

        for helper_name in ("_extract_message_acgn_target", "QuickSubscribeCompanyView"):
            obj = getattr(uc_mod, helper_name, None)
            self.assertIsNotNone(obj, f"acgnbot.user_commands 缺少輔助符號: {helper_name}")
            self.assertEqual(getattr(obj, "__module__", None), "acgnbot.user_commands")
            self.assertIs(getattr(bot_mod, helper_name), obj, f"bot.py 應直接 re-export {helper_name}")

        bot_tree = _parse_ast(REPO_ROOT / "bot.py")
        top_funcs = {
            node.name: node
            for node in bot_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        top_classes = {node.name for node in bot_tree.body if isinstance(node, ast.ClassDef)}
        self.assertNotIn("_extract_message_acgn_target", top_funcs)
        self.assertNotIn("QuickSubscribeCompanyView", top_classes)
        self.assertIn("_global_view_interaction_check", top_funcs)
        self.assertIn("on_app_command_error", top_funcs)

        for fn_name in expected_user_cmds:
            node = top_funcs.get(fn_name)
            self.assertIsNotNone(node, f"bot.py 應保留薄 wrapper: {fn_name}")
            self.assertIsInstance(node, ast.AsyncFunctionDef)
            self.assertEqual(len(node.body), 1, f"bot.py 的 {fn_name} 應為單行委派薄 wrapper")
            stmt = node.body[0]
            self.assertIsInstance(stmt, ast.Expr)
            self.assertIsInstance(stmt.value, ast.Await)
            call = stmt.value.value
            self.assertIsInstance(call, ast.Call)
            self.assertIsInstance(call.func, ast.Attribute)
            self.assertIsInstance(call.func.value, ast.Name)
            self.assertEqual(call.func.value.id, "_user_commands_mod")
            self.assertEqual(call.func.attr, fn_name)

        # 4. 動態注入與 monkeypatch 相容性驗證，以及 install() 必填參數防呆
        sentinel_bot = object()

        async def _fake_resolve(uids: set[str]) -> dict[str, str]:
            return {u: f"uc:{u}" for u in uids}

        with (
            patch.object(bot_mod, "bot", sentinel_bot),
            patch.object(bot_mod, "_resolve_foundation_user_names", side_effect=_fake_resolve),
        ):
            self.assertIs(uc_mod._get_bot(), sentinel_bot)
            self.assertEqual(asyncio.run(uc_mod._resolve_foundation_user_names({"u1"})), {"u1": "uc:u1"})

        with self.assertRaises(TypeError):
            uc_mod.install(get_bot=lambda: sentinel_bot)  # type: ignore[call-arg]

        # 5. _extract_message_acgn_target 保留 docstring 且具顯式網址或 catalog 時不提前呼叫 _get_bot()
        self.assertTrue(bool(uc_mod._extract_message_acgn_target.__doc__))
        import types
        fake_msg = types.SimpleNamespace(
            content="https://acgn-stock.com/company/detail/comp_doc_test",
            embeds=[],
        )
        with patch.object(uc_mod, "_get_bot", side_effect=AssertionError("should not call _get_bot")):
            self.assertEqual(
                uc_mod._extract_message_acgn_target(fake_msg),  # type: ignore[arg-type]
                ("company", "comp_doc_test"),
            )
            fake_text_msg = types.SimpleNamespace(content="看看 測試公司A 走勢", embeds=[])
            self.assertEqual(
                uc_mod._extract_message_acgn_target(
                    fake_text_msg,  # type: ignore[arg-type]
                    company_catalog=[{"_id": "cid_a", "companyName": "測試公司A"}],
                ),
                ("company", "cid_a"),
            )


if __name__ == "__main__":
    unittest.main()
