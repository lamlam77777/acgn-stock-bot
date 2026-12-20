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
    ("sub_orders", "cmd_sub_orders", ("interaction", "company", "order_type")),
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


def _is_type_checking_guard(test: ast.expr) -> bool:
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return True
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return True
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

    @staticmethod
    def _find_disallowed_protocol_runtime_imports(tree: ast.AST) -> list[str]:
        violations: list[str] = []

        def _visit_node(node: ast.AST, in_tc: bool = False) -> None:
            if isinstance(node, ast.If) and _is_type_checking_guard(node.test):
                for child in node.body:
                    _visit_node(child, in_tc=True)
                for child in node.orelse:
                    _visit_node(child, in_tc=in_tc)
                return
            if not in_tc:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name != "typing":
                            violations.append(f"L{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.module == "__future__":
                        if not any(a.name == "annotations" for a in node.names):
                            violations.append(f"L{node.lineno}: from __future__ import ...")
                    elif node.module != "typing":
                        violations.append(f"L{node.lineno}: from {node.module} import ...")
            for child in ast.iter_child_nodes(node):
                _visit_node(child, in_tc=in_tc)

        _visit_node(tree)
        return violations

    def test_protocols_module_pure_type_checking_zero_runtime_deps(self) -> None:
        # 自我檢測：函式／控制流內的執行期外部匯入必須被攔截，TYPE_CHECKING 與 typing 須放行
        sample = ast.parse(
            "from __future__ import annotations\n"
            "from typing import TYPE_CHECKING, Protocol\n"
            "if TYPE_CHECKING:\n"
            "    import discord\n"
            "def helper():\n"
            "    import discord\n"
            "    from storage import Storage\n"
        )
        self.assertEqual(len(self._find_disallowed_protocol_runtime_imports(sample)), 2)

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
        for node in tree.body:
            if isinstance(node, ast.If):
                self.assertTrue(_is_type_checking_guard(node.test), "protocols.py 頂層僅允許 if TYPE_CHECKING: 分支")

        violations = self._find_disallowed_protocol_runtime_imports(tree)
        self.assertEqual(violations, [], f"protocols.py 偵測到禁止的執行期匯入: {violations}")

    @staticmethod
    def _find_runtime_bot_imports(tree: ast.AST, rel: str) -> list[str]:
        violations: list[str] = []

        def _visit_node(node: ast.AST, in_tc: bool = False) -> None:
            if isinstance(node, ast.If) and _is_type_checking_guard(node.test):
                for child in node.body:
                    _visit_node(child, in_tc=True)
                for child in node.orelse:
                    _visit_node(child, in_tc=in_tc)
                return
            if not in_tc:
                if isinstance(node, ast.Import):
                    for a in node.names:
                        if a.name == "bot" or a.name.startswith("bot."):
                            violations.append(f"{rel}:{node.lineno} import {a.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.module == "bot" or (node.module and node.module.startswith("bot.")):
                        violations.append(f"{rel}:{node.lineno} from {node.module} import ...")
            for child in ast.iter_child_nodes(node):
                _visit_node(child, in_tc=in_tc)

        _visit_node(tree)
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

    def test_full_inheritance_chain_no_unexpected_shadowing(self) -> None:
        bot_mod = _load_bot_module()
        import discord

        bot_cls = bot_mod.ACGNStockBot
        client_mro_set = set(discord.Client.__mro__)
        mixins = [c for c in bot_cls.__mro__[1:] if c not in client_mro_set]

        client_attrs: set[str] = set()
        for c in discord.Client.__mro__:
            if c is object:
                continue
            for name in c.__dict__:
                if not (name.startswith("__") and name.endswith("__")):
                    client_attrs.add(name)

        bot_own_attrs = {
            name for name in bot_cls.__dict__
            if not (name.startswith("__") and name.endswith("__")) or name in {"__init__", "__aexit__"}
        }
        unexpected_bot_overrides = (bot_own_attrs & client_attrs) - ALLOWED_CLIENT_OVERRIDES
        self.assertEqual(
            unexpected_bot_overrides,
            set(),
            f"ACGNStockBot 出現未預期覆寫 discord.Client 的方法: {sorted(unexpected_bot_overrides)}",
        )

        seen_by_mixin: dict[str, str] = {}
        for mixin in mixins:
            self.assertNotIn("__init__", mixin.__dict__, f"Mixin {mixin.__name__} 不可定義 __init__")
            for name in mixin.__dict__:
                if name.startswith("__") and name.endswith("__"):
                    continue
                self.assertNotIn(
                    name,
                    client_attrs,
                    f"Mixin {mixin.__name__}.{name} 與 discord.Client 撞名",
                )
                self.assertNotIn(
                    name,
                    bot_own_attrs,
                    f"Mixin {mixin.__name__}.{name} 與 ACGNStockBot 同名，會被靜默遮蔽",
                )
                if name in seen_by_mixin:
                    self.fail(
                        f"Mixin 方法撞名: {mixin.__name__}.{name} 與 {seen_by_mixin[name]}.{name}"
                    )
                seen_by_mixin[name] = mixin.__name__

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

        for loop_name in EXPECTED_LOOPS:
            desc = getattr(bot_cls, loop_name, None)
            self.assertIsNotNone(desc, f"ACGNStockBot 缺少 Loop: {loop_name}")
            coro = getattr(desc, "coro", getattr(desc, "fn", None))
            self.assertTrue(callable(coro), f"{loop_name} 缺少可呼叫的 coro/fn")

        if hasattr(bot_cls.ddp_sync_watchdog_loop, "coro"):
            self.assertEqual(bot_cls.ddp_sync_watchdog_loop.seconds, 30)
            inst = bot_mod.bot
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


if __name__ == "__main__":
    unittest.main()
