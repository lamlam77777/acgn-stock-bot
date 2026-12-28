"""核心通知可靠性測試：DDP 佇列背壓、公司價格鎖、1 對 1 跨來源掛單配對。

可在無第三方套件的標準 Python（例如 GitHub Actions CI）環境下直接執行，
透過輕量 stub 載入真實的 ddp_client.py、bot.py 與 storage.py 進行驗證。
"""

from __future__ import annotations

import json

import asyncio
import os
import threading
import sys
import tempfile
import types
import unittest
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _try_import(mod_name: str) -> bool:
    try:
        __import__(mod_name)
        return True
    except ImportError:
        return False


def _install_minimal_stubs() -> None:
    """優先使用真實安裝的套件；僅在無第三方套件的離線環境注入最小相容 stub。"""
    if not _try_import("aiohttp"):
        aiohttp_mod = types.ModuleType("aiohttp")
        aiohttp_mod.ClientSession = object
        aiohttp_mod.ClientTimeout = lambda *a, **kw: None
        aiohttp_mod.ClientError = Exception
        sys.modules["aiohttp"] = aiohttp_mod

    if not _try_import("websockets"):
        ws_mod = types.ModuleType("websockets")
        ws_mod.__path__ = []  # type: ignore[attr-defined]
        ws_mod.connect = None

        ws_exc_mod = types.ModuleType("websockets.exceptions")

        class _StubConnectionClosed(Exception):
            def __init__(self, rcvd=None, sent=None, rcvd_then_sent=None) -> None:
                super().__init__("WebSocket connection closed")
                self.rcvd = rcvd
                self.sent = sent
                self.rcvd_then_sent = rcvd_then_sent

        class _StubConnectionClosedOK(_StubConnectionClosed):
            pass

        class _StubConnectionClosedError(_StubConnectionClosed):
            pass

        ws_exc_mod.ConnectionClosed = _StubConnectionClosed
        ws_exc_mod.ConnectionClosedOK = _StubConnectionClosedOK
        ws_exc_mod.ConnectionClosedError = _StubConnectionClosedError
        ws_mod.exceptions = ws_exc_mod
        ws_mod.ConnectionClosed = _StubConnectionClosed
        sys.modules["websockets"] = ws_mod
        sys.modules["websockets.exceptions"] = ws_exc_mod

    if not _try_import("dotenv"):
        dotenv_mod = types.ModuleType("dotenv")
        dotenv_mod.load_dotenv = lambda *a, **kw: False
        sys.modules["dotenv"] = dotenv_mod

    if not _try_import("discord"):
        def _passthrough_decorator(*args, **kwargs):
            def _wrap(fn):
                return fn
            return _wrap

        class _DummyColor:
            @staticmethod
            def from_rgb(r, g, b):
                return (r, g, b)

            @classmethod
            def brand_green(cls):
                return cls(0x57F287)
            def __init__(self, value: int = 0) -> None:
                self.value = value

            @classmethod
            def green(cls):
                return cls(0x2ECC71)

            @classmethod
            def red(cls):
                return cls(0xE74C3C)

            @classmethod
            def blue(cls):
                return cls(0x3498DB)

            @classmethod
            def gold(cls):
                return cls(0xF1C40F)

            @classmethod
            def orange(cls):
                return cls(0xE67E22)

            @classmethod
            def purple(cls):
                return cls(0x9B59B6)

            @classmethod
            def teal(cls):
                return cls(0x1ABC9C)

            @classmethod
            def dark_grey(cls):
                return cls(0x607D8B)

            @classmethod
            def light_grey(cls):
                return cls(0x979C9F)

            @classmethod
            def blurple(cls):
                return cls(0x5865F2)

        class _DummyEmbed:
            def __init__(self, title=None, description=None, url=None, color=None, colour=None, timestamp=None):
                self.title = title
                self.description = description
                self.url = url
                self.color = color or colour
                self.timestamp = timestamp
                self.fields = []
                self.footer = None
                self.image = types.SimpleNamespace(url=None)

            def add_field(self, *, name="", value="", inline=True):
                self.fields.append({"name": name, "value": value, "inline": inline})
                return self

            def set_field_at(self, index, *, name="", value="", inline=True):
                self.fields[index] = {"name": name, "value": value, "inline": inline}
                return self

            def set_footer(self, *, text="", icon_url=None):
                self.footer = {"text": text, "icon_url": icon_url}
                return self

            def set_thumbnail(self, *, url=""):
                self.thumbnail = types.SimpleNamespace(url=url)
                return self

            def set_image(self, *, url=""):
                self.image = types.SimpleNamespace(url=url)
                return self

            def set_author(self, *, name="", url=None, icon_url=None):
                return self

            def copy(self):
                e = _DummyEmbed(
                    title=self.title,
                    description=self.description,
                    url=self.url,
                    color=self.color,
                    timestamp=self.timestamp,
                )
                e.fields = [dict(f) for f in self.fields]
                e.footer = dict(self.footer) if self.footer else None
                return e

            def to_dict(self):
                d = {
                    "title": self.title,
                    "description": self.description,
                    "url": self.url,
                    "fields": list(self.fields),
                }
                if self.footer:
                    d["footer"] = dict(self.footer)
                return d

            @classmethod
            def from_dict(cls, d: dict):
                e = cls(title=d.get("title"), description=d.get("description"), url=d.get("url"))
                e.fields = [dict(f) for f in (d.get("fields") or [])]
                if d.get("footer"):
                    e.footer = dict(d["footer"])
                return e

        class _DummyClient:
            def __init__(self, *args, **kwargs):
                pass

        class _DummyView:
            def __init__(self, *args, **kwargs):
                self.children = []

            def add_item(self, item):
                if not hasattr(self, "children"):
                    self.children = []
                self.children.append(item)

            async def interaction_check(self, interaction):
                return True

        class _DummyModal:
            def __init__(self, *args, **kwargs):
                pass

            def __init_subclass__(cls, **kwargs):
                pass

        class _DummySelect:
            def __init__(self, *args, **kwargs):
                self.__dict__.update(kwargs)

        class _DummyButton:
            def __init__(self, *args, **kwargs):
                self.__dict__.update(kwargs)

        class _DummyTextInput:
            def __init__(self, *args, **kwargs):
                pass

        class _DummyButtonStyle:
            primary = 1
            secondary = 2
            success = 3
            danger = 4
            link = 5

        class _DummyTextStyle:
            short = 1
            paragraph = 2

        class _DummyAllowedMentions:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

        class _DummyIntents:
            @classmethod
            def default(cls):
                return cls()

        class _DummyChoice:
            def __init__(self, name="", value=None):
                self.name = name
                self.value = value

            def __class_getitem__(cls, item):
                return cls

        class _DummyCommand:
            def __init__(self, fn):
                self.fn = fn

            def __call__(self, *args, **kwargs):
                return self.fn(*args, **kwargs)

            def autocomplete(self, *args, **kwargs):
                return _passthrough_decorator()

            def error(self, *args, **kwargs):
                return _passthrough_decorator()

        class _DummyCommandTree:
            def __init__(self, client=None):
                self.client = client

            def command(self, *args, **kwargs):
                def _wrap(fn):
                    return _DummyCommand(fn)
                return _wrap

            def context_menu(self, *args, **kwargs):
                def _wrap(fn):
                    return _DummyCommand(fn)
                return _wrap

            def error(self, *args, **kwargs):
                return _passthrough_decorator()

        class _DummyTask:
            def __init__(self, fn, *, seconds=None):
                self.fn = fn
                self.seconds = seconds
                self._before_loop = None

            def __call__(self, *args, **kwargs):
                return self.fn(*args, **kwargs)

            def before_loop(self, fn):
                self._before_loop = fn
                return fn

            def after_loop(self, fn):
                return fn

            def error(self, fn):
                return fn

            def is_running(self):
                return False

            def start(self, *args, **kwargs):
                pass

            def cancel(self):
                pass

            def change_interval(self, *args, **kwargs):
                pass

        discord_mod = types.ModuleType("discord")
        discord_mod.Client = _DummyClient
        discord_mod.Embed = _DummyEmbed
        discord_mod.Color = _DummyColor
        discord_mod.Colour = _DummyColor
        class _DummyDMChannel:
            pass

        discord_mod.DMChannel = _DummyDMChannel
        discord_mod.AllowedMentions = _DummyAllowedMentions
        discord_mod.Intents = _DummyIntents
        discord_mod.ButtonStyle = _DummyButtonStyle
        discord_mod.TextStyle = _DummyTextStyle
        discord_mod.Interaction = object
        discord_mod.Message = object
        class _DummyFile:
            def __init__(self, fp, filename=None):
                self.fp = fp
                self.filename = filename

            def close(self):
                if hasattr(self.fp, "close"):
                    self.fp.close()

        discord_mod.File = _DummyFile
        discord_mod.Object = lambda id=0: types.SimpleNamespace(id=id)
        discord_mod.SelectOption = lambda **kw: types.SimpleNamespace(**kw)
        discord_mod.Activity = lambda **kw: types.SimpleNamespace(**kw)
        discord_mod.ActivityType = types.SimpleNamespace(watching=3, playing=0)
        discord_mod.Forbidden = type("Forbidden", (Exception,), {})
        discord_mod.NotFound = type("NotFound", (Exception,), {})
        discord_mod.HTTPException = type("HTTPException", (Exception,), {})
        discord_mod.abc = types.SimpleNamespace(User=object, Messageable=object)
        discord_mod.ui = types.SimpleNamespace(
            View=_DummyView,
            Modal=_DummyModal,
            Select=_DummySelect,
            Button=_DummyButton,
            TextInput=_DummyTextInput,
            button=_passthrough_decorator,
            select=_passthrough_decorator,
        )

        app_commands_mod = types.ModuleType("discord.app_commands")
        app_commands_mod.CommandTree = _DummyCommandTree
        app_commands_mod.Choice = _DummyChoice
        app_commands_mod.Range = type("Range", (), {"__class_getitem__": classmethod(lambda cls, item: int)})
        app_commands_mod.describe = _passthrough_decorator
        app_commands_mod.choices = _passthrough_decorator
        app_commands_mod.autocomplete = _passthrough_decorator
        app_commands_mod.rename = _passthrough_decorator
        app_commands_mod.default_permissions = _passthrough_decorator
        app_commands_mod.guild_only = _passthrough_decorator
        app_commands_mod.command = lambda *a, **kw: (lambda fn: _DummyCommand(fn))
        app_commands_mod.AppCommandError = type("AppCommandError", (Exception,), {})
        app_commands_mod.allowed_installs = _passthrough_decorator
        app_commands_mod.allowed_contexts = _passthrough_decorator
        app_commands_mod.checks = types.SimpleNamespace(
            cooldown=_passthrough_decorator,
            has_permissions=_passthrough_decorator,
            dynamic_cooldown=_passthrough_decorator,
        )
        app_commands_mod.__getattr__ = lambda _name: _passthrough_decorator
        discord_mod.app_commands = app_commands_mod

        ext_mod = types.ModuleType("discord.ext")
        tasks_mod = types.ModuleType("discord.ext.tasks")
        tasks_mod.loop = lambda *a, **kw: (lambda fn: _DummyTask(fn, seconds=kw.get("seconds")))
        ext_mod.tasks = tasks_mod
        discord_mod.ext = ext_mod

        sys.modules["discord"] = discord_mod
        sys.modules["discord.app_commands"] = app_commands_mod
        sys.modules["discord.ext"] = ext_mod
        sys.modules["discord.ext.tasks"] = tasks_mod


_install_minimal_stubs()

import bot as bot_mod  # noqa: E402
from ddp_client import ACGNStockClient, DDPRealtimeWatcher, DDPSubRateLimiter, validate_museum_url  # noqa: E402
from storage import SubscriptionStore  # noqa: E402


@dataclass(frozen=True)
class SymbolId:
    """跨模組、類別與巢狀函式／Lambda 作用域的唯一符號識別碼。"""

    module: str
    qualname: tuple[str, ...]

    def display(self) -> str:
        joined = ".".join(self.qualname)
        return f"{self.module}.{joined}" if self.module else joined


@dataclass(frozen=True)
class UnresolvedCallDiagnostic:
    """靜態 Call-Graph 中無法靜態解析之內部或動態呼叫診斷紀錄（供測試驗證，外部套件呼叫不誤報）。"""

    file: str
    caller: SymbolId | None
    lineno: int
    expr: str
    reason: str


# 明確允許略過的未解析呼叫白名單：(相對檔名, 呼叫者 qualname 或 '<module>', 呼叫表達式)；預設為空集合（fail-closed）
SQLITE_OFFLOAD_UNRESOLVED_ALLOWLIST: frozenset[tuple[str, str, str]] = frozenset()


@dataclass(frozen=True)
class SqliteOffloadScanResult:
    """跨模組同步 SQLite 靜態掃描結果與診斷資訊。"""

    bad_connect_offload: list[tuple[str, int]]
    direct_hits: list[tuple[str, str, int, str]]
    db_touching_symbols: set[SymbolId]
    unresolved_calls: list[UnresolvedCallDiagnostic]

    def unexpected_unresolved_calls(
        self,
        allowlist: frozenset[tuple[str, str, str]] = SQLITE_OFFLOAD_UNRESOLVED_ALLOWLIST,
    ) -> list[UnresolvedCallDiagnostic]:
        return [
            diag
            for diag in self.unresolved_calls
            if (
                diag.file,
                ".".join(diag.caller.qualname) if diag.caller else "<module>",
                diag.expr,
            )
            not in allowlist
        ]

    def has_violations(
        self,
        allowlist: frozenset[tuple[str, str, str]] = SQLITE_OFFLOAD_UNRESOLVED_ALLOWLIST,
    ) -> bool:
        return bool(
            self.bad_connect_offload
            or self.direct_hits
            or self.unexpected_unresolved_calls(allowlist)
        )


_COMMON_EXTERNAL_TOP_MODULES: frozenset[str] = frozenset(
    {
        "aiohttp",
        "app_commands",
        "asyncio",
        "builtins",
        "collections",
        "contextlib",
        "dataclasses",
        "datetime",
        "ddp_client",
        "difflib",
        "discord",
        "dotenv",
        "functools",
        "gc",
        "gzip",
        "html",
        "importlib",
        "inspect",
        "io",
        "itertools",
        "json",
        "logging",
        "math",
        "os",
        "pathlib",
        "random",
        "re",
        "secrets",
        "signal",
        "sqlite3",
        "storage",
        "sys",
        "tasks",
        "tempfile",
        "threading",
        "time",
        "types",
        "typing",
        "unittest",
        "urllib",
        "uuid",
        "warnings",
        "websockets",
    }
)

_KNOWN_EXTERNAL_BASE_METHODS: frozenset[str] = frozenset(
    {
        # discord.Client
        "add_view",
        "application_info",
        "change_presence",
        "clear",
        "close",
        "connect",
        "fetch_channel",
        "fetch_guild",
        "fetch_user",
        "get_channel",
        "get_guild",
        "get_user",
        "is_closed",
        "is_ready",
        "login",
        "run",
        "start",
        "wait_for",
        "wait_until_ready",
        # discord.ui.View / Modal
        "add_item",
        "clear_items",
        "from_message",
        "interaction_check",
        "is_dispatching",
        "is_finished",
        "is_persistent",
        "on_error",
        "on_submit",
        "on_timeout",
        "remove_item",
        "stop",
        # discord.app_commands.CommandTree
        "add_command",
        "clear_commands",
        "context_menu",
        "copy_global_to",
        "error",
        "fetch_commands",
        "get_command",
        "get_commands",
        "remove_command",
        "sync",
        # logging.Formatter / Handler
        "acquire",
        "createLock",
        "emit",
        "flush",
        "format",
        "formatException",
        "formatStack",
        "formatTime",
        "handle",
        "handleError",
        "release",
        "setFormatter",
        "setLevel",
    }
)


def _rel_path_to_module_name(rel_name: str) -> str:
    norm = rel_name.replace("\\", "/").strip("/")
    if norm.endswith("/__init__.py"):
        return norm[: -len("/__init__.py")].replace("/", ".")
    if norm == "__init__.py":
        return ""
    if norm.endswith(".py"):
        return norm[:-3].replace("/", ".")
    return norm.replace("/", ".")


def _is_internal_project_module(mod_name: str, known_modules: set[str]) -> bool:
    if not mod_name:
        return False
    return (
        mod_name in known_modules
        or mod_name == "bot"
        or mod_name.startswith("bot.")
        or mod_name == "acgnbot"
        or mod_name.startswith("acgnbot.")
    )


def _resolve_relative_module_name(
    rel_name: str, cur_mod: str, level: int, module: str | None
) -> str:
    if level <= 0:
        return module or ""
    norm = rel_name.replace("\\", "/").strip("/")
    pkg_parts = (
        cur_mod.split(".")
        if norm.endswith("/__init__.py")
        else (cur_mod.split(".")[:-1] if cur_mod else [])
    )
    up = level - 1
    base_parts = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else []
    if module:
        base_parts = base_parts + module.split(".")
    return ".".join(p for p in base_parts if p)


def _extract_target_bound_names(target: object) -> set[str]:
    """萃取賦值／for／with／del 目標中的所有變數名稱。"""
    import ast

    names: set[str] = set()
    stack = [target]
    while stack:
        cur = stack.pop()
        if isinstance(cur, ast.Name):
            names.add(cur.id)
        elif isinstance(cur, (ast.Tuple, ast.List)):
            stack.extend(cur.elts)
        elif isinstance(cur, ast.Starred):
            stack.append(cur.value)
    return names


def _extract_pattern_bound_names(pattern: object) -> set[str]:
    """萃取 match/case 模式中所有綁定變數名稱（MatchAs / MatchStar / MatchMapping.rest）。"""
    import ast

    names: set[str] = set()
    if not isinstance(pattern, ast.AST):
        return names
    MatchAs = getattr(ast, "MatchAs", ())
    MatchStar = getattr(ast, "MatchStar", ())
    MatchMapping = getattr(ast, "MatchMapping", ())
    for sub in ast.walk(pattern):
        if isinstance(sub, MatchAs) and sub.name:
            names.add(sub.name)
        elif isinstance(sub, MatchStar) and sub.name:
            names.add(sub.name)
        elif isinstance(sub, MatchMapping) and sub.rest:
            names.add(sub.rest)
    return names


def _collect_named_expr_targets(expr: object) -> set[str]:
    """萃取單一表達式內（不含巢狀 Lambda 主體）所有海象運算子 `:=` 綁定的變數名。"""
    import ast

    bound: set[str] = set()
    stack = [expr]
    while stack:
        cur = stack.pop()
        if isinstance(cur, ast.Lambda):
            for kw_d in cur.args.kw_defaults:
                if kw_d is not None:
                    stack.append(kw_d)
            stack.extend(cur.args.defaults)
            continue
        if isinstance(cur, ast.NamedExpr) and isinstance(cur.target, ast.Name):
            bound.add(cur.target.id)
        if isinstance(cur, ast.AST):
            stack.extend(ast.iter_child_nodes(cur))
    return bound


def _collect_scope_locally_bound_names(roots: list[object]) -> dict[str, int]:
    """統計單一作用域自身（不進入巢狀 def/class/lambda 主體）每個區域名稱被綁定／賦值的次數。"""
    import ast

    counts: dict[str, int] = defaultdict(int)

    def _bump(name: str) -> None:
        counts[name] += 1

    stack = list(reversed(roots))
    while stack:
        cur = stack.pop()
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _bump(cur.name)
            for kw_d in reversed(cur.args.kw_defaults):
                if kw_d is not None:
                    stack.append(kw_d)
            stack.extend(reversed(cur.args.defaults))
            stack.extend(reversed(cur.decorator_list))
            continue
        if isinstance(cur, ast.ClassDef):
            _bump(cur.name)
            stack.extend(reversed(cur.keywords))
            stack.extend(reversed(cur.bases))
            stack.extend(reversed(cur.decorator_list))
            continue
        if isinstance(cur, ast.Lambda):
            for kw_d in reversed(cur.args.kw_defaults):
                if kw_d is not None:
                    stack.append(kw_d)
            stack.extend(reversed(cur.args.defaults))
            continue
        if isinstance(cur, ast.Import):
            for alias in cur.names:
                _bump(alias.asname or alias.name.split(".")[0])
            continue
        if isinstance(cur, ast.ImportFrom):
            for alias in cur.names:
                if alias.name != "*":
                    _bump(alias.asname or alias.name)
            continue
        if isinstance(cur, ast.Assign):
            for tgt in cur.targets:
                for nm in _extract_target_bound_names(tgt):
                    _bump(nm)
            stack.append(cur.value)
            continue
        if isinstance(cur, ast.AnnAssign):
            if cur.value is not None:
                for nm in _extract_target_bound_names(cur.target):
                    _bump(nm)
                stack.append(cur.value)
            continue
        if isinstance(cur, ast.AugAssign):
            for nm in _extract_target_bound_names(cur.target):
                _bump(nm)
            stack.append(cur.value)
            continue
        if isinstance(cur, ast.NamedExpr) and isinstance(cur.target, ast.Name):
            _bump(cur.target.id)
            stack.append(cur.value)
            continue
        if isinstance(cur, (ast.For, ast.AsyncFor)):
            for nm in _extract_target_bound_names(cur.target):
                _bump(nm)
        elif isinstance(cur, ast.With) or isinstance(cur, ast.AsyncWith):
            for item in cur.items:
                if item.optional_vars is not None:
                    for nm in _extract_target_bound_names(item.optional_vars):
                        _bump(nm)
        elif isinstance(cur, ast.ExceptHandler) and cur.name:
            _bump(cur.name)
        elif isinstance(cur, ast.Delete):
            for tgt in cur.targets:
                for nm in _extract_target_bound_names(tgt):
                    _bump(nm)
        elif isinstance(cur, getattr(ast, "match_case", ())):
            for nm in _extract_pattern_bound_names(cur.pattern):
                _bump(nm)
        if isinstance(cur, ast.AST):
            stack.extend(reversed(list(ast.iter_child_nodes(cur))))
    return dict(counts)


def _collect_valid_type_checking_if_ids(tree: object) -> set[int]:
    """嚴格追蹤真正來自 `typing` 的模組／符號匯入與後續覆寫，回傳合法 `if TYPE_CHECKING:` 的 ast.If id 集合。"""
    import ast

    assert isinstance(tree, ast.Module)
    valid_if_ids: set[int] = set()
    TryNodes = (ast.Try, ast.TryStar) if hasattr(ast, "TryStar") else (ast.Try,)
    MatchNodes = (ast.Match,) if hasattr(ast, "Match") else ()

    def _is_valid_guard(test: ast.expr, typing_mods: set[str], tc_names: set[str]) -> bool:
        if isinstance(test, ast.Name):
            return test.id in tc_names
        if (
            isinstance(test, ast.Attribute)
            and isinstance(test.value, ast.Name)
            and test.value.id in typing_mods
            and test.attr == "TYPE_CHECKING"
        ):
            return True
        return False

    def _invalidate_names(names: set[str], typing_mods: set[str], tc_names: set[str]) -> None:
        typing_mods.difference_update(names)
        tc_names.difference_update(names)

    def _invalidate_target(target: ast.AST, typing_mods: set[str], tc_names: set[str]) -> None:
        _invalidate_names(_extract_target_bound_names(target), typing_mods, tc_names)
        if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Name)
            and target.attr == "TYPE_CHECKING"
        ):
            typing_mods.discard(target.value.id)

    def _extract_fn_params(args_node: ast.arguments) -> set[str]:
        all_args = (
            list(args_node.posonlyargs)
            + list(args_node.args)
            + list(args_node.kwonlyargs)
            + ([args_node.vararg] if args_node.vararg else [])
            + ([args_node.kwarg] if args_node.kwarg else [])
        )
        return {a.arg for a in all_args}

    def _walk_stmts(
        stmts: list[ast.stmt],
        typing_mods: set[str],
        tc_names: set[str],
        scope_bind_counts: dict[str, int],
    ) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.name == "typing":
                        bound = alias.asname or "typing"
                        typing_mods.add(bound)
                        tc_names.discard(bound)
                    elif alias.name.startswith("typing.") and alias.asname is None:
                        typing_mods.add("typing")
                        tc_names.discard("typing")
                    else:
                        bound = alias.asname or alias.name.split(".")[0]
                        _invalidate_names({bound}, typing_mods, tc_names)
            elif isinstance(stmt, ast.ImportFrom):
                if stmt.level == 0 and stmt.module == "typing":
                    for alias in stmt.names:
                        if alias.name == "*":
                            continue
                        bound = alias.asname or alias.name
                        if alias.name == "TYPE_CHECKING":
                            tc_names.add(bound)
                            typing_mods.discard(bound)
                        else:
                            _invalidate_names({bound}, typing_mods, tc_names)
                else:
                    for alias in stmt.names:
                        if alias.name == "*":
                            typing_mods.clear()
                            tc_names.clear()
                        else:
                            bound = alias.asname or alias.name
                            _invalidate_names({bound}, typing_mods, tc_names)
            elif isinstance(stmt, ast.Assign):
                _invalidate_names(_collect_named_expr_targets(stmt.value), typing_mods, tc_names)
                for tgt in stmt.targets:
                    _invalidate_target(tgt, typing_mods, tc_names)
            elif isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None:
                    _invalidate_names(
                        _collect_named_expr_targets(stmt.value), typing_mods, tc_names
                    )
                    _invalidate_target(stmt.target, typing_mods, tc_names)
            elif isinstance(stmt, ast.AugAssign):
                _invalidate_names(_collect_named_expr_targets(stmt.value), typing_mods, tc_names)
                _invalidate_target(stmt.target, typing_mods, tc_names)
            elif isinstance(stmt, ast.Delete):
                for tgt in stmt.targets:
                    _invalidate_target(tgt, typing_mods, tc_names)
            elif isinstance(stmt, ast.Expr):
                _invalidate_names(_collect_named_expr_targets(stmt.value), typing_mods, tc_names)
            elif isinstance(stmt, ast.If):
                _invalidate_names(_collect_named_expr_targets(stmt.test), typing_mods, tc_names)
                if _is_valid_guard(stmt.test, typing_mods, tc_names):
                    valid_if_ids.add(id(stmt))
                    # TYPE_CHECKING 區塊主體於執行期不執行，但仍遞迴標記其內部可能巢狀的合法守衛；orelse 則於執行期執行
                    _walk_stmts(
                        stmt.body,
                        set(typing_mods),
                        set(tc_names),
                        scope_bind_counts,
                    )
                    _walk_stmts(stmt.orelse, typing_mods, tc_names, scope_bind_counts)
                else:
                    b_tm, b_tc = set(typing_mods), set(tc_names)
                    e_tm, e_tc = set(typing_mods), set(tc_names)
                    _walk_stmts(stmt.body, b_tm, b_tc, scope_bind_counts)
                    _walk_stmts(stmt.orelse, e_tm, e_tc, scope_bind_counts)
                    typing_mods.intersection_update(b_tm & e_tm)
                    tc_names.intersection_update(b_tc & e_tc)
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                _invalidate_names(_collect_named_expr_targets(stmt.iter), typing_mods, tc_names)
                _invalidate_target(stmt.target, typing_mods, tc_names)
                loop_rebound = set(_collect_scope_locally_bound_names(list(stmt.body) + list(stmt.orelse)))
                _invalidate_names(loop_rebound, typing_mods, tc_names)
                _walk_stmts(stmt.body, set(typing_mods), set(tc_names), scope_bind_counts)
                _walk_stmts(stmt.orelse, set(typing_mods), set(tc_names), scope_bind_counts)
            elif isinstance(stmt, ast.While):
                _invalidate_names(_collect_named_expr_targets(stmt.test), typing_mods, tc_names)
                loop_rebound = set(_collect_scope_locally_bound_names(list(stmt.body) + list(stmt.orelse)))
                _invalidate_names(loop_rebound, typing_mods, tc_names)
                _walk_stmts(stmt.body, set(typing_mods), set(tc_names), scope_bind_counts)
                _walk_stmts(stmt.orelse, set(typing_mods), set(tc_names), scope_bind_counts)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    _invalidate_names(
                        _collect_named_expr_targets(item.context_expr), typing_mods, tc_names
                    )
                    if item.optional_vars is not None:
                        _invalidate_target(item.optional_vars, typing_mods, tc_names)
                _walk_stmts(stmt.body, typing_mods, tc_names, scope_bind_counts)
            elif isinstance(stmt, TryNodes):
                sub_blocks: list[tuple[list[ast.stmt], set[str]]] = [
                    (stmt.body, set()),
                    (stmt.orelse, set()),
                    (stmt.finalbody, set()),
                ]
                for h in stmt.handlers:
                    sub_blocks.append((h.body, {h.name} if h.name else set()))
                for blk_stmts, extra_inv in sub_blocks:
                    sub_tm, sub_tc = set(typing_mods) - extra_inv, set(tc_names) - extra_inv
                    _walk_stmts(blk_stmts, sub_tm, sub_tc, scope_bind_counts)
                    rebound_in_blk = set(_collect_scope_locally_bound_names(list(blk_stmts))) | extra_inv
                    _invalidate_names(rebound_in_blk, typing_mods, tc_names)
            elif isinstance(stmt, MatchNodes):
                _invalidate_names(_collect_named_expr_targets(stmt.subject), typing_mods, tc_names)
                for case in stmt.cases:
                    pat_bound = _extract_pattern_bound_names(case.pattern) | _collect_named_expr_targets(
                        case.pattern
                    )
                    guard_bound = (
                        _collect_named_expr_targets(case.guard)
                        if case.guard is not None
                        else set()
                    )
                    _invalidate_names(pat_bound | guard_bound, typing_mods, tc_names)
                    c_tm, c_tc = set(typing_mods), set(tc_names)
                    _walk_stmts(case.body, c_tm, c_tc, scope_bind_counts)
                    typing_mods.intersection_update(c_tm)
                    tc_names.intersection_update(c_tc)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in stmt.decorator_list:
                    _invalidate_names(_collect_named_expr_targets(dec), typing_mods, tc_names)
                for d in stmt.args.defaults:
                    _invalidate_names(_collect_named_expr_targets(d), typing_mods, tc_names)
                for kw_d in stmt.args.kw_defaults:
                    if kw_d is not None:
                        _invalidate_names(_collect_named_expr_targets(kw_d), typing_mods, tc_names)
                _invalidate_names({stmt.name}, typing_mods, tc_names)
                child_counts = _collect_scope_locally_bound_names(list(stmt.body))
                shadowed = _extract_fn_params(stmt.args) | set(child_counts)
                # 若外層名稱在整個外層作用域曾被多次綁定（例如函式定義後才被覆寫），閉包內亦不信任
                unstable_outer = {k for k, cnt in scope_bind_counts.items() if cnt > 1}
                child_tm = set(typing_mods) - shadowed - unstable_outer
                child_tc = set(tc_names) - shadowed - unstable_outer
                _walk_stmts(stmt.body, child_tm, child_tc, child_counts)
            elif isinstance(stmt, ast.ClassDef):
                for dec in stmt.decorator_list:
                    _invalidate_names(_collect_named_expr_targets(dec), typing_mods, tc_names)
                for b in stmt.bases:
                    _invalidate_names(_collect_named_expr_targets(b), typing_mods, tc_names)
                _invalidate_names({stmt.name}, typing_mods, tc_names)
                child_counts = _collect_scope_locally_bound_names(list(stmt.body))
                shadowed = set(child_counts)
                child_tm = set(typing_mods) - shadowed
                child_tc = set(tc_names) - shadowed
                _walk_stmts(stmt.body, child_tm, child_tc, child_counts)

    top_counts = _collect_scope_locally_bound_names(list(tree.body))
    _walk_stmts(tree.body, set(), set(), top_counts)
    return valid_if_ids


def _iter_isolated_scope_nodes(
    roots: list[object], valid_tc_if_ids: set[int] | None = None
):
    """走訪單一作用域自身的 AST 節點，嚴格隔離巢狀 FunctionDef / AsyncFunctionDef / Lambda / ClassDef 的主體，並僅跳過已驗證合法的 if TYPE_CHECKING 主體。"""
    import ast

    stack = list(reversed(roots))
    while stack:
        cur = stack.pop()
        if (
            isinstance(cur, ast.If)
            and valid_tc_if_ids is not None
            and id(cur) in valid_tc_if_ids
        ):
            yield cur
            stack.extend(reversed(cur.orelse))
            stack.append(cur.test)
            continue
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield cur
            for kw_def in reversed(cur.args.kw_defaults):
                if kw_def is not None:
                    stack.append(kw_def)
            stack.extend(reversed(cur.args.defaults))
            stack.extend(reversed(cur.decorator_list))
            continue
        if isinstance(cur, ast.Lambda):
            yield cur
            for kw_def in reversed(cur.args.kw_defaults):
                if kw_def is not None:
                    stack.append(kw_def)
            stack.extend(reversed(cur.args.defaults))
            continue
        if isinstance(cur, ast.ClassDef):
            yield cur
            stack.extend(reversed(cur.keywords))
            stack.extend(reversed(cur.bases))
            stack.extend(reversed(cur.decorator_list))
            continue
        yield cur
        stack.extend(reversed(list(ast.iter_child_nodes(cur))))


def _iter_sync_body_calls(
    body_nodes: list[object], valid_tc_if_ids: set[int] | None = None
):
    """取得單一作用域自身主體內的直接 ast.Call（隔離所有巢狀 FunctionDef / AsyncFunctionDef / Lambda / ClassDef 主體）。"""
    import ast

    for node in _iter_isolated_scope_nodes(body_nodes, valid_tc_if_ids):
        if isinstance(node, ast.Call):
            yield node


def _collect_bot_and_acgnbot_sources(root_dir: Path) -> list[tuple[str, str]]:
    """收集 bot.py 與 acgnbot/**/*.py 的 (相對路徑, 原始碼) 清單供跨模組 AST 靜態護欄使用。"""
    scan_paths: list[Path] = [root_dir / "bot.py"]
    acgnbot_dir = root_dir / "acgnbot"
    if acgnbot_dir.exists():
        scan_paths.extend(sorted(p for p in acgnbot_dir.rglob("*.py") if p.is_file()))
    return [
        (p.relative_to(root_dir).as_posix(), p.read_text(encoding="utf-8"))
        for p in scan_paths
    ]


def _analyze_sqlite_offload(file_sources: list[tuple[str, str]]) -> SqliteOffloadScanResult:
    """以 SymbolId(module, qualname) 為節點合併分析 bot.py + acgnbot/**/*.py 的跨模組 SQLite 呼叫圖。"""
    import ast
    import builtins as _py_builtins

    builtin_names: frozenset[str] = frozenset(dir(_py_builtins))

    parsed_modules: list[tuple[str, str, ast.Module, set[int]]] = []
    for rel_name, source in file_sources:
        parsed_tree = ast.parse(source, filename=rel_name)
        parsed_modules.append(
            (
                rel_name,
                _rel_path_to_module_name(rel_name),
                parsed_tree,
                _collect_valid_type_checking_if_ids(parsed_tree),
            )
        )
    known_modules: set[str] = {mod_name for _, mod_name, _, _ in parsed_modules if mod_name}
    # 將上層套件前綴（如 "acgnbot"、"acgnbot.core"）一併納入已知模組前綴，以支援點號路徑解析
    known_module_prefixes: set[str] = set(known_modules)
    for mod_name in list(known_modules):
        parts = mod_name.split(".")
        for idx in range(1, len(parts)):
            known_module_prefixes.add(".".join(parts[:idx]))

    ClassKey = tuple[str, tuple[str, ...]]

    class _ScopeInfo:
        def __init__(
            self,
            *,
            kind: str,
            rel_name: str,
            module: str,
            qualname: tuple[str, ...],
            roots: list[ast.AST],
            parent: _ScopeInfo | None,
            valid_tc_if_ids: set[int],
            symbol_id: SymbolId | None = None,
            enclosing_class: ClassKey | None = None,
            is_async: bool = False,
            param_names: set[str] | None = None,
        ) -> None:
            self.kind = kind  # "module" | "class" | "func"
            self.rel_name = rel_name
            self.module = module
            self.qualname = qualname
            self.roots = roots
            self.parent = parent
            self.valid_tc_if_ids = valid_tc_if_ids
            self.symbol_id = symbol_id
            self.enclosing_class = enclosing_class
            self.is_async = is_async
            self.param_names: set[str] = param_names or set()
            self.local_defs: dict[str, SymbolId] = {}
            self.local_classes: dict[str, ClassKey] = {}
            self.module_aliases: dict[str, str] = {}
            self.symbol_imports: dict[str, tuple[str, str]] = {}
            self.raw_assignments: dict[str, list[ast.expr]] = defaultdict(list)
            self.annotated_only_names: set[str] = set()
            self.store_vars: set[str] = set()
            self.store_method_vars: dict[str, str] = {}
            self.internal_getattr_vars: set[str] = set()
            self.external_callable_vars: set[str] = set()
            self.dynamic_vars: dict[str, str] = {}
            self.resolved_var_symbols: dict[str, set[SymbolId]] = defaultdict(set)
            self.resolved_var_classes: dict[str, set[ClassKey]] = defaultdict(set)
            self.instance_var_classes: dict[str, set[ClassKey]] = defaultdict(set)

    all_scopes: list[_ScopeInfo] = []
    module_scopes: dict[str, _ScopeInfo] = {}
    defined_symbols: dict[SymbolId, _ScopeInfo] = {}
    lambda_symbols: dict[int, SymbolId] = {}
    defined_classes: dict[ClassKey, tuple[_ScopeInfo, ast.ClassDef]] = {}
    class_methods: dict[ClassKey, dict[str, SymbolId]] = defaultdict(dict)
    class_internal_bases: dict[ClassKey, list[ClassKey]] = defaultdict(list)
    class_has_external_base: dict[ClassKey, bool] = defaultdict(bool)
    class_mixin_hosts: dict[ClassKey, set[ClassKey]] = defaultdict(set)

    def _extract_param_names(args_node: ast.arguments, in_class: bool) -> set[str]:
        all_arg_objs = (
            list(args_node.posonlyargs)
            + list(args_node.args)
            + list(args_node.kwonlyargs)
            + ([args_node.vararg] if args_node.vararg else [])
            + ([args_node.kwarg] if args_node.kwarg else [])
        )
        names = {a.arg for a in all_arg_objs}
        if in_class:
            names.discard("self")
            names.discard("cls")
        return names

    def _build_scope(scope: _ScopeInfo) -> None:
        all_scopes.append(scope)
        for node in _iter_isolated_scope_nodes(scope.roots, scope.valid_tc_if_ids):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn_qual = (*scope.qualname, node.name)
                fn_sym = SymbolId(scope.module, fn_qual)
                if scope.kind == "class":
                    cls_key = (scope.module, scope.qualname)
                    class_methods[cls_key][node.name] = fn_sym
                else:
                    scope.local_defs[node.name] = fn_sym
                child_scope = _ScopeInfo(
                    kind="func",
                    rel_name=scope.rel_name,
                    module=scope.module,
                    qualname=fn_qual,
                    roots=list(node.body),
                    parent=scope,
                    valid_tc_if_ids=scope.valid_tc_if_ids,
                    symbol_id=fn_sym,
                    enclosing_class=scope.enclosing_class,
                    is_async=isinstance(node, ast.AsyncFunctionDef),
                    param_names=_extract_param_names(
                        node.args, in_class=(scope.enclosing_class is not None)
                    ),
                )
                defined_symbols[fn_sym] = child_scope
                _build_scope(child_scope)
            elif isinstance(node, ast.Lambda):
                lam_qual = (*scope.qualname, f"<lambda@{node.lineno}:{node.col_offset}>")
                lam_sym = SymbolId(scope.module, lam_qual)
                lambda_symbols[id(node)] = lam_sym
                child_scope = _ScopeInfo(
                    kind="func",
                    rel_name=scope.rel_name,
                    module=scope.module,
                    qualname=lam_qual,
                    roots=[node.body],
                    parent=scope,
                    valid_tc_if_ids=scope.valid_tc_if_ids,
                    symbol_id=lam_sym,
                    enclosing_class=scope.enclosing_class,
                    is_async=False,
                    param_names=_extract_param_names(node.args, in_class=False),
                )
                defined_symbols[lam_sym] = child_scope
                _build_scope(child_scope)
            elif isinstance(node, ast.ClassDef):
                cls_qual = (*scope.qualname, node.name)
                cls_key = (scope.module, cls_qual)
                scope.local_classes[node.name] = cls_key
                child_scope = _ScopeInfo(
                    kind="class",
                    rel_name=scope.rel_name,
                    module=scope.module,
                    qualname=cls_qual,
                    roots=list(node.body),
                    parent=scope,
                    valid_tc_if_ids=scope.valid_tc_if_ids,
                    enclosing_class=cls_key,
                )
                defined_classes[cls_key] = (child_scope, node)
                _build_scope(child_scope)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.asname:
                        scope.module_aliases[alias.asname] = alias.name
                    else:
                        top_pkg = alias.name.split(".")[0]
                        scope.module_aliases[top_pkg] = top_pkg
            elif isinstance(node, ast.ImportFrom):
                from_mod = _resolve_relative_module_name(
                    scope.rel_name, scope.module, node.level, node.module
                )
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    bound = alias.asname or alias.name
                    candidate_submod = f"{from_mod}.{alias.name}" if from_mod else alias.name
                    if (
                        candidate_submod in known_module_prefixes
                        or candidate_submod in _COMMON_EXTERNAL_TOP_MODULES
                    ):
                        scope.module_aliases[bound] = candidate_submod
                    else:
                        scope.symbol_imports[bound] = (from_mod, alias.name)
            elif isinstance(node, ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        scope.raw_assignments[tgt.id].append(node.value)
                    elif isinstance(tgt, (ast.Tuple, ast.List)) and isinstance(
                        node.value, (ast.Tuple, ast.List)
                    ):
                        if len(tgt.elts) == len(node.value.elts):
                            for t_el, v_el in zip(tgt.elts, node.value.elts):
                                if isinstance(t_el, ast.Name):
                                    scope.raw_assignments[t_el.id].append(v_el)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.value is not None:
                    scope.raw_assignments[node.target.id].append(node.value)
                else:
                    scope.annotated_only_names.add(node.target.id)
            elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
                scope.raw_assignments[node.target.id].append(node.value)

    for rel_name, mod_name, tree, valid_tc_if_ids in parsed_modules:
        mod_scope = _ScopeInfo(
            kind="module",
            rel_name=rel_name,
            module=mod_name,
            qualname=(),
            roots=list(tree.body),
            parent=None,
            valid_tc_if_ids=valid_tc_if_ids,
        )
        module_scopes[mod_name] = mod_scope
        _build_scope(mod_scope)

    def _iter_lexical_chain(scope: _ScopeInfo):
        """依 Python LEGB 規則走訪作用域鏈（函式內裸名稱查找跳過 ClassDef 作用域）。"""
        cur: _ScopeInfo | None = scope
        first = True
        while cur is not None:
            if first or cur.kind != "class":
                yield cur
            first = False
            cur = cur.parent

    def _lookup_module_alias(name: str, scope: _ScopeInfo) -> str | None:
        for s in _iter_lexical_chain(scope):
            if name in s.module_aliases:
                return s.module_aliases[name]
        if name in _COMMON_EXTERNAL_TOP_MODULES:
            return name
        return None

    def _resolve_dotted_module_expr(expr: ast.expr, scope: _ScopeInfo) -> str | None:
        if isinstance(expr, ast.Name):
            return _lookup_module_alias(expr.id, scope)
        if isinstance(expr, ast.Attribute):
            base_mod = _resolve_dotted_module_expr(expr.value, scope)
            if base_mod is not None:
                candidate = f"{base_mod}.{expr.attr}"
                if _is_internal_project_module(base_mod, known_modules):
                    if candidate in known_module_prefixes:
                        return candidate
                    return None
                # 外部模組的子屬性鏈（如 discord.ui）：僅在已知模組前綴時視為模組，否則交由一般屬性處理
                if candidate in ("discord.ui", "discord.abc", "discord.ext", "urllib.parse"):
                    return candidate
        return None

    def _is_external_attr_chain(expr: ast.expr, scope: _ScopeInfo) -> bool:
        cur = expr
        while isinstance(cur, ast.Attribute):
            mod = _resolve_dotted_module_expr(cur.value, scope)
            if mod is not None and not _is_internal_project_module(mod, known_modules):
                return True
            cur = cur.value
        return False

    def _resolve_imported_module_member(
        target_mod: str, attr_name: str, visited: set[tuple[str, str]] | None = None
    ) -> tuple[set[SymbolId], set[ClassKey], bool]:
        """於指定內部模組解析頂層函式、類別或 re-export 鏈。回傳 (函式集合, 類別集合, 是否找到定義或屬於外部轉出)。"""
        seen = visited if visited is not None else set()
        key = (target_mod, attr_name)
        if key in seen:
            return set(), set(), False
        seen.add(key)

        m_scope = module_scopes.get(target_mod)
        if m_scope is None:
            return set(), set(), False

        if attr_name in m_scope.local_defs:
            return {m_scope.local_defs[attr_name]}, set(), True
        if attr_name in m_scope.local_classes:
            return set(), {m_scope.local_classes[attr_name]}, True
        if attr_name in m_scope.resolved_var_symbols or attr_name in m_scope.resolved_var_classes:
            return (
                set(m_scope.resolved_var_symbols.get(attr_name, set())),
                set(m_scope.resolved_var_classes.get(attr_name, set())),
                True,
            )
        if attr_name in m_scope.external_callable_vars:
            return set(), set(), True
        if attr_name in m_scope.symbol_imports:
            next_mod, next_name = m_scope.symbol_imports[attr_name]
            if not _is_internal_project_module(next_mod, known_modules):
                return set(), set(), True
            return _resolve_imported_module_member(next_mod, next_name, seen)
        return set(), set(), False

    def _resolve_class_expr(expr: ast.expr, scope: _ScopeInfo) -> ClassKey | None:
        if isinstance(expr, ast.Name):
            for s in _iter_lexical_chain(scope):
                if expr.id in s.local_classes:
                    return s.local_classes[expr.id]
                if expr.id in s.resolved_var_classes and len(s.resolved_var_classes[expr.id]) == 1:
                    return next(iter(s.resolved_var_classes[expr.id]))
                if expr.id in s.symbol_imports:
                    t_mod, t_name = s.symbol_imports[expr.id]
                    if _is_internal_project_module(t_mod, known_modules):
                        _, clss, _ = _resolve_imported_module_member(t_mod, t_name)
                        if len(clss) == 1:
                            return next(iter(clss))
                    return None
        elif isinstance(expr, ast.Attribute):
            base_mod = _resolve_dotted_module_expr(expr.value, scope)
            if base_mod is not None and _is_internal_project_module(base_mod, known_modules):
                _, clss, _ = _resolve_imported_module_member(base_mod, expr.attr)
                if len(clss) == 1:
                    return next(iter(clss))
        return None

    # 解析所有類別的繼承關係（含跨模組 Mixin 與外部基底如 discord.Client / discord.ui.View）
    for cls_key, (cls_scope, cls_node) in defined_classes.items():
        parent_scope = cls_scope.parent or cls_scope
        for base_expr in cls_node.bases:
            resolved_base = _resolve_class_expr(base_expr, parent_scope)
            if resolved_base is not None:
                class_internal_bases[cls_key].append(resolved_base)
            else:
                class_has_external_base[cls_key] = True

    # 記錄 Mixin 被哪些宿主類別（例如 ACGNStockBot）繼承，支援 Mixin 內部透過 self 呼叫宿主方法
    for host_cls in defined_classes:
        queue = list(class_internal_bases.get(host_cls, ()))
        seen_bases: set[ClassKey] = set()
        while queue:
            b_cls = queue.pop(0)
            if b_cls in seen_bases:
                continue
            seen_bases.add(b_cls)
            class_mixin_hosts[b_cls].add(host_cls)
            queue.extend(class_internal_bases.get(b_cls, ()))

    def _linearize_mro(
        target_cls: ClassKey, _visiting: set[ClassKey] | None = None
    ) -> list[ClassKey]:
        """依 C3 線性化計算類別內部基底的 MRO，與 Python 執行期方法解析順序一致。"""
        seen_chain = _visiting or set()
        if target_cls in seen_chain:
            return [target_cls]
        bases = list(class_internal_bases.get(target_cls, ()))
        if not bases:
            return [target_cls]
        seqs = [_linearize_mro(b, seen_chain | {target_cls}) for b in bases] + [list(bases)]
        res: list[ClassKey] = [target_cls]
        while True:
            seqs = [s for s in seqs if s]
            if not seqs:
                return res
            picked: ClassKey | None = None
            for s in seqs:
                cand = s[0]
                if all(cand not in other[1:] for other in seqs):
                    picked = cand
                    break
            if picked is None:
                picked = seqs[0][0]
            res.append(picked)
            for s in seqs:
                if s and s[0] == picked:
                    s.pop(0)

    def _resolve_class_methods(
        cls_key: ClassKey, attr: str, *, skip_self_class: bool = False
    ) -> tuple[SymbolId, ...]:
        matched_syms: list[SymbolId] = []
        seen_syms: set[SymbolId] = set()

        def _collect_from_mro(mro: list[ClassKey], start_idx: int) -> None:
            for c in mro[start_idx:]:
                if attr in class_methods.get(c, {}):
                    sym = class_methods[c][attr]
                    if sym not in seen_syms:
                        seen_syms.add(sym)
                        matched_syms.append(sym)
                    break

        self_mro = _linearize_mro(cls_key)
        _collect_from_mro(self_mro, 1 if skip_self_class else 0)

        # 即使 Mixin / 基底類別自身已定義預設方法，仍須以確定性順序收集所有繼承它的宿主類別覆寫目標
        for host_cls in sorted(class_mixin_hosts.get(cls_key, ())):
            host_mro = _linearize_mro(host_cls)
            if skip_self_class:
                if cls_key not in host_mro:
                    continue
                start_i = host_mro.index(cls_key) + 1
            else:
                start_i = 0
            _collect_from_mro(host_mro, start_i)

        matched_syms.sort(key=lambda s: (s.module, s.qualname))
        return tuple(matched_syms)

    def _class_hierarchy_has_external_base(cls_key: ClassKey) -> bool:
        queue: list[ClassKey] = [cls_key]
        visited: set[ClassKey] = set()
        while queue:
            cur = queue.pop(0)
            if cur in visited:
                continue
            visited.add(cur)
            if class_has_external_base.get(cur, False):
                return True
            queue.extend(class_internal_bases.get(cur, ()))
        return False

    def _self_or_mixin_hosts_have_external_base(cls_key: ClassKey) -> bool:
        if _class_hierarchy_has_external_base(cls_key):
            return True
        hosts = class_mixin_hosts.get(cls_key, set())
        return bool(hosts) and all(
            _class_hierarchy_has_external_base(h) for h in hosts
        )

    def _is_store_var_or_attr(expr: ast.expr, scope: _ScopeInfo) -> bool:
        if isinstance(expr, ast.Attribute) and expr.attr == "store":
            return True
        if isinstance(expr, ast.Name):
            if expr.id == "store":
                return True
            for s in _iter_lexical_chain(scope):
                if expr.id in s.store_vars:
                    return True
        return False

    def _resolve_callable_value_expr(
        expr: ast.expr, scope: _ScopeInfo
    ) -> tuple[set[SymbolId], set[ClassKey]]:
        if isinstance(expr, ast.Lambda) and id(expr) in lambda_symbols:
            return {lambda_symbols[id(expr)]}, set()
        if isinstance(expr, ast.Name):
            for s in _iter_lexical_chain(scope):
                if expr.id in s.local_defs:
                    return {s.local_defs[expr.id]}, set()
                if expr.id in s.local_classes:
                    return set(), {s.local_classes[expr.id]}
                if expr.id in s.resolved_var_symbols or expr.id in s.resolved_var_classes:
                    return (
                        set(s.resolved_var_symbols.get(expr.id, set())),
                        set(s.resolved_var_classes.get(expr.id, set())),
                    )
                if expr.id in s.symbol_imports:
                    t_mod, t_name = s.symbol_imports[expr.id]
                    if _is_internal_project_module(t_mod, known_modules):
                        syms, clss, _ = _resolve_imported_module_member(t_mod, t_name)
                        return syms, clss
                    return set(), set()
        elif isinstance(expr, ast.Attribute):
            base_mod = _resolve_dotted_module_expr(expr.value, scope)
            if base_mod is not None and _is_internal_project_module(base_mod, known_modules):
                syms, clss, _ = _resolve_imported_module_member(base_mod, expr.attr)
                return syms, clss
            cls_target = _resolve_class_expr(expr.value, scope)
            if cls_target is not None:
                return set(_resolve_class_methods(cls_target, expr.attr)), set()
            if (
                isinstance(expr.value, ast.Name)
                and expr.value.id in ("self", "cls")
                and scope.enclosing_class is not None
            ):
                return set(_resolve_class_methods(scope.enclosing_class, expr.attr)), set()
            if (
                isinstance(expr.value, ast.Name)
                and expr.value.id == "bot"
                and _lookup_module_alias("bot", scope) is None
            ):
                return set(_resolve_class_methods(("bot", ("ACGNStockBot",)), expr.attr)), set()
            if isinstance(expr.value, ast.Name):
                for s in _iter_lexical_chain(scope):
                    if expr.value.id in s.instance_var_classes:
                        found_methods: set[SymbolId] = set()
                        for inst_cls in sorted(s.instance_var_classes[expr.value.id]):
                            found_methods.update(_resolve_class_methods(inst_cls, expr.attr))
                        return found_methods, set()
        return set(), set()

    # 解析區域／模組變數別名（含 fn = lambda: ...、fn = mod.helper、m = mod、fn = getattr(...)、s = bot.store 及 mod.install(...) 注入）
    for _pass in range(2):
        for scope in all_scopes:
            for var_name, rhs_list in scope.raw_assignments.items():
                for rhs in rhs_list:
                    if _is_store_var_or_attr(rhs, scope):
                        scope.store_vars.add(var_name)
                        continue
                    if isinstance(rhs, ast.Attribute) and _is_store_var_or_attr(rhs.value, scope):
                        scope.store_method_vars[var_name] = rhs.attr
                        continue
                    rhs_mod = _resolve_dotted_module_expr(rhs, scope)
                    if rhs_mod is not None:
                        scope.module_aliases[var_name] = rhs_mod
                        continue
                    if _is_external_attr_chain(rhs, scope):
                        scope.external_callable_vars.add(var_name)
                        continue
                    if (
                        isinstance(rhs, ast.Call)
                        and isinstance(rhs.func, ast.Name)
                        and rhs.func.id == "getattr"
                    ):
                        if rhs.args:
                            ga_recv = rhs.args[0]
                            if (
                                len(rhs.args) >= 2
                                and isinstance(rhs.args[1], ast.Constant)
                                and rhs.args[1].value == "store"
                                and isinstance(ga_recv, ast.Name)
                                and (
                                    ga_recv.id == "bot"
                                    or (
                                        ga_recv.id in ("self", "cls")
                                        and scope.enclosing_class is not None
                                    )
                                )
                            ):
                                scope.store_vars.add(var_name)
                                continue
                            if _is_store_var_or_attr(ga_recv, scope):
                                attr_label = (
                                    rhs.args[1].value
                                    if (
                                        len(rhs.args) >= 2
                                        and isinstance(rhs.args[1], ast.Constant)
                                        and isinstance(rhs.args[1].value, str)
                                    )
                                    else "<getattr>"
                                )
                                scope.store_method_vars[var_name] = attr_label
                            ga_mod = _resolve_dotted_module_expr(ga_recv, scope)
                            if (
                                _is_store_var_or_attr(ga_recv, scope)
                                or (
                                    ga_mod is not None
                                    and _is_internal_project_module(ga_mod, known_modules)
                                )
                                or (
                                    isinstance(ga_recv, ast.Name)
                                    and (
                                        ga_recv.id == "bot"
                                        or (
                                            ga_recv.id in ("self", "cls")
                                            and scope.enclosing_class is not None
                                        )
                                    )
                                )
                            ):
                                scope.internal_getattr_vars.add(var_name)
                        scope.dynamic_vars[var_name] = "dynamic_getattr_call"
                        continue
                    if isinstance(rhs, ast.Subscript):
                        scope.dynamic_vars[var_name] = "dynamic_subscript_call"
                        continue
                    syms, clss = _resolve_callable_value_expr(rhs, scope)
                    if syms:
                        scope.resolved_var_symbols[var_name].update(syms)
                    if clss:
                        scope.resolved_var_classes[var_name].update(clss)
                    if isinstance(rhs, ast.Call):
                        inst_cls = _resolve_class_expr(rhs.func, scope)
                        if inst_cls is not None:
                            scope.instance_var_classes[var_name].add(inst_cls)

            # 支援 bot.py 透過 _sub_mod.install(fn=..., ViewCls=...) 注入符號至子模組命名空間
            for call_node in _iter_sync_body_calls(scope.roots, scope.valid_tc_if_ids):
                if isinstance(call_node.func, ast.Attribute) and call_node.func.attr == "install":
                    target_mod = _resolve_dotted_module_expr(call_node.func.value, scope)
                    if (
                        target_mod is not None
                        and _is_internal_project_module(target_mod, known_modules)
                        and target_mod in module_scopes
                    ):
                        target_mod_scope = module_scopes[target_mod]
                        for kw in call_node.keywords:
                            if kw.arg is None:
                                continue
                            if (
                                isinstance(kw.value, ast.Name)
                                and kw.value.id == "bot"
                                and kw.arg == "bot"
                            ):
                                continue
                            syms, clss = _resolve_callable_value_expr(kw.value, scope)
                            if syms:
                                target_mod_scope.resolved_var_symbols[kw.arg].update(syms)
                            if clss:
                                target_mod_scope.resolved_var_classes[kw.arg].update(clss)

    bad_connect_offload: list[tuple[str, int]] = []
    direct_db_sync: set[SymbolId] = set()
    sync_calls: dict[SymbolId, set[SymbolId]] = defaultdict(set)
    async_resolved_calls: list[tuple[_ScopeInfo, ast.Call, set[SymbolId]]] = []
    async_direct_store_hits: list[tuple[str, str, int, str]] = []
    unresolved_calls: list[UnresolvedCallDiagnostic] = []

    def _record_unresolved(scope: _ScopeInfo, call_node: ast.Call, reason: str) -> None:
        unresolved_calls.append(
            UnresolvedCallDiagnostic(
                file=scope.rel_name,
                caller=scope.symbol_id,
                lineno=call_node.lineno,
                expr=ast.unparse(call_node),
                reason=reason,
            )
        )

    def _class_init_symbols(clss: set[ClassKey]) -> set[SymbolId]:
        out: set[SymbolId] = set()
        for c_key in sorted(clss):
            out.update(_resolve_class_methods(c_key, "__init__"))
        return out

    def _resolve_call_node(
        scope: _ScopeInfo, call_node: ast.Call
    ) -> tuple[set[SymbolId], str | None]:
        """解析單一 ast.Call。回傳 (目標 SymbolId 集合, 直接觸碰 store 的目標名稱或 None)。"""
        func = call_node.func

        # A. 直接 store.<method>(...) 呼叫
        if isinstance(func, ast.Attribute) and _is_store_var_or_attr(func.value, scope):
            return set(), f"store.{func.attr}"

        # B. 立即呼叫 Lambda：(lambda: ...)()
        if isinstance(func, ast.Lambda):
            lam_sym = lambda_symbols.get(id(func))
            return ({lam_sym} if lam_sym else set()), None

        # C. 動態呼叫回傳值：getattr(...)() 或其他高階動態表達式
        if isinstance(func, ast.Call):
            if isinstance(func.func, ast.Name) and func.func.id == "getattr":
                _record_unresolved(scope, call_node, "dynamic_getattr_call")
                if func.args and _is_store_var_or_attr(func.args[0], scope):
                    attr_label = (
                        func.args[1].value
                        if (
                            len(func.args) >= 2
                            and isinstance(func.args[1], ast.Constant)
                            and isinstance(func.args[1].value, str)
                        )
                        else "<getattr>"
                    )
                    return set(), f"store.{attr_label}"
            else:
                _record_unresolved(scope, call_node, "dynamic_computed_call")
            return set(), None

        # D. 動態索引呼叫：handlers[key]() / globals()[name]()
        if isinstance(func, ast.Subscript):
            _record_unresolved(scope, call_node, "dynamic_subscript_call")
            return set(), None

        # E. 裸名稱呼叫：fn() / alias() / ClassName()
        if isinstance(func, ast.Name):
            name = func.id
            for s in _iter_lexical_chain(scope):
                if name in s.local_defs:
                    return {s.local_defs[name]}, None
                if name in s.local_classes:
                    return _class_init_symbols({s.local_classes[name]}), None
                if name in s.store_method_vars:
                    if name in s.dynamic_vars:
                        _record_unresolved(scope, call_node, s.dynamic_vars[name])
                    return set(), f"store.{s.store_method_vars[name]}"
                if name in s.resolved_var_symbols or name in s.resolved_var_classes:
                    targets = set(s.resolved_var_symbols.get(name, set()))
                    targets.update(_class_init_symbols(s.resolved_var_classes.get(name, set())))
                    return targets, None
                if name in s.dynamic_vars:
                    _record_unresolved(scope, call_node, s.dynamic_vars[name])
                    return set(), None
                if name in s.external_callable_vars:
                    return set(), None
                if name in s.symbol_imports:
                    t_mod, t_name = s.symbol_imports[name]
                    if not _is_internal_project_module(t_mod, known_modules):
                        return set(), None
                    syms, clss, found = _resolve_imported_module_member(t_mod, t_name)
                    if found:
                        return syms | _class_init_symbols(clss), None
                    _record_unresolved(scope, call_node, "unresolved_internal_import")
                    return set(), None
                if name in s.param_names:
                    _record_unresolved(scope, call_node, "unresolved_callable_param")
                    return set(), None
                if name in s.annotated_only_names:
                    _record_unresolved(scope, call_node, "unresolved_uninjected_symbol")
                    return set(), None

            if name in builtin_names:
                return set(), None
            _record_unresolved(scope, call_node, "unresolved_bare_name")
            return set(), None

        # F. 屬性呼叫：mod.fn() / self.method() / bot.method() / ClassName.method() / super().method()
        if isinstance(func, ast.Attribute):
            val = func.value
            attr = func.attr

            # F1. 模組（含別名與多層套件路徑）屬性呼叫
            mod_target = _resolve_dotted_module_expr(val, scope)
            if mod_target is not None:
                if not _is_internal_project_module(mod_target, known_modules):
                    return set(), None
                syms, clss, found = _resolve_imported_module_member(mod_target, attr)
                if found:
                    return syms | _class_init_symbols(clss), None
                _record_unresolved(scope, call_node, "unresolved_internal_module_attr")
                return set(), None

            # F2. 內部類別靜態／類別方法呼叫：MyClass.method()
            cls_target = _resolve_class_expr(val, scope)
            if cls_target is not None:
                m_syms = _resolve_class_methods(cls_target, attr)
                if m_syms:
                    return set(m_syms), None
                if (
                    not _class_hierarchy_has_external_base(cls_target)
                    or attr not in _KNOWN_EXTERNAL_BASE_METHODS
                ):
                    _record_unresolved(scope, call_node, "unresolved_class_method")
                return set(), None

            # F3. super().method()
            if (
                isinstance(val, ast.Call)
                and isinstance(val.func, ast.Name)
                and val.func.id == "super"
                and scope.enclosing_class is not None
            ):
                m_syms = _resolve_class_methods(
                    scope.enclosing_class, attr, skip_self_class=True
                )
                if m_syms:
                    return set(m_syms), None
                if not _class_hierarchy_has_external_base(scope.enclosing_class):
                    _record_unresolved(scope, call_node, "unresolved_super_method")
                return set(), None

            # F4. self.method() / cls.method() 依目前所屬類別解析
            if (
                isinstance(val, ast.Name)
                and val.id in ("self", "cls")
                and scope.enclosing_class is not None
            ):
                m_syms = _resolve_class_methods(scope.enclosing_class, attr)
                if m_syms:
                    return set(m_syms), None
                if (
                    not _self_or_mixin_hosts_have_external_base(scope.enclosing_class)
                    or attr not in _KNOWN_EXTERNAL_BASE_METHODS
                ):
                    _record_unresolved(scope, call_node, "unresolved_self_method")
                return set(), None

            # F5. bot.method() 依 bot.py 的 ACGNStockBot 解析
            if (
                isinstance(val, ast.Name)
                and val.id == "bot"
                and _lookup_module_alias("bot", scope) is None
            ):
                bot_cls_key: ClassKey = ("bot", ("ACGNStockBot",))
                m_syms = _resolve_class_methods(bot_cls_key, attr)
                if m_syms:
                    return set(m_syms), None
                if attr not in _KNOWN_EXTERNAL_BASE_METHODS:
                    _record_unresolved(scope, call_node, "unresolved_bot_method")
                return set(), None

            # F6. 區域變數持有已知內部類別實例，或持有對內部物件呼叫 getattr(...) 取得之動態物件
            if isinstance(val, ast.Name):
                for s in _iter_lexical_chain(scope):
                    if val.id in s.instance_var_classes:
                        found_methods: set[SymbolId] = set()
                        for inst_cls in sorted(s.instance_var_classes[val.id]):
                            found_methods.update(_resolve_class_methods(inst_cls, attr))
                        return found_methods, None
                    if val.id in s.internal_getattr_vars:
                        _record_unresolved(scope, call_node, "dynamic_getattr_receiver_call")
                        return set(), None

            # F7. 對內部物件（self / bot / 內部模組）使用 getattr(...) 取回物件後再呼叫其方法
            if (
                isinstance(val, ast.Call)
                and isinstance(val.func, ast.Name)
                and val.func.id == "getattr"
                and val.args
            ):
                ga_target = val.args[0]
                ga_mod = _resolve_dotted_module_expr(ga_target, scope)
                is_internal_ga = (
                    _is_store_var_or_attr(ga_target, scope)
                    or (ga_mod is not None and _is_internal_project_module(ga_mod, known_modules))
                    or (
                        isinstance(ga_target, ast.Name)
                        and (
                            ga_target.id == "bot"
                            or (ga_target.id in ("self", "cls") and scope.enclosing_class is not None)
                        )
                    )
                )
                if is_internal_ga:
                    _record_unresolved(scope, call_node, "dynamic_getattr_receiver_call")
                return set(), None

            return set(), None

        return set(), None

    def _is_connect_offload_arg(arg_expr: ast.expr, scope: _ScopeInfo) -> bool:
        if isinstance(arg_expr, ast.Attribute) and arg_expr.attr == "_connect":
            return True
        if (
            isinstance(arg_expr, ast.Call)
            and isinstance(arg_expr.func, ast.Name)
            and arg_expr.func.id == "getattr"
            and len(arg_expr.args) >= 2
            and _is_store_var_or_attr(arg_expr.args[0], scope)
            and isinstance(arg_expr.args[1], ast.Constant)
            and arg_expr.args[1].value == "_connect"
        ):
            return True
        if isinstance(arg_expr, ast.Name):
            for s in _iter_lexical_chain(scope):
                if s.store_method_vars.get(arg_expr.id) == "_connect":
                    return True
        return False

    _OFFLOAD_CALL_NAMES = frozenset({"_run_db", "to_thread", "run_in_executor"})
    _HOF_FIRST_ARG_BUILTINS = frozenset({"map", "filter"})
    _HOF_KEY_KW_BUILTINS = frozenset({"sorted", "min", "max"})
    _HOF_FIRST_ARG_MOD_ATTRS = frozenset(
        {
            ("builtins", "map"),
            ("builtins", "filter"),
            ("functools", "reduce"),
            ("itertools", "starmap"),
            ("itertools", "filterfalse"),
            ("itertools", "takewhile"),
            ("itertools", "dropwhile"),
        }
    )
    _HOF_KEY_KW_MOD_ATTRS = frozenset(
        {
            ("builtins", "sorted"),
            ("builtins", "min"),
            ("builtins", "max"),
            ("itertools", "groupby"),
            ("heapq", "nsmallest"),
            ("heapq", "nlargest"),
        }
    )

    def _is_shadowed_non_external_name(name: str, scope: _ScopeInfo) -> bool:
        for s in _iter_lexical_chain(scope):
            if (
                name in s.local_defs
                or name in s.local_classes
                or name in s.resolved_var_symbols
                or name in s.resolved_var_classes
                or name in s.param_names
            ):
                return True
            if name in s.symbol_imports:
                t_mod, _ = s.symbol_imports[name]
                return _is_internal_project_module(t_mod, known_modules)
        return False

    def _lookup_external_imported_pair(name: str, scope: _ScopeInfo) -> tuple[str, str] | None:
        for s in _iter_lexical_chain(scope):
            if name in s.symbol_imports:
                return s.symbol_imports[name]
            if name in s.local_defs or name in s.local_classes or name in s.param_names:
                return None
        return None

    def _iter_eager_hof_callback_args(scope: _ScopeInfo, call_node: ast.Call) -> list[ast.expr]:
        """擷取 map / filter / sorted(key=...) / min(key=...) / max(key=...) 等同步高階函式的 callable 參數，明確排除 offload API。"""
        func = call_node.func
        if isinstance(func, ast.Attribute) and func.attr in _OFFLOAD_CALL_NAMES:
            return []
        if isinstance(func, ast.Name) and func.id in _OFFLOAD_CALL_NAMES:
            return []

        callbacks: list[ast.expr] = []
        is_first_arg_hof = False
        is_key_kw_hof = False
        is_groupby = False

        if isinstance(func, ast.Name):
            fname = func.id
            if not _is_shadowed_non_external_name(fname, scope):
                imp_pair = _lookup_external_imported_pair(fname, scope)
                if imp_pair is not None:
                    if imp_pair in _HOF_FIRST_ARG_MOD_ATTRS:
                        is_first_arg_hof = True
                    if imp_pair in _HOF_KEY_KW_MOD_ATTRS:
                        is_key_kw_hof = True
                        is_groupby = imp_pair == ("itertools", "groupby")
                else:
                    if fname in _HOF_FIRST_ARG_BUILTINS:
                        is_first_arg_hof = True
                    elif fname in _HOF_KEY_KW_BUILTINS:
                        is_key_kw_hof = True
        elif isinstance(func, ast.Attribute):
            mod_target = _resolve_dotted_module_expr(func.value, scope)
            if mod_target is not None:
                pair = (mod_target, func.attr)
                if pair in _HOF_FIRST_ARG_MOD_ATTRS:
                    is_first_arg_hof = True
                if pair in _HOF_KEY_KW_MOD_ATTRS:
                    is_key_kw_hof = True
                    is_groupby = pair == ("itertools", "groupby")
            elif func.attr == "sort":
                is_key_kw_hof = True

        if is_first_arg_hof:
            if call_node.args:
                first_arg = call_node.args[0]
                if not (isinstance(first_arg, ast.Constant) and first_arg.value is None):
                    callbacks.append(first_arg)
            for kw in call_node.keywords:
                if kw.arg in ("function", "predicate") and not (
                    isinstance(kw.value, ast.Constant) and kw.value.value is None
                ):
                    callbacks.append(kw.value)

        if is_key_kw_hof:
            for kw in call_node.keywords:
                if kw.arg == "key" and not (
                    isinstance(kw.value, ast.Constant) and kw.value.value is None
                ):
                    callbacks.append(kw.value)
            if is_groupby and len(call_node.args) >= 2 and not (
                isinstance(call_node.args[1], ast.Constant) and call_node.args[1].value is None
            ):
                callbacks.append(call_node.args[1])

        return callbacks

    def _resolve_callback_arg(
        scope: _ScopeInfo, call_node: ast.Call, cb_expr: ast.expr
    ) -> tuple[set[SymbolId], str | None]:
        """解析傳入同步高階函式的 callable 參數是否指向 store 方法或同步 DB 函式。"""
        # 展開 functools.partial(inner_cb, ...)
        while (
            isinstance(cb_expr, ast.Call)
            and cb_expr.args
            and (
                (isinstance(cb_expr.func, ast.Name) and cb_expr.func.id == "partial")
                or (
                    isinstance(cb_expr.func, ast.Attribute)
                    and cb_expr.func.attr == "partial"
                    and _resolve_dotted_module_expr(cb_expr.func.value, scope) == "functools"
                )
            )
        ):
            cb_expr = cb_expr.args[0]

        if isinstance(cb_expr, ast.Attribute) and _is_store_var_or_attr(cb_expr.value, scope):
            return set(), f"store.{cb_expr.attr}"

        if (
            isinstance(cb_expr, ast.Call)
            and isinstance(cb_expr.func, ast.Name)
            and cb_expr.func.id == "getattr"
            and cb_expr.args
        ):
            ga_recv = cb_expr.args[0]
            if _is_store_var_or_attr(ga_recv, scope):
                _record_unresolved(scope, call_node, "dynamic_getattr_call")
                attr_label = (
                    cb_expr.args[1].value
                    if (
                        len(cb_expr.args) >= 2
                        and isinstance(cb_expr.args[1], ast.Constant)
                        and isinstance(cb_expr.args[1].value, str)
                    )
                    else "<getattr>"
                )
                return set(), f"store.{attr_label}"
            ga_mod = _resolve_dotted_module_expr(ga_recv, scope)
            if (
                (ga_mod is not None and _is_internal_project_module(ga_mod, known_modules))
                or (
                    isinstance(ga_recv, ast.Name)
                    and (
                        ga_recv.id == "bot"
                        or (ga_recv.id in ("self", "cls") and scope.enclosing_class is not None)
                    )
                )
            ):
                _record_unresolved(scope, call_node, "dynamic_getattr_call")
                return set(), None

        if isinstance(cb_expr, ast.Name):
            for s in _iter_lexical_chain(scope):
                if cb_expr.id in s.store_method_vars:
                    if cb_expr.id in s.dynamic_vars:
                        _record_unresolved(scope, call_node, s.dynamic_vars[cb_expr.id])
                    return set(), f"store.{s.store_method_vars[cb_expr.id]}"
                if cb_expr.id in s.dynamic_vars:
                    _record_unresolved(scope, call_node, s.dynamic_vars[cb_expr.id])
                    return set(), None
                if cb_expr.id in s.param_names:
                    _record_unresolved(scope, call_node, "unresolved_callable_param")
                    return set(), None
                if cb_expr.id in s.annotated_only_names:
                    _record_unresolved(scope, call_node, "unresolved_uninjected_symbol")
                    return set(), None

        syms, clss = _resolve_callable_value_expr(cb_expr, scope)
        return syms | _class_init_symbols(clss), None

    # 掃描每個獨立作用域自身的直接呼叫（巢狀 def / async def / lambda 均已各自獨立成 scope）
    for scope in all_scopes:
        for call_node in _iter_sync_body_calls(scope.roots, scope.valid_tc_if_ids):
            if (
                isinstance(call_node.func, ast.Attribute)
                and call_node.func.attr in ("_run_db", "to_thread")
                and call_node.args
                and _is_connect_offload_arg(call_node.args[0], scope)
            ):
                bad_connect_offload.append((scope.rel_name, call_node.lineno))

            resolutions = [_resolve_call_node(scope, call_node)]
            for cb_arg in _iter_eager_hof_callback_args(scope, call_node):
                resolutions.append(_resolve_callback_arg(scope, call_node, cb_arg))

            if scope.kind == "func" and scope.symbol_id is not None:
                for targets, direct_store_target in resolutions:
                    if not scope.is_async:
                        if direct_store_target is not None:
                            direct_db_sync.add(scope.symbol_id)
                        if targets:
                            sync_calls[scope.symbol_id].update(targets)
                    else:
                        if direct_store_target is not None:
                            async_direct_store_hits.append(
                                (
                                    scope.rel_name,
                                    ".".join(scope.symbol_id.qualname),
                                    call_node.lineno,
                                    direct_store_target,
                                )
                            )
                        elif targets:
                            async_resolved_calls.append((scope, call_node, targets))

    # Fixed-point 傳播（僅在同步 SymbolId 之間傳播；async SymbolId 不會成為同步 DB 污染源）
    db_touching_symbols: set[SymbolId] = set(direct_db_sync)
    changed = True
    while changed:
        changed = False
        for caller_sym, callee_syms in sync_calls.items():
            if caller_sym not in db_touching_symbols and (callee_syms & db_touching_symbols):
                db_touching_symbols.add(caller_sym)
                changed = True

    direct_hits: list[tuple[str, str, int, str]] = list(async_direct_store_hits)
    for scope, call_node, targets in async_resolved_calls:
        assert scope.symbol_id is not None
        hit_syms = sorted(
            (t for t in targets if t in db_touching_symbols),
            key=lambda s: (s.module, s.qualname),
        )
        for hit_sym in hit_syms:
            direct_hits.append(
                (
                    scope.rel_name,
                    ".".join(scope.symbol_id.qualname),
                    call_node.lineno,
                    hit_sym.display(),
                )
            )

    direct_hits.sort(key=lambda item: (item[0], item[2], item[1], item[3]))
    bad_connect_offload.sort()

    return SqliteOffloadScanResult(
        bad_connect_offload=bad_connect_offload,
        direct_hits=direct_hits,
        db_touching_symbols=db_touching_symbols,
        unresolved_calls=unresolved_calls,
    )


def _scan_sqlite_offload_violations(
    file_sources: list[tuple[str, str]],
    *,
    unresolved_allowlist: frozenset[tuple[str, str, str]] = SQLITE_OFFLOAD_UNRESOLVED_ALLOWLIST,
) -> tuple[list[tuple[str, int]], list[tuple[str, str, int, str]]]:
    """合併掃描 bot.py + acgnbot/**/*.py 的 AST 與跨檔 SymbolId Call-Graph。

    回傳 (_connect 違規清單, 阻擋性違規清單)，其中未列入白名單的未解析內部／動態呼叫亦會一併納入違規清單（fail-closed）。
    """
    res = _analyze_sqlite_offload(file_sources)
    blocking_hits: list[tuple[str, str, int, str]] = list(res.direct_hits)
    existing_store_ga_loc = {
        (f, fn, ln) for f, fn, ln, tgt in blocking_hits if tgt.startswith("store.")
    }
    for diag in res.unexpected_unresolved_calls(unresolved_allowlist):
        caller_name = ".".join(diag.caller.qualname) if diag.caller else "<module>"
        loc = (diag.file, caller_name, diag.lineno)
        if diag.reason == "dynamic_getattr_call" and loc in existing_store_ga_loc:
            continue
        blocking_hits.append(
            (diag.file, caller_name, diag.lineno, f"<unresolved:{diag.reason}:{diag.expr}>")
        )
    blocking_hits.sort(key=lambda item: (item[0], item[2], item[1], item[3]))
    return res.bad_connect_offload, blocking_hits


def _find_runtime_bot_imports(source: str, rel_name: str) -> list[tuple[str, int, str]]:
    """掃描單一子模組 AST，回傳在合法 `typing.TYPE_CHECKING` 區塊以外執行期靜態或動態匯入 `bot`（或未知動態匯入目標）的違規清單。"""
    import ast

    tree = ast.parse(source, filename=rel_name)
    valid_tc_if_ids = _collect_valid_type_checking_if_ids(tree)
    violations: list[tuple[str, int, str]] = []
    TryNodes = (ast.Try, ast.TryStar) if hasattr(ast, "TryStar") else (ast.Try,)
    MatchNodes = (ast.Match,) if hasattr(ast, "Match") else ()
    active_call_specs: set[
        tuple[int, frozenset[str], tuple[tuple[str, str | None], ...]]
    ] = set()

    class _DynScope:
        def __init__(
            self,
            parent: _DynScope | None = None,
            local_bind_counts: dict[str, int] | None = None,
        ) -> None:
            self.parent = parent
            self.module_aliases: dict[str, str] = (
                {"__builtins__": "builtins"} if parent is None else {}
            )
            self.func_aliases: set[str] = {"__import__"} if parent is None else set()
            self.str_consts: dict[str, str | None] = {}
            self.local_bind_counts: dict[str, int] = local_bind_counts or {}
            self.local_funcs: dict[str, tuple[ast.AST, _DynScope]] = {}

        def lookup_local_func(self, name: str) -> tuple[ast.AST, _DynScope] | None:
            cur: _DynScope | None = self
            while cur is not None:
                if name in cur.local_funcs:
                    return cur.local_funcs[name]
                if name in cur.local_bind_counts:
                    return None
                cur = cur.parent
            return None

        def lookup_module(self, name: str) -> str | None:
            cur: _DynScope | None = self
            while cur is not None:
                if name in cur.module_aliases:
                    return cur.module_aliases[name]
                if name in cur.local_bind_counts:
                    return None
                cur = cur.parent
            return None

        def is_dyn_func_name(self, name: str) -> bool:
            cur: _DynScope | None = self
            while cur is not None:
                if name in cur.func_aliases:
                    return True
                if name in cur.local_bind_counts and cur.parent is not None:
                    return False
                cur = cur.parent
            return False

        def lookup_static_str(self, name: str) -> str | None:
            cur: _DynScope | None = self
            depth = 0
            while cur is not None:
                if name in cur.str_consts:
                    val = cur.str_consts[name]
                    if val is None:
                        return None
                    # 跨閉包讀取外層變數時，僅在該外層變數於整個外層作用域只被賦值一次時才信任其常數值
                    if depth > 0 and cur.local_bind_counts.get(name, 0) != 1:
                        return None
                    return val
                if name in cur.local_bind_counts:
                    return None
                cur = cur.parent
                depth += 1
            return None

    def _resolve_provider_module(expr: ast.expr, scope: _DynScope) -> str | None:
        if isinstance(expr, ast.Name):
            return scope.lookup_module(expr.id)
        return None

    def _is_dyn_import_callable(expr: ast.expr, scope: _DynScope) -> bool:
        if isinstance(expr, ast.Name):
            return scope.is_dyn_func_name(expr.id)
        if isinstance(expr, ast.Attribute):
            prov = _resolve_provider_module(expr.value, scope)
            if prov == "importlib" and expr.attr in ("import_module", "__import__"):
                return True
            if prov == "builtins" and expr.attr == "__import__":
                return True
            return False
        if isinstance(expr, ast.Subscript):
            prov = _resolve_provider_module(expr.value, scope)
            if (
                prov == "builtins"
                and isinstance(expr.slice, ast.Constant)
                and expr.slice.value == "__import__"
            ):
                return True
            return False
        if (
            isinstance(expr, ast.Call)
            and isinstance(expr.func, ast.Name)
            and expr.func.id == "getattr"
            and len(expr.args) >= 2
        ):
            prov = _resolve_provider_module(expr.args[0], scope)
            if prov in ("importlib", "builtins"):
                attr_val = _eval_static_str(expr.args[1], scope)
                if attr_val is None:
                    return True
                if prov == "importlib" and attr_val in ("import_module", "__import__"):
                    return True
                if prov == "builtins" and attr_val == "__import__":
                    return True
        return False

    def _eval_static_str(expr: ast.expr, scope: _DynScope) -> str | None:
        if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
            return expr.value
        if isinstance(expr, ast.Name):
            return scope.lookup_static_str(expr.id)
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
            lhs = _eval_static_str(expr.left, scope)
            rhs = _eval_static_str(expr.right, scope)
            if lhs is not None and rhs is not None:
                return lhs + rhs
            return None
        if isinstance(expr, ast.JoinedStr):
            parts: list[str] = []
            for part in expr.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    parts.append(part.value)
                elif (
                    isinstance(part, ast.FormattedValue)
                    and part.conversion == -1
                    and part.format_spec is None
                ):
                    sub_val = _eval_static_str(part.value, scope)
                    if sub_val is None:
                        return None
                    parts.append(sub_val)
                else:
                    return None
            return "".join(parts)
        return None

    def _bind_callable_or_module_only(
        target: ast.AST, value: ast.expr, scope: _DynScope
    ) -> None:
        if isinstance(target, ast.Name):
            if _is_dyn_import_callable(value, scope):
                scope.func_aliases.add(target.id)
            else:
                prov = _resolve_provider_module(value, scope)
                if prov is not None:
                    scope.module_aliases[target.id] = prov
            if isinstance(value, ast.Lambda):
                scope.local_funcs[target.id] = (value, scope)
            elif isinstance(value, ast.Name):
                found_fn = scope.lookup_local_func(value.id)
                if found_fn is not None:
                    scope.local_funcs[target.id] = found_fn
        elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(
            value, (ast.Tuple, ast.List)
        ):
            if len(target.elts) == len(value.elts):
                for t_el, v_el in zip(target.elts, value.elts):
                    _bind_callable_or_module_only(t_el, v_el, scope)

    def _bind_assignment_runtime(
        target: ast.AST, value: ast.expr, scope: _DynScope
    ) -> None:
        if isinstance(target, ast.Name):
            _bind_callable_or_module_only(target, value, scope)
            scope.str_consts[target.id] = _eval_static_str(value, scope)
        elif isinstance(target, (ast.Tuple, ast.List)):
            if isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
                for t_el, v_el in zip(target.elts, value.elts):
                    _bind_assignment_runtime(t_el, v_el, scope)
            else:
                for nm in _extract_target_bound_names(target):
                    scope.str_consts[nm] = None
        else:
            for nm in _extract_target_bound_names(target):
                scope.str_consts[nm] = None

    def _collect_scope_callable_aliases(roots: list[ast.AST], scope: _DynScope) -> None:
        for _pass in range(2):
            for node in _iter_isolated_scope_nodes(roots, valid_tc_if_ids):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "importlib":
                            scope.module_aliases[alias.asname or "importlib"] = "importlib"
                        elif alias.name.startswith("importlib.") and alias.asname is None:
                            scope.module_aliases["importlib"] = "importlib"
                        elif alias.name == "builtins":
                            scope.module_aliases[alias.asname or "builtins"] = "builtins"
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    if node.module == "importlib":
                        for alias in node.names:
                            if alias.name in ("import_module", "__import__"):
                                scope.func_aliases.add(alias.asname or alias.name)
                    elif node.module == "builtins":
                        for alias in node.names:
                            if alias.name == "__import__":
                                scope.func_aliases.add(alias.asname or alias.name)
                elif isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        _bind_callable_or_module_only(tgt, node.value, scope)
                elif isinstance(node, ast.AnnAssign) and node.value is not None:
                    _bind_callable_or_module_only(node.target, node.value, scope)
                elif isinstance(node, ast.NamedExpr):
                    _bind_callable_or_module_only(node.target, node.value, scope)

    def _is_bot_module_name(mod_name: str) -> bool:
        return mod_name == "bot" or mod_name.startswith("bot.")

    def _is_forbidden_dyn_import_call(call_node: ast.Call, scope: _DynScope) -> bool:
        """Fail-closed 判定：動態匯入目標必須能靜態解析為已知非 `bot` 的字串常數，否則一律視為違規。"""
        if any(isinstance(a, ast.Starred) for a in call_node.args) or any(
            kw.arg is None for kw in call_node.keywords
        ):
            return True

        target_expr: ast.expr | None = call_node.args[0] if call_node.args else None
        if target_expr is None:
            for kw in call_node.keywords:
                if kw.arg == "name":
                    target_expr = kw.value
                    break
        if target_expr is None:
            return True

        mod_str = _eval_static_str(target_expr, scope)
        if mod_str is None or not mod_str or _is_bot_module_name(mod_str):
            return True

        pkg_expr: ast.expr | None = None
        for kw in call_node.keywords:
            if kw.arg == "package":
                pkg_expr = kw.value
                break
        if mod_str.startswith("."):
            if pkg_expr is None and len(call_node.args) >= 2:
                pkg_expr = call_node.args[1]
            if pkg_expr is None:
                return True

        if pkg_expr is not None:
            pkg_str = _eval_static_str(pkg_expr, scope)
            if pkg_str is None or _is_bot_module_name(pkg_str):
                return True

        return False

    def _extract_fn_params(args_node: ast.arguments) -> set[str]:
        all_args = (
            list(args_node.posonlyargs)
            + list(args_node.args)
            + list(args_node.kwonlyargs)
            + ([args_node.vararg] if args_node.vararg else [])
            + ([args_node.kwarg] if args_node.kwarg else [])
        )
        return {a.arg for a in all_args}

    def _iter_param_defaults(args_node: ast.arguments) -> list[tuple[str, ast.expr]]:
        pos_args = list(args_node.posonlyargs) + list(args_node.args)
        pairs: list[tuple[str, ast.expr]] = []
        if args_node.defaults:
            offset = len(pos_args) - len(args_node.defaults)
            for arg_obj, def_expr in zip(pos_args[offset:], args_node.defaults):
                pairs.append((arg_obj.arg, def_expr))
        for kw_arg, kw_def in zip(args_node.kwonlyargs, args_node.kw_defaults):
            if kw_def is not None:
                pairs.append((kw_arg.arg, kw_def))
        return pairs

    def _bind_default_param_aliases(
        args_node: ast.arguments, outer_scope: _DynScope, child_scope: _DynScope
    ) -> None:
        for param_name, def_expr in _iter_param_defaults(args_node):
            if _is_dyn_import_callable(def_expr, outer_scope):
                child_scope.func_aliases.add(param_name)
            else:
                prov = _resolve_provider_module(def_expr, outer_scope)
                if prov is not None:
                    child_scope.module_aliases[param_name] = prov

    def _scan_call_with_dyn_import_args(call_node: ast.Call, caller_scope: _DynScope) -> None:
        """處理呼叫點將已知動態匯入函式／模組作為引數傳入（含區域函式、Lambda 與非區域高階呼叫）。"""
        has_dyn_callable_arg = any(
            _is_dyn_import_callable(a, caller_scope) for a in call_node.args
        ) or any(_is_dyn_import_callable(kw.value, caller_scope) for kw in call_node.keywords)
        has_provider_mod_arg = any(
            _resolve_provider_module(a, caller_scope) in ("importlib", "builtins")
            for a in call_node.args
        ) or any(
            _resolve_provider_module(kw.value, caller_scope) in ("importlib", "builtins")
            for kw in call_node.keywords
        )
        if not has_dyn_callable_arg and not has_provider_mod_arg:
            return

        target_pair: tuple[ast.AST, _DynScope] | None = None
        if isinstance(call_node.func, ast.Lambda):
            target_pair = (call_node.func, caller_scope)
        elif isinstance(call_node.func, ast.Name):
            target_pair = caller_scope.lookup_local_func(call_node.func.id)

        if target_pair is None:
            if has_dyn_callable_arg:
                violations.append((rel_name, call_node.lineno, ast.unparse(call_node)))
            return

        fn_node, def_scope = target_pair
        if not isinstance(fn_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            return

        fn_args = fn_node.args
        pos_params = [a.arg for a in list(fn_args.posonlyargs) + list(fn_args.args)]
        kwonly_params = [a.arg for a in fn_args.kwonlyargs]
        all_named = set(pos_params) | set(kwonly_params)

        bound_vals: dict[str, tuple[ast.expr, _DynScope]] = {}
        for pname, def_expr in _iter_param_defaults(fn_args):
            bound_vals[pname] = (def_expr, def_scope)

        for idx, arg_expr in enumerate(call_node.args):
            if isinstance(arg_expr, ast.Starred):
                break
            if idx < len(pos_params):
                bound_vals[pos_params[idx]] = (arg_expr, caller_scope)
        for kw in call_node.keywords:
            if kw.arg is not None and kw.arg in all_named:
                bound_vals[kw.arg] = (kw.value, caller_scope)

        params = _extract_fn_params(fn_args)
        is_lambda = isinstance(fn_node, ast.Lambda)
        raw_body_counts = (
            {} if is_lambda else _collect_scope_locally_bound_names(list(fn_node.body))
        )
        body_counts = dict(raw_body_counts)
        for p in params:
            body_counts[p] = body_counts.get(p, 0) + 1

        spec_scope = _DynScope(parent=def_scope, local_bind_counts=body_counts)
        for p in params:
            spec_scope.str_consts[p] = None

        dyn_param_names: set[str] = set()
        str_param_items: list[tuple[str, str | None]] = []
        for pname, (val_expr, val_scope) in sorted(bound_vals.items()):
            if _is_dyn_import_callable(val_expr, val_scope):
                spec_scope.func_aliases.add(pname)
                dyn_param_names.add(pname)
            else:
                prov = _resolve_provider_module(val_expr, val_scope)
                if prov is not None:
                    spec_scope.module_aliases[pname] = prov
                    dyn_param_names.add(pname)
            if raw_body_counts.get(pname, 0) == 0:
                sval = _eval_static_str(val_expr, val_scope)
                spec_scope.str_consts[pname] = sval
                str_param_items.append((pname, sval))

        if not dyn_param_names:
            return

        spec_key = (id(fn_node), frozenset(dyn_param_names), tuple(str_param_items))
        if spec_key in active_call_specs:
            return
        active_call_specs.add(spec_key)
        existing_set = set(violations)
        before_cnt = len(violations)
        try:
            if is_lambda:
                _scan_expr(fn_node.body, spec_scope, False)
            else:
                _collect_scope_callable_aliases(list(fn_node.body), spec_scope)
                for s in fn_node.body:
                    _scan_stmt(s, spec_scope, False)
        finally:
            active_call_specs.discard(spec_key)

        new_spec_violations = [v for v in violations[before_cnt:] if v not in existing_set]
        del violations[before_cnt:]
        if new_spec_violations:
            violations.append((rel_name, call_node.lineno, ast.unparse(call_node)))

    def _scan_pattern(pat: ast.AST, scope: _DynScope, in_type_checking: bool) -> None:
        MatchValue = getattr(ast, "MatchValue", ())
        MatchMapping = getattr(ast, "MatchMapping", ())
        MatchClass = getattr(ast, "MatchClass", ())
        for sub in ast.walk(pat):
            if isinstance(sub, MatchValue):
                _scan_expr(sub.value, scope, in_type_checking)
            elif isinstance(sub, MatchMapping):
                for k in sub.keys:
                    _scan_expr(k, scope, in_type_checking)
            elif isinstance(sub, MatchClass):
                _scan_expr(sub.cls, scope, in_type_checking)

    def _scan_expr(expr: ast.AST, scope: _DynScope, in_type_checking: bool) -> None:
        if isinstance(expr, ast.Lambda):
            for d in expr.args.defaults:
                _scan_expr(d, scope, in_type_checking)
            for kw_d in expr.args.kw_defaults:
                if kw_d is not None:
                    _scan_expr(kw_d, scope, in_type_checking)
            params = _extract_fn_params(expr.args)
            lam_scope = _DynScope(parent=scope, local_bind_counts={p: 1 for p in params})
            for p in params:
                lam_scope.str_consts[p] = None
            if not in_type_checking:
                _bind_default_param_aliases(expr.args, scope, lam_scope)
            _scan_expr(expr.body, lam_scope, in_type_checking)
            return

        if isinstance(expr, ast.NamedExpr):
            _scan_expr(expr.value, scope, in_type_checking)
            if not in_type_checking:
                _bind_assignment_runtime(expr.target, expr.value, scope)
            return

        if isinstance(expr, ast.Call):
            if (
                not in_type_checking
                and _is_dyn_import_callable(expr.func, scope)
                and _is_forbidden_dyn_import_call(expr, scope)
            ):
                violations.append((rel_name, expr.lineno, ast.unparse(expr)))
            _scan_expr(expr.func, scope, in_type_checking)
            for a in expr.args:
                _scan_expr(a, scope, in_type_checking)
            for kw in expr.keywords:
                _scan_expr(kw.value, scope, in_type_checking)
            if not in_type_checking:
                _scan_call_with_dyn_import_args(expr, scope)
            return

        for ch in ast.iter_child_nodes(expr):
            _scan_expr(ch, scope, in_type_checking)

    def _scan_stmt(stmt: ast.stmt, scope: _DynScope, in_type_checking: bool) -> None:
        if isinstance(stmt, ast.If):
            _scan_expr(stmt.test, scope, in_type_checking)
            if id(stmt) in valid_tc_if_ids:
                for s in stmt.body:
                    _scan_stmt(s, scope, True)
                for s in stmt.orelse:
                    _scan_stmt(s, scope, in_type_checking)
                return

            orig_strs = dict(scope.str_consts)
            scope.str_consts = dict(orig_strs)
            for s in stmt.body:
                _scan_stmt(s, scope, in_type_checking)
            after_body = dict(scope.str_consts)

            scope.str_consts = dict(orig_strs)
            for s in stmt.orelse:
                _scan_stmt(s, scope, in_type_checking)
            after_else = dict(scope.str_consts)

            merged: dict[str, str | None] = {}
            for k in set(after_body) | set(after_else):
                vb = after_body.get(k)
                ve = after_else.get(k)
                merged[k] = (
                    vb
                    if (k in after_body and k in after_else and vb is not None and vb == ve)
                    else None
                )
            scope.str_consts = merged
            return

        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in stmt.decorator_list:
                _scan_expr(dec, scope, in_type_checking)
            for d in stmt.args.defaults:
                _scan_expr(d, scope, in_type_checking)
            for kw_d in stmt.args.kw_defaults:
                if kw_d is not None:
                    _scan_expr(kw_d, scope, in_type_checking)
            if not in_type_checking:
                scope.str_consts[stmt.name] = None
                scope.local_funcs[stmt.name] = (stmt, scope)
            params = _extract_fn_params(stmt.args)
            body_counts = _collect_scope_locally_bound_names(list(stmt.body))
            for p in params:
                body_counts[p] = body_counts.get(p, 0) + 1
            child_scope = _DynScope(parent=scope, local_bind_counts=body_counts)
            for p in params:
                child_scope.str_consts[p] = None
            if not in_type_checking:
                _bind_default_param_aliases(stmt.args, scope, child_scope)
                _collect_scope_callable_aliases(list(stmt.body), child_scope)
            for s in stmt.body:
                _scan_stmt(s, child_scope, in_type_checking)
            return

        if isinstance(stmt, ast.ClassDef):
            for dec in stmt.decorator_list:
                _scan_expr(dec, scope, in_type_checking)
            for b in stmt.bases:
                _scan_expr(b, scope, in_type_checking)
            for kw in stmt.keywords:
                _scan_expr(kw.value, scope, in_type_checking)
            if not in_type_checking:
                scope.str_consts[stmt.name] = None
            body_counts = _collect_scope_locally_bound_names(list(stmt.body))
            child_scope = _DynScope(parent=scope, local_bind_counts=body_counts)
            if not in_type_checking:
                _collect_scope_callable_aliases(list(stmt.body), child_scope)
            for s in stmt.body:
                _scan_stmt(s, child_scope, in_type_checking)
            return

        if isinstance(stmt, ast.Import):
            if not in_type_checking:
                for alias in stmt.names:
                    if alias.name == "bot" or alias.name.startswith("bot."):
                        violations.append((rel_name, stmt.lineno, ast.unparse(stmt)))
                        break
                for alias in stmt.names:
                    bound = alias.asname or alias.name.split(".")[0]
                    scope.str_consts[bound] = None
                    if alias.name == "importlib":
                        scope.module_aliases[alias.asname or "importlib"] = "importlib"
                    elif alias.name.startswith("importlib.") and alias.asname is None:
                        scope.module_aliases["importlib"] = "importlib"
                    elif alias.name == "builtins":
                        scope.module_aliases[alias.asname or "builtins"] = "builtins"
            return

        if isinstance(stmt, ast.ImportFrom):
            if not in_type_checking:
                mod = stmt.module or ""
                if (
                    mod == "bot"
                    or mod.startswith("bot.")
                    or (stmt.module is None and any(a.name == "bot" for a in stmt.names))
                ):
                    violations.append((rel_name, stmt.lineno, ast.unparse(stmt)))
                for alias in stmt.names:
                    if alias.name == "*":
                        scope.str_consts = {k: None for k in scope.str_consts}
                        continue
                    bound = alias.asname or alias.name
                    scope.str_consts[bound] = None
                    if (
                        stmt.level == 0
                        and stmt.module == "importlib"
                        and alias.name in ("import_module", "__import__")
                    ):
                        scope.func_aliases.add(bound)
                    elif (
                        stmt.level == 0
                        and stmt.module == "builtins"
                        and alias.name == "__import__"
                    ):
                        scope.func_aliases.add(bound)
            return

        if isinstance(stmt, ast.Assign):
            _scan_expr(stmt.value, scope, in_type_checking)
            if not in_type_checking:
                for tgt in stmt.targets:
                    _bind_assignment_runtime(tgt, stmt.value, scope)
            return

        if isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                _scan_expr(stmt.value, scope, in_type_checking)
                if not in_type_checking:
                    _bind_assignment_runtime(stmt.target, stmt.value, scope)
            return

        if isinstance(stmt, ast.AugAssign):
            _scan_expr(stmt.value, scope, in_type_checking)
            if not in_type_checking:
                if isinstance(stmt.target, ast.Name) and isinstance(stmt.op, ast.Add):
                    cur_val = scope.lookup_static_str(stmt.target.id)
                    rhs_val = _eval_static_str(stmt.value, scope)
                    scope.str_consts[stmt.target.id] = (
                        (cur_val + rhs_val)
                        if (cur_val is not None and rhs_val is not None)
                        else None
                    )
                else:
                    for nm in _extract_target_bound_names(stmt.target):
                        scope.str_consts[nm] = None
            return

        if isinstance(stmt, (ast.For, ast.AsyncFor)):
            _scan_expr(stmt.iter, scope, in_type_checking)
            rebound = _extract_target_bound_names(stmt.target) | set(
                _collect_scope_locally_bound_names(list(stmt.body) + list(stmt.orelse))
            )
            for nm in rebound:
                scope.str_consts[nm] = None
            for s in stmt.body:
                _scan_stmt(s, scope, in_type_checking)
            for s in stmt.orelse:
                _scan_stmt(s, scope, in_type_checking)
            for nm in rebound:
                scope.str_consts[nm] = None
            return

        if isinstance(stmt, ast.While):
            rebound = set(
                _collect_scope_locally_bound_names(list(stmt.body) + list(stmt.orelse))
            )
            for nm in rebound:
                scope.str_consts[nm] = None
            _scan_expr(stmt.test, scope, in_type_checking)
            for s in stmt.body:
                _scan_stmt(s, scope, in_type_checking)
            for s in stmt.orelse:
                _scan_stmt(s, scope, in_type_checking)
            for nm in rebound:
                scope.str_consts[nm] = None
            return

        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                _scan_expr(item.context_expr, scope, in_type_checking)
                if not in_type_checking and item.optional_vars is not None:
                    for nm in _extract_target_bound_names(item.optional_vars):
                        scope.str_consts[nm] = None
            for s in stmt.body:
                _scan_stmt(s, scope, in_type_checking)
            return

        if isinstance(stmt, TryNodes):
            all_try_stmts: list[object] = (
                list(stmt.body)
                + list(stmt.orelse)
                + list(stmt.finalbody)
                + [s for h in stmt.handlers for s in h.body]
            )
            rebound = set(_collect_scope_locally_bound_names(all_try_stmts)) | {
                h.name for h in stmt.handlers if h.name
            }
            for s in stmt.body:
                _scan_stmt(s, scope, in_type_checking)
            for h in stmt.handlers:
                if h.type is not None:
                    _scan_expr(h.type, scope, in_type_checking)
                if not in_type_checking and h.name:
                    scope.str_consts[h.name] = None
                for s in h.body:
                    _scan_stmt(s, scope, in_type_checking)
            for s in stmt.orelse:
                _scan_stmt(s, scope, in_type_checking)
            for s in stmt.finalbody:
                _scan_stmt(s, scope, in_type_checking)
            for nm in rebound:
                scope.str_consts[nm] = None
            return

        if isinstance(stmt, MatchNodes):
            _scan_expr(stmt.subject, scope, in_type_checking)
            running_strs = dict(scope.str_consts)
            case_outcomes: list[dict[str, str | None]] = []
            has_irrefutable = False
            MatchAs = getattr(ast, "MatchAs", ())
            for case in stmt.cases:
                scope.str_consts = dict(running_strs)
                _scan_pattern(case.pattern, scope, in_type_checking)
                if not in_type_checking:
                    for nm in _extract_pattern_bound_names(case.pattern):
                        scope.str_consts[nm] = None
                        running_strs[nm] = None
                if case.guard is not None:
                    _scan_expr(case.guard, scope, in_type_checking)
                    if not in_type_checking:
                        for nm in _collect_named_expr_targets(case.guard):
                            running_strs[nm] = None
                elif isinstance(case.pattern, MatchAs) and case.pattern.pattern is None:
                    has_irrefutable = True
                for s in case.body:
                    _scan_stmt(s, scope, in_type_checking)
                case_outcomes.append(dict(scope.str_consts))
            if not has_irrefutable:
                case_outcomes.append(running_strs)
            all_keys = set().union(*case_outcomes) if case_outcomes else set()
            merged_strs: dict[str, str | None] = {}
            for k in all_keys:
                first_v = case_outcomes[0].get(k) if case_outcomes else None
                merged_strs[k] = (
                    first_v
                    if (first_v is not None and all(o.get(k) == first_v for o in case_outcomes))
                    else None
                )
            scope.str_consts = merged_strs
            return

        for ch in ast.iter_child_nodes(stmt):
            if isinstance(ch, ast.stmt):
                _scan_stmt(ch, scope, in_type_checking)
            else:
                _scan_expr(ch, scope, in_type_checking)

    top_bind_counts = _collect_scope_locally_bound_names(list(tree.body))
    root_scope = _DynScope(parent=None, local_bind_counts=top_bind_counts)
    _collect_scope_callable_aliases(list(tree.body), root_scope)
    for top_stmt in tree.body:
        _scan_stmt(top_stmt, root_scope, False)
    return violations


FROZEN_BOT_PUBLIC_SYMBOLS: tuple[str, ...] = (
    # 測試直接透過 bot_mod.<符號> 存取的外部模組與類別
    "discord",
    "logging",
    "ACGNStockClient",
    # 日誌、組態常數與通用格式化工具
    "_LOG_TZ_UTC8",
    "_UTC8LogFormatter",
    "_MemoryLogHandler",
    "MEMORY_LOG_HANDLER",
    "log",
    "SCHEDULE_CHECK_SECONDS",
    "CATALOG_REFRESH_MINUTES",
    "RANK_SYNC_HOURS",
    "VIP_WATCH_MINUTES",
    "VIP_POLL_CONCURRENCY",
    "VIP_LV5_MAX_SLOTS",
    "VIP_PAGINATION_MAX_PAGES",
    "MUSEUM_PREFETCH_ENABLED",
    "MUSEUM_PREFETCH_DELAY_SEC",
    "FOUNDATION_EXPIRE_SECONDS",
    "PRICE_FIELD_LABEL",
    "MARKET_EVENT_META",
    "MARKET_EVENT_ORDER",
    "MARKET_BEGIN_KEY_TO_EVENT",
    "MARKET_NOTIFY_MODE_LABEL",
    "TZ_HKT",
    "_now_sec_str",
    "_format_utc8_ts",
    "_set_timed_footer",
    "_moegirl_search_link",
    "_format_discord_markdown",
    "_var_unix_sec",
    "DIRECTION_LABEL",
    "SPECIAL_ACCOUNT_LABELS",
    "USER_ROLE_BADGES",
    "is_special_account_id",
    "format_user_display",
    "ORDER_WATCH_LABEL",
    "VIP_ALERT_SCOPES",
    "VIP_ALERT_SCOPE_LABEL",
    "fmt_num",
    "truncate_label",
    "format_mentions",
    "_build_push_content",
    "_format_safe_error",
    # 公司儀表板與 Embed
    "resolve_company_officers",
    "build_company_profile_embed",
    "_resolve_company_thumbnail",
    "build_company_election_embed",
    "build_company_embed",
    "build_company_personal_holding_embed",
    "build_orders_embed",
    "build_directors_embed_and_options",
    "CompanyDashboardView",
    # VIP 試算與分紅
    "resolve_lv5_competition",
    "compute_vip_plan_rows",
    "_fmt_cost_range",
    "build_vip_purchases_embed",
    "compute_vip_ladder_rows",
    "build_vip_ladder_embed",
    "build_vip_plan_embed",
    "VipPlanView",
    "fetch_vip_plan_context",
    "build_single_company_vip_embed",
    "build_portfolio_dividends_embed",
    "compute_personal_vip_changes",
    "compute_lv5_roster_diff",
    "compute_rank7_lv4_threats",
    "build_personal_vip_change_embed",
    "build_lv5_roster_change_embed",
    "build_rank7_lv4_threat_embed",
    "run_vip_watch_cycle",
    # 訂閱清單、取消選單、持股面板、連結預覽與說明
    "_fmt_interval_label",
    "build_subscriptions_embed",
    "build_unsubscribe_options",
    "_is_discord_moderator",
    "_fetch_guild_member_checked",
    "_list_channel_subscriber_ids",
    "build_mod_non_admin_member_options",
    "UnsubscribeView",
    "HoldingsActionView",
    "_ejson_unix_sec",
    "_ejson_unix_ms",
    "CATCHUP_MAX_AGE_SEC",
    "CATCHUP_MAX_ITEMS_PER_COMPANY",
    "format_tax_summary",
    "build_holdings_embed",
    "_normalize_user_id_input",
    "_extract_links_from_message",
    "build_foundation_preview_embed",
    "build_acgn_link_previews",
    "build_bot_help_embed",
    # 核心 Bot、指令樹、全域 View 黑名單攔截與 Autocomplete
    "BLACKLIST_DENY_MESSAGE",
    "ACGNCommandTree",
    "ACGNStockBot",
    "bot",
    "_ORIG_VIEW_INTERACTION_CHECK",
    "_global_view_interaction_check",
    "_score_saved_user_match",
    "search_saved_users_fuzzy",
    "company_autocomplete",
    "user_autocomplete",
    "channel_schedule_autocomplete",
    "channel_price_alert_autocomplete",
    "channel_target_alert_autocomplete",
    "channel_order_alert_autocomplete",
    "_resolve_museum_round",
    "museum_round_autocomplete",
    "channel_trade_alert_autocomplete",
    "channel_vip_alert_autocomplete",
    # Slash 指令、綁定驗證、新創瀏覽、狀態監控與管理員功能
    "cmd_stock",
    "BIND_VERIFY_TTL_SEC",
    "BIND_VERIFY_COOLDOWN_SEC",
    "_BIND_CODE_ALPHABET",
    "_generate_bind_verify_code",
    "_resolve_acgn_account_name",
    "BindVerifyView",
    "cmd_bind",
    "cmd_unbind",
    "cmd_me",
    "cmd_dividends",
    "cmd_vip_plan",
    "cmd_player",
    "cmd_user_add",
    "cmd_user_remove",
    "SYNC_RANK_GLOBAL_COOLDOWN_SEC",
    "cmd_sync_rank_users",
    "cmd_sub_schedule",
    "cmd_unsub_schedule",
    "cmd_sub_price",
    "cmd_unsub_price",
    "cmd_sub_target",
    "cmd_unsub_target",
    "cmd_sub_orders",
    "cmd_unsub_orders",
    "_resolve_foundation_user_names",
    "_format_foundation_user_link",
    "build_foundation_detail_embed",
    "_build_foundations_list_embed",
    "FoundationBrowserView",
    "foundation_autocomplete",
    "cmd_foundations",
    "FOUNDATION_NEED_USERS",
    "FOUNDATION_AUTO_FOLLOW_ORDER",
    "FOUNDATION_AUTO_FOLLOW_LABEL",
    "FOUNDATION_AUTO_FOLLOW_SHORT",
    "summarize_foundation_investors",
    "diff_foundation_investments",
    "build_foundation_invest_alert_embed",
    "format_auto_follow_summary",
    "FoundationInvestSetupView",
    "FoundationPreviewActionView",
    "channel_foundation_invest_autocomplete",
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
    "cmd_subscriptions",
    "cmd_set_intervals",
    "_get_memory_mb",
    "_fmt_uptime",
    "_build_round_countdown_text",
    "build_status_embed",
    "StatusRefreshView",
    "build_status_log_embed",
    "StatusLogView",
    "cmd_status",
    "cmd_db_optimize",
    "_parse_discord_user_id",
    "blacklist_user_autocomplete",
    "cmd_blacklist",
    "bound_account_autocomplete",
    "cmd_force_bind",
    "cmd_force_unbind",
    # 商業季報、歷史博物館、右鍵選單與錯誤處理
    "SEASON_REPORT_TABS",
    "build_season_report_embed",
    "SeasonReportView",
    "cmd_season_report",
    "MUSEUM_TOP3_TABS",
    "_extract_museum_picture_url",
    "_format_museum_user",
    "build_museum_top3_embeds",
    "MuseumTop3View",
    "cmd_museum_top3",
    "build_museum_company_embed",
    "_is_subsequence",
    "_score_museum_company_match",
    "search_museum_companies_fuzzy",
    "build_museum_company_profile_embed",
    "search_museum_companies_across_rounds",
    "build_museum_company_directors_embed",
    "MuseumStockView",
    "museum_company_autocomplete",
    "cmd_museum_stock",
    "_score_museum_player_match",
    "search_museum_players_fuzzy",
    "build_museum_player_embed",
    "search_museum_players_across_rounds",
    "MuseumPlayerView",
    "museum_player_autocomplete",
    "cmd_museum_player",
    "ctx_parse_acgn_links",
    "_parse_yes_no_flag",
    "BlacklistReasonModal",
    "BlacklistManageView",
    "ctx_manage_blacklist",
    "ForceUnbindConfirmView",
    "ctx_force_unbind",
    "on_app_command_error",
)


class TestNotificationReliability(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, "reliability_test.db")
        self.store = SubscriptionStore(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    async def test_ddp_callback_queue_backpressure_no_drops(self) -> None:
        """DDP 回呼佇列滿載時必須等待空位而非丟棄，最終全部事件均應執行。"""
        watcher = DDPRealtimeWatcher()
        watcher._callback_queue = asyncio.Queue(maxsize=2)
        watcher._callback_worker_count = 2

        completed: list[int] = []

        async def _slow_job(idx: int) -> None:
            await asyncio.sleep(0.015)
            completed.append(idx)

        try:
            for i in range(10):
                await watcher._enqueue_callback(_slow_job(i))
            await asyncio.wait_for(watcher._callback_queue.join(), timeout=3.0)
        finally:
            for w in watcher._callback_workers:
                w.cancel()
            await asyncio.gather(*watcher._callback_workers, return_exceptions=True)

        self.assertEqual(sorted(completed), list(range(10)))

    async def test_company_price_lock_prevents_snapshot_regression(self) -> None:
        """同一公司並行觸發股價回呼時應依序串行執行，較舊回呼不得倒退覆寫新快照。"""
        self.store.upsert_price_alert(
            channel_id=1001,
            user_id=42,
            company_id="comp_1",
            company_name="測試公司",
            last_price=100,
            list_price=100,
        )

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.company_catalog = [{"_id": "comp_1", "lastPrice": 100, "listPrice": 100}]
        bot_inst._company_price_locks = defaultdict(asyncio.Lock)
        bot_inst.company_catalog = []
        bot_inst._in_flight_events = set()

        timeline: list[str] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            timeline.append(f"start:{event_key}")
            if "120" in event_key:
                # 刻意讓較舊事件耗時較久，驗證第二個事件必須等第一個完成才進入
                await asyncio.sleep(0.05)
            timeline.append(f"end:{event_key}")
            return (object(), "ok")

        bot_inst._deliver_to_channel = _fake_deliver

        c_old = {"_id": "comp_1", "companyName": "測試公司", "lastPrice": 120, "listPrice": 120}
        c_new = {"_id": "comp_1", "companyName": "測試公司", "lastPrice": 150, "listPrice": 150}

        t1 = asyncio.create_task(bot_inst._on_realtime_company_changed(c_old, 100, 100))
        await asyncio.sleep(0.005)
        t2 = asyncio.create_task(bot_inst._on_realtime_company_changed(c_new, 120, 120))
        await asyncio.gather(t1, t2)

        # 驗證嚴格串行：第一個事件完整結束後，第二個事件才開始
        self.assertEqual(len(timeline), 4)
        self.assertTrue(timeline[0].startswith("start:") and "120" in timeline[0])
        self.assertTrue(timeline[1].startswith("end:") and "120" in timeline[1])
        self.assertTrue(timeline[2].startswith("start:") and "150" in timeline[2])
        self.assertTrue(timeline[3].startswith("end:") and "150" in timeline[3])

        # 驗證 SQLite 最終快照為較新的 150，未被較舊回呼倒退成 120
        alerts = self.store.list_all_price_alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].last_price, 150)
        self.assertEqual(alerts[0].list_price, 150)

    async def test_cross_source_order_pairing_one_to_one_same_minute(self) -> None:
        """同用戶同分鐘同價兩筆掛單在重連補發時：第一筆應 1 對 1 去重，第二筆不得誤跳過。"""
        self.store.upsert_order_alert(
            channel_id=2001,
            user_id=10,
            company_id="comp_1",
            company_name="測試公司",
            watch_type="buy",
        )
        self.store.upsert_order_alert(
            channel_id=2002,
            user_id=11,
            company_id="comp_1",
            company_name="測試公司",
            watch_type="buy",
        )
        self.store.upsert_user(user_id="user_a", name="玩家A")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._recent_order_fingerprints = []
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.realtime = DDPRealtimeWatcher()

        sent_records: list[tuple[str, int]] = []
        fail_ch2002_once = {"remaining": 1}

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            if ch_id == 2002 and fail_ch2002_once["remaining"] > 0:
                fail_ch2002_once["remaining"] -= 1
                self.store.mark_notification_delivery(event_key, ch_id, "pending")
                return (None, "transient")
            sent_records.append((event_key, ch_id))
            self.store.mark_notification_delivery(event_key, ch_id, "delivered")
            return (object(), "ok")

        bot_inst._deliver_to_channel = _fake_deliver

        # 1) 斷線前：第一筆掛單（來自 companyOrders）在 ch 2001 送達成功、ch 2002 暫時失敗
        base_ms = 1_700_000_005_000  # 同一分鐘內的第 5 秒
        live_order_1 = {
            "_id": "ord_1",
            "_source": "orders",
            "companyId": "comp_1",
            "orderType": "購入",
            "userId": "user_a",
            "unitPrice": 50,
            "amount": 10,
            "done": 0,
            "createdAt": {"$date": base_ms},
        }
        ok1 = await bot_inst._on_realtime_order_added(live_order_1)
        self.assertFalse(ok1)  # ch 2002 暫時失敗
        self.assertEqual(sent_records, [("order:comp_1:ord_1", 2001)])

        # 2) 模擬重啟／重連：清空記憶體跨來源指紋
        bot_inst._recent_order_fingerprints.clear()

        # 3) 重連補發第一筆（來自 companyLog，新 ID log:doc_1）：
        #    應 1 對 1 認領 order:comp_1:ord_1，繼承 ch 2001 已送達狀態，只補送 ch 2002
        catchup_log_1 = {
            "_id": "log:doc_1",
            "_source": "log",
            "_catchup": True,
            "companyId": "comp_1",
            "orderType": "購入",
            "userId": "user_a",
            "unitPrice": 50,
            "amount": 10,
            "done": 0,
            "createdAt": {"$date": base_ms + 500},
        }
        ok_c1 = await bot_inst._on_realtime_order_added(catchup_log_1)
        self.assertTrue(ok_c1)
        self.assertEqual(
            sent_records,
            [
                ("order:comp_1:ord_1", 2001),
                ("order:comp_1:log:doc_1", 2002),
            ],
        )

        # 4) 同一分鐘內第二筆同用戶同價掛單（log:doc_2，第 18 秒）：
        #    因 ord_1 已被 log:doc_1 一次性消耗，第二筆補發必須正常送達 ch 2001 與 ch 2002
        catchup_log_2 = {
            "_id": "log:doc_2",
            "_source": "log",
            "_catchup": True,
            "companyId": "comp_1",
            "orderType": "購入",
            "userId": "user_a",
            "unitPrice": 50,
            "amount": 10,
            "done": 0,
            "createdAt": {"$date": base_ms + 13_000},
        }
        ok_c2 = await bot_inst._on_realtime_order_added(catchup_log_2)
        self.assertTrue(ok_c2)
        self.assertEqual(
            sent_records,
            [
                ("order:comp_1:ord_1", 2001),
                ("order:comp_1:log:doc_1", 2002),
                ("order:comp_1:log:doc_2", 2001),
                ("order:comp_1:log:doc_2", 2002),
            ],
        )


    async def test_live_order_pairing_consumes_fingerprint_once(self) -> None:
        """即時跨來源掛單配對成功後必須消耗指紋，60 秒內同條件的第二筆獨立 log 單仍須通知。"""
        self.store.upsert_order_alert(
            channel_id=3001,
            user_id=20,
            company_id="comp_2",
            company_name="即時測試公司",
            watch_type="buy",
        )
        self.store.upsert_user(user_id="user_b", name="玩家B")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._recent_order_fingerprints = []
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.realtime = DDPRealtimeWatcher()

        sent_records: list[tuple[str, int]] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            sent_records.append((event_key, ch_id))
            self.store.mark_notification_delivery(event_key, ch_id, "delivered")
            return (object(), "ok")

        bot_inst._deliver_to_channel = _fake_deliver

        now_ms = 1_700_000_100_000
        # 1) 第一筆來自 companyOrders 的即時掛單
        ord_1 = {
            "_id": "ord_live_1",
            "_source": "orders",
            "companyId": "comp_2",
            "orderType": "購入",
            "userId": "user_b",
            "unitPrice": 80,
            "amount": 5,
            "done": 0,
            "createdAt": {"$date": now_ms},
        }
        self.assertTrue(await bot_inst._on_realtime_order_added(ord_1))
        self.assertEqual(sent_records, [("order:comp_2:ord_live_1", 3001)])

        # 2) 第一筆對應的 companyLog 即時到達：應與 ord_live_1 配對去重並消耗該指紋
        log_1 = {
            "_id": "log:live_doc_1",
            "_source": "log",
            "companyId": "comp_2",
            "orderType": "購入",
            "userId": "user_b",
            "unitPrice": 80,
            "amount": 5,
            "done": 0,
            "createdAt": {"$date": now_ms + 200},
        }
        self.assertTrue(await bot_inst._on_realtime_order_added(log_1))
        self.assertEqual(sent_records, [("order:comp_2:ord_live_1", 3001)])

        # 3) 60 秒內第二筆獨立的同用戶、同價、同股數 log 訂單（例如瞬間成交未留在掛單簿）：
        #    因 ord_live_1 指紋已被一次性消耗，第二筆必須正常發出自己的通知
        log_2 = {
            "_id": "log:live_doc_2",
            "_source": "log",
            "companyId": "comp_2",
            "orderType": "購入",
            "userId": "user_b",
            "unitPrice": 80,
            "amount": 5,
            "done": 0,
            "createdAt": {"$date": now_ms + 5_000},
        }
        self.assertTrue(await bot_inst._on_realtime_order_added(log_2))
        self.assertEqual(
            sent_records,
            [
                ("order:comp_2:ord_live_1", 3001),
                ("order:comp_2:log:live_doc_2", 3001),
            ],
        )


    def test_validate_museum_url_blocks_ssrf(self) -> None:
        """博物館網址驗證器必須僅接受 https://museum.acgn-stock.com，阻擋內網與外部主機。"""
        self.assertEqual(
            validate_museum_url("/round1/seasonalReport/s1/", base_url="https://museum.acgn-stock.com/round1/seasonalReport/"),
            "https://museum.acgn-stock.com/round1/seasonalReport/s1/",
        )
        self.assertEqual(
            validate_museum_url("https://museum.acgn-stock.com/round1/seasonalReport/s1/"),
            "https://museum.acgn-stock.com/round1/seasonalReport/s1/",
        )
        for bad_url in [
            "",
            "http://museum.acgn-stock.com/round1/",
            "http://127.0.0.1:8080/admin",
            "http://169.254.169.254/latest/meta-data/",
            "https://evil.example/steal",
            "//evil.example/protocol-relative",
            "https://museum.acgn-stock.com@evil.example/path",
            "https://museum.acgn-stock.com:8443/custom-port",
            "https://museum.acgn-stock.com:abc/invalid-port",
            "https://museum.acgn-stock.com:99999/port-out-of-range",
            "https://[bad-ipv6/path",
            "file:///etc/passwd",
        ]:
            self.assertIsNone(validate_museum_url(bad_url), f"Expected blocked URL: {bad_url}")

    async def test_is_bot_owner_retries_after_transient_error(self) -> None:
        """application_info() 首次暫時失敗時不得快取空集合，下次呼叫應自動重試並成功授權。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._owner_ids = None

        calls = {"n": 0}

        async def _flaky_app_info():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("temporary discord outage")
            return types.SimpleNamespace(team=None, owner=types.SimpleNamespace(id=999001))

        bot_inst.application_info = _flaky_app_info

        prev_id = os.environ.pop("BOT_OWNER_ID", None)
        prev_ids = os.environ.pop("BOT_OWNER_IDS", None)
        try:
            # 第一次呼叫失敗：應回傳 False，_owner_ids 維持 None 並進入重試退避
            self.assertFalse(await bot_inst.is_bot_owner(999001))
            self.assertIsNone(bot_inst._owner_ids)
            self.assertGreater(bot_inst._owner_ids_next_retry_at, 0.0)

            # 退避到期後第二次呼叫成功：應正確識別擁有者並快取結果
            bot_inst._owner_ids_next_retry_at = 0.0
            self.assertTrue(await bot_inst.is_bot_owner(999001))
            self.assertEqual(bot_inst._owner_ids, {999001})
            self.assertEqual(calls["n"], 2)

            # 第三次呼叫應命中快取，不再重複呼叫 application_info()
            self.assertTrue(await bot_inst.is_bot_owner(999001))
            self.assertEqual(calls["n"], 2)
        finally:
            if prev_id is not None:
                os.environ["BOT_OWNER_ID"] = prev_id
            if prev_ids is not None:
                os.environ["BOT_OWNER_IDS"] = prev_ids


    async def test_fetch_museum_text_safe_redirect_guards(self) -> None:
        """_fetch_museum_text_safe 必須允許同網域重導向、阻擋外部重導向並在超限時中止。"""
        import logging
        client = ACGNStockClient.__new__(ACGNStockClient)
        client._log = logging.getLogger('test-ddp-client')

        class _FakeResp:
            def __init__(self, status: int, text_val: str = "", headers: dict | None = None):
                self.status = status
                self._text = text_val
                self.headers = headers or {}

            async def text(self) -> str:
                return self._text

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        class _FakeSession:
            def __init__(self, responses: list[_FakeResp]):
                self._responses = list(responses)
                self.calls: list[tuple[str, bool]] = []

            def get(self, url: str, *, allow_redirects: bool = True):
                self.calls.append((url, allow_redirects))
                return self._responses.pop(0)

        # 1) 同網域合法重導向 -> 200 成功
        s_ok = _FakeSession([
            _FakeResp(302, headers={"Location": "/round1/seasonalReport/final/"}),
            _FakeResp(200, text_val="<html>ok</html>"),
        ])
        body, final_url = await client._fetch_museum_text_safe(
            s_ok, "https://museum.acgn-stock.com/round1/seasonalReport/"
        )
        self.assertEqual(body, "<html>ok</html>")
        self.assertEqual(final_url, "https://museum.acgn-stock.com/round1/seasonalReport/final/")
        self.assertEqual(len(s_ok.calls), 2)
        self.assertTrue(all(allow_redir is False for _, allow_redir in s_ok.calls))

        # 2) 重導向至外部主機 -> 立即拒絕，不發送第二跳請求
        s_evil = _FakeSession([
            _FakeResp(302, headers={"Location": "https://evil.example/steal"}),
            _FakeResp(200, text_val="should never be fetched"),
        ])
        body_evil, url_evil = await client._fetch_museum_text_safe(
            s_evil, "https://museum.acgn-stock.com/round1/seasonalReport/"
        )
        self.assertIsNone(body_evil)
        self.assertIsNone(url_evil)
        self.assertEqual(len(s_evil.calls), 1)

        # 3) 超過 max_redirects 上限 -> 安全中止
        s_loop = _FakeSession([
            _FakeResp(302, headers={"Location": f"/round1/hop/{i}"}) for i in range(5)
        ])
        body_loop, url_loop = await client._fetch_museum_text_safe(
            s_loop, "https://museum.acgn-stock.com/round1/start", max_redirects=2
        )
        self.assertIsNone(body_loop)
        self.assertIsNone(url_loop)
        self.assertEqual(len(s_loop.calls), 3)


    async def test_live_order_pairing_matches_closest_created_at(self) -> None:
        """兩筆同條件訂單交錯到達時，即時配對必須依 createdAt 挑選最接近的一筆，不得錯配。"""
        self.store.upsert_order_alert(
            channel_id=4001,
            user_id=30,
            company_id="comp_3",
            company_name="時差測試公司",
            watch_type="buy",
        )
        self.store.upsert_user(user_id="user_c", name="玩家C")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._recent_order_fingerprints = []
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.realtime = DDPRealtimeWatcher()

        sent_records: list[tuple[str, int]] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            sent_records.append((event_key, ch_id))
            self.store.mark_notification_delivery(event_key, ch_id, "delivered")
            return (object(), "ok")

        bot_inst._deliver_to_channel = _fake_deliver

        t0 = 1_700_000_200_000
        # 1) 兩筆條件完全相同的 orders 先後到達（相差 10 秒）
        ord_1 = {
            "_id": "ord_t1",
            "_source": "orders",
            "companyId": "comp_3",
            "orderType": "購入",
            "userId": "user_c",
            "unitPrice": 100,
            "amount": 5,
            "done": 0,
            "createdAt": {"$date": t0},
        }
        ord_2 = {
            "_id": "ord_t2",
            "_source": "orders",
            "companyId": "comp_3",
            "orderType": "購入",
            "userId": "user_c",
            "unitPrice": 100,
            "amount": 5,
            "done": 0,
            "createdAt": {"$date": t0 + 10_000},
        }
        self.assertTrue(await bot_inst._on_realtime_order_added(ord_1))
        self.assertTrue(await bot_inst._on_realtime_order_added(ord_2))
        self.assertEqual(
            sent_records,
            [("order:comp_3:ord_t1", 4001), ("order:comp_3:ord_t2", 4001)],
        )

        # 2) 刻意讓對應 ord_2 的 log_2 先於 log_1 到達
        log_2 = {
            "_id": "log:t2",
            "_source": "log",
            "companyId": "comp_3",
            "orderType": "購入",
            "userId": "user_c",
            "unitPrice": 100,
            "amount": 5,
            "done": 0,
            "createdAt": {"$date": t0 + 10_200},
        }
        log_1 = {
            "_id": "log:t1",
            "_source": "log",
            "companyId": "comp_3",
            "orderType": "購入",
            "userId": "user_c",
            "unitPrice": 100,
            "amount": 5,
            "done": 0,
            "createdAt": {"$date": t0 + 200},
        }
        self.assertTrue(await bot_inst._on_realtime_order_added(log_2))
        self.assertTrue(await bot_inst._on_realtime_order_added(log_1))

        # 兩筆 log 都不應重發通知，且在 SQLite order_source_links 中必須精準配對（t2<->t2, t1<->t1）
        self.assertEqual(len(sent_records), 2)
        with self.store._connect() as conn:
            rows = {
                r["event_key"]: r["matched_event_key"]
                for r in conn.execute("SELECT event_key, matched_event_key FROM order_source_links").fetchall()
            }
        self.assertEqual(rows["order:comp_3:ord_t2"], "order:comp_3:log:t2")
        self.assertEqual(rows["order:comp_3:ord_t1"], "order:comp_3:log:t1")


    def test_unsubscribe_prunes_pending_mentions(self) -> None:
        """退訂或黑名單清除時，必須從 pending 通知移除該使用者的 @mention；若無剩餘收件人則取消 pending。"""
        import json

        ev_key = "order:comp_x:ord_99"
        ch_id = 5001
        payload = json.dumps(
            {
                "content": "新單通知 <@101> <@202>",
                "content_without_mentions": "新單通知",
                "recipient_user_ids": [101, 202],
                "embed": {"title": "新單"},
            },
            ensure_ascii=False,
        )
        self.store.mark_notification_delivery(ev_key, ch_id, "pending", payload_json=payload)

        # 1) 101 退訂：應保留 202 並移除 <@101>
        changed1 = self.store.prune_user_from_pending_deliveries(101, channel_id=ch_id, event_prefixes=("order:comp_x:",))
        self.assertEqual(changed1, 1)
        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT status, payload_json FROM notification_deliveries WHERE event_key = ? AND channel_id = ?",
                (ev_key, ch_id),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "pending")
        parsed = json.loads(row["payload_json"])
        self.assertEqual(parsed["recipient_user_ids"], [202])
        self.assertNotIn("<@101>", parsed["content"])
        self.assertIn("<@202>", parsed["content"])

        # 2) 202 也退訂（或被加入黑名單）：已無有效收件人，應直接刪除該筆 pending
        changed2 = self.store.prune_user_from_pending_deliveries(202)
        self.assertEqual(changed2, 1)
        with self.store._connect() as conn:
            row2 = conn.execute(
                "SELECT status FROM notification_deliveries WHERE event_key = ? AND channel_id = ?",
                (ev_key, ch_id),
            ).fetchone()
        self.assertIsNone(row2)

    async def test_realtime_and_background_retry_share_delivery_lock(self) -> None:
        """即時推播與背景補發對同一 (event_key, channel_id) 同時觸發時，共用鎖必須確保只實際發送一次。"""
        import json

        ev_key = "trade:comp_z:tr_1"
        ch_id = 6001
        self.store.upsert_trade_alert(channel_id=ch_id, user_id=303, company_id="comp_z", company_name="鎖測試公司")
        payload = json.dumps(
            {
                "content": "成交 <@303>",
                "content_without_mentions": "成交",
                "recipient_user_ids": [303],
                "embed": {"title": "成交通知"},
            },
            ensure_ascii=False,
        )
        self.store.mark_notification_delivery(ev_key, ch_id, "pending", payload_json=payload)
        # 讓 next_retry_at 立即到期
        with self.store._connect() as conn:
            conn.execute(
                "UPDATE notification_deliveries SET next_retry_at = 0 WHERE event_key = ? AND channel_id = ?",
                (ev_key, ch_id),
            )

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._last_delivery_prune_ts = 10**12  # 避免測試中額外跑定期清理

        send_count = {"n": 0}

        async def _slow_send(target_ch: int, **kwargs):
            send_count["n"] += 1
            await asyncio.sleep(0.04)
            return (object(), "ok")

        bot_inst._send_channel_notification = _slow_send

        embed = bot_mod.discord.Embed(title="成交通知")
        t_bg = asyncio.create_task(bot_inst._retry_pending_deliveries())
        t_rt = asyncio.create_task(
            bot_inst._deliver_to_channel(
                ev_key,
                ch_id,
                content="成交 <@303>",
                embed=embed,
                recipient_user_ids=[303],
            )
        )
        await asyncio.gather(t_bg, t_rt)

        # 無論哪一邊先搶到鎖，另一邊進鎖後看到已 delivered 都必須跳過，實際發送次數必為 1
        self.assertEqual(send_count["n"], 1)
        self.assertIn(ch_id, self.store.get_delivered_channel_ids(ev_key))


    async def test_catchup_overflow_sends_summary_card(self) -> None:
        """斷線期間遺漏事件超過每公司 8 筆上限時，應逐筆補發最新 8 筆並額外送出 1 張超額摘要卡。"""
        import time as _time

        self.store.upsert_trade_alert(
            channel_id=7001,
            user_id=70,
            company_id="comp_ov",
            company_name="超額測試公司",
        )
        self.store.upsert_user(user_id="buyer_1", name="買方1")
        self.store.upsert_user(user_id="seller_1", name="賣方1")
        now_ms = int(_time.time() * 1000)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.realtime = DDPRealtimeWatcher()
        async def _fake_user_info(uid):
            return {"name": uid}
        bot_inst.api = types.SimpleNamespace(get_user_info_http=_fake_user_info)
        # 設定水位為 10 分鐘前，讓 11 筆近期成交都落入補發範圍
        bot_inst._record_log_watermark("comp_ov", "trade", created_ms=now_ms - 600_000)

        sent_titles: list[tuple[str, str]] = []

        async def _fake_deliver(event_key: str, ch_id: int, *, embed, **kwargs):
            sent_titles.append((event_key, str(getattr(embed, "title", ""))))
            self.store.mark_notification_delivery(event_key, ch_id, "delivered")
            return (object(), "ok")

        bot_inst._deliver_to_channel = _fake_deliver

        # 模擬 11 筆遺漏的成交紀錄（超過 CATCHUP_MAX_ITEMS_PER_COMPANY = 8，溢出 3 筆）
        logs = [
            {
                "_id": f"tr_{i}",
                "logType": "交易紀錄",
                "companyId": "comp_ov",
                "userId": ["buyer_1", "seller_1"],
                "data": {"price": 100 + i, "amount": 2},
                "createdAt": {"$date": now_ms - (11 - i) * 10_000},
            }
            for i in range(11)
        ]
        await bot_inst._on_realtime_log_ready("comp_ov", logs)

        trade_events = [ek for ek, _ in sent_titles if ek.startswith("trade:comp_ov:")]
        overflow_events = [(ek, title) for ek, title in sent_titles if ek.startswith("catchup_overflow:trade:comp_ov:")]
        self.assertEqual(len(trade_events), bot_mod.CATCHUP_MAX_ITEMS_PER_COMPANY)
        # 確認逐筆補發的是最新 8 筆（tr_3 ~ tr_10）
        self.assertEqual(trade_events[0], "trade:comp_ov:tr_3")
        self.assertEqual(trade_events[-1], "trade:comp_ov:tr_10")
        # 確認額外送出 1 張超額摘要卡
        self.assertEqual(len(overflow_events), 1)
        self.assertIn("補發超額摘要", overflow_events[0][1])


    async def test_price_event_key_does_not_collide_on_repeated_price_state(self) -> None:
        """股價來回波動（100 -> 110 -> 100 -> 110）時，第二次回到 110 不得與先前事件 ID 碰撞而被抑制。"""
        self.store.upsert_price_alert(
            channel_id=8001,
            user_id=81,
            company_id="comp_price",
            company_name="波動公司",
            last_price=100,
            list_price=100,
        )

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._company_price_locks = defaultdict(asyncio.Lock)
        bot_inst.company_catalog = []

        delivered_keys: list[str] = []

        async def _fake_send(ch_id: int, **kwargs):
            return (object(), "ok")

        bot_inst._send_channel_notification = _fake_send

        orig_deliver = bot_inst._deliver_to_channel

        async def _spy_deliver(event_key: str, ch_id: int, **kwargs):
            res = await orig_deliver(event_key, ch_id, **kwargs)
            delivered_keys.append(event_key)
            return res

        bot_inst._deliver_to_channel = _spy_deliver

        prev = 100
        for price in (110, 100, 110):
            await asyncio.sleep(0.005)
            await bot_inst._on_realtime_company_changed(
                {"_id": "comp_price", "companyName": "波動公司", "lastPrice": price, "listPrice": price},
                prev,
                prev,
            )
            prev = price

        self.assertEqual(len(delivered_keys), 3)
        self.assertEqual(len(set(delivered_keys)), 3)

    def test_direct_unsubscribe_prunes_pending_and_catchup_overflow(self) -> None:
        """直接退訂 remove_order_alert / remove_trade_alert 必須同步清理一般與超額摘要 pending 通知。"""
        self.store.upsert_order_alert(channel_id=8101, user_id=91, company_id="comp_u", company_name="測試公司", watch_type="all")
        self.store.upsert_trade_alert(channel_id=8101, user_id=91, company_id="comp_u", company_name="測試公司")

        for ev_key in (
            "order:comp_u:ord_1",
            "catchup_overflow:order:comp_u:1000:ord_0",
            "trade:comp_u:tr_1",
            "catchup_overflow:trade:comp_u:1000:tr_0",
        ):
            payload = json.dumps(
                {
                    "content": "通知 <@91> <@92>",
                    "content_without_mentions": "通知",
                    "recipient_user_ids": [91, 92],
                    "embed": {"title": ev_key},
                },
                ensure_ascii=False,
            )
            self.store.mark_notification_delivery(ev_key, 8101, "pending", payload_json=payload)

        self.assertTrue(self.store.remove_order_alert(8101, 91, "comp_u"))
        self.assertTrue(self.store.remove_trade_alert(8101, 91, "comp_u"))

        with self.store._connect() as conn:
            rows = conn.execute(
                "SELECT event_key, payload_json FROM notification_deliveries WHERE channel_id = 8101 AND status = 'pending'"
            ).fetchall()
        self.assertEqual(len(rows), 4)
        for row in rows:
            data = json.loads(row["payload_json"])
            self.assertEqual(data["recipient_user_ids"], [92])
            self.assertNotIn("<@91>", data["content"])
            self.assertIn("<@92>", data["content"])

    async def test_log_ready_extra_page_failure_preserves_watermark_and_marks_may_have_more(self) -> None:
        """補查第二頁 companyLog 失敗時，不得將水位推進到 now_ms，且超額摘要應標記 may_have_more=True。"""
        import time as _time

        self.store.upsert_trade_alert(channel_id=8201, user_id=82, company_id="comp_p2", company_name="分頁失敗公司")
        now_ms = int(_time.time() * 1000)
        init_wm = now_ms - 600_000

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.realtime = DDPRealtimeWatcher()

        async def _fail_extra_page(cid: str, offset: int = 30):
            raise RuntimeError("DDP timeout")

        async def _fake_user_info(uid):
            return {"name": uid}

        bot_inst.api = types.SimpleNamespace(
            get_company_logs_page=_fail_extra_page,
            get_user_info_http=_fake_user_info,
        )
        bot_inst._record_log_watermark("comp_p2", "trade", created_ms=init_wm)

        overflow_flags: list[bool] = []

        async def _fake_deliver(event_key: str, ch_id: int, *, embed, **kwargs):
            self.store.mark_notification_delivery(event_key, ch_id, "delivered")
            return (object(), "ok")

        async def _spy_overflow(**kwargs):
            overflow_flags.append(bool(kwargs.get("may_have_more")))

        bot_inst._deliver_to_channel = _fake_deliver
        bot_inst._send_catchup_overflow_summary = _spy_overflow

        # 30 筆都在水位之後（觸發補查 offset=30，且超過 8 筆上限）
        logs = [
            {
                "_id": f"p2_tr_{i}",
                "logType": "交易紀錄",
                "companyId": "comp_p2",
                "userId": ["b1", "s1"],
                "data": {"price": 50, "amount": 1},
                "createdAt": {"$date": now_ms - (30 - i) * 5_000},
            }
            for i in range(30)
        ]
        await bot_inst._on_realtime_log_ready("comp_p2", logs)

        wm_after = bot_inst._load_log_watermarks().get("comp_p2", {})
        self.assertEqual(int(wm_after.get("last_trade_ms") or 0), init_wm)
        self.assertEqual(overflow_flags, [True])

    async def test_ddp_sync_skips_stale_sub_after_rate_limit_wait(self) -> None:
        """等待限流額度期間若訂閱已被移除，取得額度後不得再送出已失效的 sub 請求。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()

        sent_msgs: list[dict] = []

        async def _fake_send(payload: dict) -> None:
            sent_msgs.append(payload)

        wait_gate = asyncio.Event()
        entered_wait = asyncio.Event()

        async def _slow_acquire() -> None:
            entered_wait.set()
            await wait_gate.wait()

        watcher._send_json = _fake_send
        watcher._acquire_sub_slot = _slow_acquire

        # 啟動 sync，將會在等待限流時暫停
        sync_task = asyncio.create_task(
            watcher.sync_subscriptions(
                company_ids={"comp_stale"},
                order_watches={},
                watch_foundations=False,
            )
        )
        await entered_wait.wait()

        # 等待期間退訂 comp_stale
        watcher._desired_subs.pop("company:comp_stale", None)
        wait_gate.set()
        await sync_task

        sub_names = [(m.get("name"), m.get("params")) for m in sent_msgs if m.get("msg") == "sub"]
        self.assertNotIn(("companyDetail", ["comp_stale"]), sub_names)
        self.assertNotIn("company:comp_stale", watcher._active_subs)

    async def test_ddp_nosub_non_rate_limit_does_not_trigger_backoff(self) -> None:
        """非限流性質的 nosub 錯誤不應觸發 on_rate_limited 回呼或退避計數。"""
        rl_calls: list[tuple] = []

        async def _on_rl(source: str, key: str, reason: str, delay: float) -> None:
            rl_calls.append((source, key, reason, delay))

        watcher = DDPRealtimeWatcher(on_rate_limited=_on_rl)
        watcher._running = True
        watcher._desired_subs["company:c_bad"] = ("companyDetail", ["c_bad"])
        watcher._active_subs["company:c_bad"] = "sid_bad"
        watcher._id_to_key["sid_bad"] = "company:c_bad"

        await watcher._handle_message(
            {
                "msg": "nosub",
                "id": "sid_bad",
                "error": {"error": 403, "reason": "Access denied"},
            }
        )
        self.assertEqual(rl_calls, [])
        self.assertNotIn("company:c_bad", watcher._sub_retry_attempts)
        self.assertNotIn("company:c_bad", watcher._active_subs)


    def test_sending_lease_claim_and_expired_recovery(self) -> None:
        """claim_pending_delivery 必須原子認領 pending -> sending，且租約過期時可由 recover 恢復重試。"""
        import time as _time

        ev_key = "trade:comp_lease:tr_lease_1"
        ch_id = 9001
        payload = json.dumps({"content": "hi", "embed": {"title": "t"}}, ensure_ascii=False)
        self.store.mark_notification_delivery(ev_key, ch_id, "pending", payload_json=payload, retry_delay_sec=0)

        claimed = self.store.claim_pending_delivery(ev_key, ch_id, lease_sec=30.0)
        self.assertIsNotNone(claimed)
        # 第二次同時認領應回傳 None
        self.assertIsNone(self.store.claim_pending_delivery(ev_key, ch_id, lease_sec=30.0))

        # 模擬程序崩潰導致租約過期
        with self.store._connect() as conn:
            conn.execute(
                "UPDATE notification_deliveries SET next_retry_at = ? WHERE event_key = ? AND channel_id = ?",
                (_time.time() - 5.0, ev_key, ch_id),
            )
        recovered = self.store.recover_expired_sending_deliveries()
        self.assertEqual(recovered, 1)
        reclaimed = self.store.claim_pending_delivery(ev_key, ch_id, lease_sec=30.0)
        self.assertIsNotNone(reclaimed)

    async def test_unsubscribe_race_before_send_strips_mention_in_retry_and_realtime(self) -> None:
        """發送前若收件人剛退訂，背景重試與即時發送都必須在送出前即時過濾有效收件人。"""
        self.store.upsert_trade_alert(channel_id=9101, user_id=101, company_id="comp_race", company_name="競態公司")
        self.store.upsert_trade_alert(channel_id=9101, user_id=202, company_id="comp_race", company_name="競態公司")

        # 1) 背景重試情境：payload 原本含 [101, 202]，但 101 剛從訂閱表被移除
        ev_retry = "trade:comp_race:tr_r1"
        payload = json.dumps(
            {
                "content": "成交 <@101> <@202>",
                "content_without_mentions": "成交",
                "recipient_user_ids": [101, 202],
                "embed": {"title": "成交通知"},
            },
            ensure_ascii=False,
        )
        self.store.mark_notification_delivery(ev_retry, 9101, "pending", payload_json=payload, retry_delay_sec=0)
        # 刻意直接從 trade_alerts 移除 101，模擬 payload 已讀入或尚未清理時的競態
        with self.store._connect() as conn:
            conn.execute("DELETE FROM trade_alerts WHERE channel_id = 9101 AND user_id = 101 AND company_id = 'comp_race'")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._last_delivery_prune_ts = 10**12

        sent_contents: list[str] = []

        async def _fake_send(ch_id: int, *, content=None, **kwargs):
            sent_contents.append(str(content or ""))
            return (object(), "ok")

        bot_inst._send_channel_notification = _fake_send
        await bot_inst._retry_pending_deliveries()

        self.assertEqual(len(sent_contents), 1)
        self.assertNotIn("<@101>", sent_contents[0])
        self.assertIn("<@202>", sent_contents[0])

        # 2) 即時發送情境：202 也退訂後，_deliver_to_channel 必須完全取消發送
        self.store.remove_trade_alert(9101, 202, "comp_race")
        await bot_inst._deliver_to_channel(
            "trade:comp_race:tr_r2",
            9101,
            content="成交 <@202>",
            embed=bot_mod.discord.Embed(title="成交2"),
            recipient_user_ids=[202],
        )
        self.assertEqual(len(sent_contents), 1)

    async def test_shared_ddp_rate_limiter_across_short_and_long_connections(self) -> None:
        """短連線 ACGNStockClient 與長連線 DDPRealtimeWatcher 共用同一個 DDPSubRateLimiter。"""
        limiter = DDPSubRateLimiter(max_per_window=2, window_sec=1.0)
        api_client = ACGNStockClient()
        watcher = DDPRealtimeWatcher()
        api_client._sub_rate_limiter = limiter
        watcher._sub_rate_limiter = limiter

        await api_client._sub_rate_limiter.acquire()
        await watcher._acquire_sub_slot()
        self.assertEqual(len(limiter._timestamps), 2)

        # 第三次請求會進入等待，驗證不會立刻通過
        third_task = asyncio.create_task(api_client._sub_rate_limiter.acquire())
        await asyncio.sleep(0.05)
        self.assertFalse(third_task.done())
        third_task.cancel()
        try:
            await third_task
        except asyncio.CancelledError:
            pass

    async def test_fetch_museum_text_safe_enforces_max_bytes(self) -> None:
        """_fetch_museum_text_safe 必須阻擋超過 max_bytes 的 Content-Length 或串流回應。"""
        client = ACGNStockClient()

        class _FakeStream:
            def __init__(self, data: bytes | list[bytes]) -> None:
                self._chunks = list(data) if isinstance(data, list) else ([data] if data else [])
                self.read_calls = 0

            async def read(self, n: int = -1) -> bytes:
                self.read_calls += 1
                if not self._chunks:
                    return b""
                head = self._chunks.pop(0)
                if n >= 0 and len(head) > n:
                    self._chunks.insert(0, head[n:])
                    return head[:n]
                return head

        class _FakeResp:
            def __init__(self, status: int, headers: dict, body: bytes | list[bytes]) -> None:
                self.status = status
                self.headers = headers
                self.content = _FakeStream(body)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _FakeSession:
            def __init__(self, resp) -> None:
                self._resp = resp

            def get(self, url, allow_redirects=False):
                return self._resp

        # 1) Content-Length 超限
        s1 = _FakeSession(_FakeResp(200, {"Content-Length": "5000"}, b"x" * 10))
        txt1, _ = await client._fetch_museum_text_safe(
            s1, "https://museum.acgn-stock.com/round1/", max_bytes=2048
        )
        self.assertIsNone(txt1)

        # 2) 無 Content-Length 但實際內容超限
        s2 = _FakeSession(_FakeResp(200, {}, b"a" * 3000))
        txt2, _ = await client._fetch_museum_text_safe(
            s2, "https://museum.acgn-stock.com/round1/", max_bytes=2048
        )
        self.assertIsNone(txt2)

        # 3) 多分段到達且未超限時必須完整組合至 EOF，不得提早截斷
        s3 = _FakeSession(_FakeResp(200, {}, [b"hello ", b"museum ", b"world!"]))
        txt3, final3 = await client._fetch_museum_text_safe(
            s3, "https://museum.acgn-stock.com/round1/", max_bytes=2048
        )
        self.assertEqual(txt3, "hello museum world!")
        self.assertEqual(final3, "https://museum.acgn-stock.com/round1/")

        # 4) 多分段累積超限時應立即中止並回傳 None
        resp4 = _FakeResp(200, {}, [b"a" * 1000, b"b" * 1000, b"c" * 200, b"d" * 1000])
        s4 = _FakeSession(resp4)
        txt4, _ = await client._fetch_museum_text_safe(
            s4, "https://museum.acgn-stock.com/round1/", max_bytes=2048
        )
        self.assertIsNone(txt4)
        self.assertLessEqual(resp4.content.read_calls, 3)

    def test_health_status_file_written_atomically(self) -> None:
        """_write_health_status 必須原子寫入含 pid / discord_ready / ddp_connected 的健康狀態檔。"""
        import os as _os
        import tempfile as _tempfile

        from unittest.mock import patch
        from acgnbot import operational_lifecycle as op_mod

        with _tempfile.TemporaryDirectory() as tmpd:
            health_path = _os.path.join(tmpd, "bot_health.json")
            bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            bot_inst._health_file = health_path
            bot_inst.started_at = 1700000000.0
            bot_inst._discord_ready = False
            bot_inst.realtime = types.SimpleNamespace(is_connected=True, active_sub_count=4)

            with patch.object(op_mod.time, "time", side_effect=[1700000100.0, 1700000100.0, 1700000250.0, 1700000250.0]):
                bot_inst._write_health_status(discord_ready=True)
                self.assertTrue(_os.path.exists(health_path))
                self.assertFalse(_os.path.exists(f"{health_path}.tmp"))
                with open(health_path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                self.assertEqual(data["pid"], _os.getpid())
                self.assertEqual(data["started_at"], 1700000000.0)
                self.assertEqual(data["updated_at"], 1700000100.0)
                self.assertTrue(data["discord_ready"])
                self.assertTrue(data["ddp_connected"])
                self.assertEqual(data["active_subs"], 4)

                # 多次更新健康狀態檔時，started_at 必須維持原始啟動時間不變
                bot_inst._write_health_status(discord_ready=True)
                with open(health_path, "r", encoding="utf-8") as fh:
                    data2 = json.load(fh)
                self.assertEqual(data2["started_at"], 1700000000.0)
                self.assertEqual(data2["updated_at"], 1700000250.0)


    async def test_one_shot_target_alert_retries_after_auto_delete_and_respects_manual_cancel(self) -> None:
        """單次目標價提醒首次失敗並自動刪除後，背景重試仍必須補發；但手動退訂或黑名單清除後則不得補發。"""
        alert_id_1 = self.store.add_target_price_alert(
            channel_id=9301,
            user_id=301,
            company_id="comp_t1",
            company_name="單次目標公司",
            price_field="lastPrice",
            direction="above",
            target_price=100,
            one_shot=True,
        )
        alert_id_2 = self.store.add_target_price_alert(
            channel_id=9301,
            user_id=302,
            company_id="comp_t1",
            company_name="單次目標公司",
            price_field="lastPrice",
            direction="above",
            target_price=100,
            one_shot=True,
        )

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._company_price_locks = defaultdict(asyncio.Lock)
        bot_inst.blacklisted_user_ids = set()
        bot_inst._last_delivery_prune_ts = 10**12
        bot_inst.company_catalog = []

        async def _fake_vip_extra(cid: str, use_cache: bool = True) -> float:
            return 0.0

        async def _fake_sync() -> None:
            return None

        bot_inst.api = types.SimpleNamespace(get_company_vip_extra_shares=_fake_vip_extra)
        bot_inst.sync_realtime_watchers = _fake_sync

        # 第一次觸發：模擬 Discord 暫時失敗 -> 兩筆皆進 pending，且單次提醒均自動刪除
        async def _fail_send(ch_id: int, **kwargs):
            return (None, "transient")

        bot_inst._send_channel_notification = _fail_send
        await bot_inst._on_realtime_company_changed(
            {"_id": "comp_t1", "companyName": "單次目標公司", "lastPrice": 120, "listPrice": 120},
            90,
            90,
        )
        self.assertEqual(self.store.list_all_target_price_alerts(), [])

        # 使用者 302 後來被加入黑名單（清除 pending）；301 未取消，應正常補發
        self.store.remove_all_user_subscriptions(302)

        # 將 next_retry_at 調為立即到期
        with self.store._connect() as conn:
            conn.execute("UPDATE notification_deliveries SET next_retry_at = 0 WHERE status = 'pending'")

        delivered_contents: list[str] = []

        async def _ok_send(ch_id: int, *, content=None, **kwargs):
            delivered_contents.append(str(content or ""))
            return (object(), "ok")

        bot_inst._send_channel_notification = _ok_send
        await bot_inst._retry_pending_deliveries()

        self.assertEqual(len(delivered_contents), 1)
        self.assertIn("<@301>", delivered_contents[0])
        self.assertNotIn("<@302>", delivered_contents[0])

    async def test_discord_disconnect_and_resume_update_health_status(self) -> None:
        """on_disconnect 必須將 discord_ready 更新為 False，on_resumed 必須恢復為 True。"""
        import os as _os
        import tempfile as _tempfile

        with _tempfile.TemporaryDirectory() as tmpd:
            health_path = _os.path.join(tmpd, "bot_health.json")
            bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            bot_inst._health_file = health_path
            bot_inst.started_at = 1700000000.0
            bot_inst._discord_ready = True
            bot_inst.realtime = types.SimpleNamespace(is_connected=True, active_sub_count=2)

            await bot_inst.on_disconnect()
            with open(health_path, "r", encoding="utf-8") as fh:
                d1 = json.load(fh)
                self.assertFalse(d1["discord_ready"])
                self.assertEqual(d1["started_at"], 1700000000.0)

            await bot_inst.on_resumed()
            with open(health_path, "r", encoding="utf-8") as fh:
                d2 = json.load(fh)
                self.assertTrue(d2["discord_ready"])
                self.assertEqual(d2["started_at"], 1700000000.0)


    async def test_one_shot_sending_race_blocks_newly_blacklisted_user(self) -> None:
        """單次目標價通知進入 sending 認領階段時若使用者剛被加入黑名單，補發必須阻斷該使用者的 @mention。"""
        ev_key = "target:555:120:1700000000"
        ch_id = 9401
        payload = json.dumps(
            {
                "content": "達標 <@401>",
                "content_without_mentions": "達標",
                "recipient_user_ids": [401],
                "skip_subscription_recheck": True,
                "embed": {"title": "[指定價位達標] 測試公司"},
            },
            ensure_ascii=False,
        )
        self.store.mark_notification_delivery(ev_key, ch_id, "pending", payload_json=payload, retry_delay_sec=0)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst.blacklisted_user_ids = set()
        bot_inst._last_delivery_prune_ts = 10**12

        # 模擬 claim_pending_delivery 完成（已轉為 sending）當下，管理員將 401 加入黑名單
        orig_claim = self.store.claim_pending_delivery

        def _claim_then_blacklist(ek: str, cid: int, *, lease_sec: float = 60.0):
            claimed = orig_claim(ek, cid, lease_sec=lease_sec)
            self.store.add_blacklisted_user(401, reason="abuse", added_by=1)
            bot_inst.blacklisted_user_ids.add(401)
            self.store.remove_all_user_subscriptions(401)
            return claimed

        self.store.claim_pending_delivery = _claim_then_blacklist  # type: ignore[method-assign]

        sent_calls: list[str] = []

        async def _spy_send(cid: int, *, content=None, **kwargs):
            sent_calls.append(str(content or ""))
            return (object(), "ok")

        bot_inst._send_channel_notification = _spy_send
        await bot_inst._retry_pending_deliveries()

        self.assertEqual(sent_calls, [])
        with self.store._connect() as conn:
            rem = conn.execute(
                "SELECT status FROM notification_deliveries WHERE event_key = ? AND channel_id = ?",
                (ev_key, ch_id),
            ).fetchone()
        self.assertIsNone(rem)


    async def test_scheduled_push_filters_blacklisted_users_and_only_marks_sent_on_success(self) -> None:
        """定時推播必須過濾黑名單使用者，且發送失敗時不得提前更新 last_sent_ts。"""
        self.store.upsert_scheduled_sub(
            channel_id=9501,
            user_id=501,
            company_id="comp_sch",
            company_name="定時公司",
            interval_minutes=60,
        )
        self.store.upsert_scheduled_sub(
            channel_id=9501,
            user_id=502,
            company_id="comp_sch",
            company_name="定時公司",
            interval_minutes=60,
        )
        # 讓兩筆定時訂閱立即到期（upsert_scheduled_sub 預設以現在時間為基準）
        with self.store._connect() as conn:
            conn.execute("UPDATE scheduled_subs SET last_sent_ts = 0 WHERE channel_id = 9501")
        # 501 加入黑名單但保留訂閱（模擬 clear_subs=False）
        self.store.add_blacklisted_user(501, reason="abuse", added_by=1)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = {501}
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._last_delivery_prune_ts = 10**12
        bot_inst._health_file = ""
        bot_inst._discord_ready = True
        bot_inst._write_health_status = lambda **kw: None
        bot_inst.realtime = types.SimpleNamespace(
            get_company_snapshot=lambda cid: {
                "_id": cid,
                "companyName": "定時公司",
                "listPrice": 100,
                "lastPrice": 100,
                "profit": 1000,
                "totalRelease": 100,
                "totalValue": 10000,
                "capital": 10000,
            }
        )

        async def _fake_vip(cid: str, use_cache: bool = True) -> float:
            return 0.0

        bot_inst.api = types.SimpleNamespace(get_company_vip_extra_shares=_fake_vip)

        # 第一次模擬發送失敗：不應更新 mark_scheduled_sent
        sent_contents: list[str] = []
        fail_first = {"fail": True}

        async def _send(ch_id: int, *, content=None, **kwargs):
            if fail_first["fail"]:
                return (None, "transient")
            sent_contents.append(str(content or ""))
            return (object(), "ok")

        bot_inst._send_channel_notification = _send
        loop_fn = getattr(bot_inst.scheduled_push_loop, 'coro', None) or getattr(bot_inst.scheduled_push_loop, 'fn', None) or bot_inst.scheduled_push_loop
        await loop_fn(bot_inst)
        # 失敗後 502 仍應在 due 清單中
        due_after_fail = [s.user_id for s in self.store.list_due_scheduled_subs()]
        self.assertIn(502, due_after_fail)

        # 第二次發送成功：只提及 502（不含黑名單 501），且 502 已被標記送達
        fail_first["fail"] = False
        loop_fn = getattr(bot_inst.scheduled_push_loop, 'coro', None) or getattr(bot_inst.scheduled_push_loop, 'fn', None) or bot_inst.scheduled_push_loop
        await loop_fn(bot_inst)
        self.assertEqual(len(sent_contents), 1)
        self.assertIn("<@502>", sent_contents[0])
        self.assertNotIn("<@501>", sent_contents[0])
        due_after_ok = [s.user_id for s in self.store.list_due_scheduled_subs()]
        self.assertNotIn(502, due_after_ok)

    async def test_foundation_result_uses_deliver_to_channel_for_persistence_and_blacklist(self) -> None:
        """新創 12 小時到期結果通知必須經 _deliver_to_channel 發送，支援黑名單過濾與失敗持久化補發。"""
        self.store.upsert_foundation_alert(channel_id=9601, user_id=601)
        self.store.upsert_foundation_alert(channel_id=9601, user_id=602)
        self.store.add_blacklisted_user(601, reason="abuse", added_by=1)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = {601}
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._foundation_end_tasks = {}
        bot_inst.is_closed = lambda: False

        async def _no_company(fid: str, use_cache: bool = False):
            return None

        async def _no_foundations(keyword: str = "", offset: int = 0, use_cache: bool = False):
            return []

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_no_company,
            get_foundation_list=_no_foundations,
        )

        captured: list[str] = []

        async def _transient_fail(ch_id: int, *, content=None, **kwargs):
            captured.append(str(content or ""))
            return (None, "transient")

        bot_inst._send_channel_notification = _transient_fail
        await bot_inst._wait_and_check_foundation_result(
            "fid_123",
            {"companyName": "新創測試", "founderName": "創立人A", "endTs": 1, "picture": ""},
        )
        # 首次暫時失敗時應僅針對非黑名單 602 嘗試發送並持久化 pending
        self.assertEqual(len(captured), 1)
        self.assertIn("<@602>", captured[0])
        self.assertNotIn("<@601>", captured[0])
        self.assertTrue(self.store.has_pending_delivery("foundation:result:fid_123:failed"))

    async def test_retry_db_error_preserves_pending_instead_of_dead_letter(self) -> None:
        """背景補發期間若查詢黑名單／訂閱表發生 SQLite 暫時性錯誤，不得將有效通知誤轉為 dead_letter。"""
        ev_key = "trade:comp_db:tr_db_1"
        ch_id = 9701
        payload = json.dumps(
            {
                "content": "成交 <@701>",
                "content_without_mentions": "成交",
                "recipient_user_ids": [701],
                "embed": {"title": "成交通知"},
            },
            ensure_ascii=False,
        )
        self.store.mark_notification_delivery(ev_key, ch_id, "pending", payload_json=payload, retry_delay_sec=0)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._last_delivery_prune_ts = 10**12

        orig_bl = self.store.list_blacklisted_user_ids

        def _raise_db_locked():
            raise RuntimeError("database is locked")

        self.store.list_blacklisted_user_ids = _raise_db_locked  # type: ignore[method-assign]
        try:
            await bot_inst._retry_pending_deliveries()
        finally:
            self.store.list_blacklisted_user_ids = orig_bl  # type: ignore[method-assign]

        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT status, payload_json FROM notification_deliveries WHERE event_key = ? AND channel_id = ?",
                (ev_key, ch_id),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "pending")
        self.assertIn("成交通知", row["payload_json"])



    async def test_ddp_reconnect_emits_reconnected_without_blocking_on_resubscribe(self) -> None:
        """首次連線若曾斷線（包含限流重訂期間），重連後必須立即發送 reconnected 且不被 _resubscribe_all 阻塞。"""
        import ddp_client as ddp_mod

        events: list[tuple[str, str | None]] = []
        reconnected_ev = asyncio.Event()

        async def _on_state(state: str, reason: str | None, metric: float) -> None:
            events.append((state, reason))
            if state == "reconnected":
                reconnected_ev.set()

        watcher = DDPRealtimeWatcher(on_connection_state=_on_state)
        watcher._desired_subs["company:c1"] = ("companyDetail", ["c1"])
        # 模擬啟動首次連線尚未跑完即斷線（_has_connected_once 仍為 False，但已有 _disconnected_at）
        watcher._disconnected_at = 1_700_000_000.0
        watcher._running = True

        resub_gate = asyncio.Event()

        async def _slow_resub() -> None:
            await resub_gate.wait()

        watcher._resubscribe_all = _slow_resub  # type: ignore[method-assign]

        class _FakeWS:
            def __init__(self) -> None:
                self.sent: list[dict] = []
                self._recv_count = 0

            async def send(self, raw: str) -> None:
                self.sent.append(json.loads(raw))

            async def recv(self) -> str:
                self._recv_count += 1
                return json.dumps({"msg": "connected", "session": "s1"})

            def __aiter__(self):
                return self

            async def __anext__(self) -> str:
                await reconnected_ev.wait()
                watcher._running = False
                raise StopAsyncIteration

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        orig_connect = ddp_mod.websockets.connect
        ddp_mod.websockets.connect = lambda *a, **kw: _FakeWS()  # type: ignore[assignment]
        try:
            await asyncio.wait_for(watcher._run_loop(), timeout=2.0)
        finally:
            resub_gate.set()
            ddp_mod.websockets.connect = orig_connect  # type: ignore[assignment]

        state_names = [s for s, _ in events]
        self.assertIn("reconnected", state_names)
        self.assertNotIn("connected", state_names)



    async def test_blacklist_fence_blocks_in_flight_retry_and_waits_for_active_send(self) -> None:
        """黑名單必須阻斷重試中的 @mention，並在有在途 channel.send() 時等待其結束才回報成功。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._user_delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(64))

        async def _noop_sync() -> None:
            return None

        bot_inst.sync_realtime_watchers = _noop_sync

        # 情境 A：第一次發送暫時失敗、重試前將 801 加入黑名單 -> 第二次重試不得再提及 801，僅保留 802
        sent_payloads: list[str] = []
        attempt_no = {"n": 0}

        class _RetryChannel(bot_mod.discord.abc.Messageable):
            async def send(self, *, content=None, embed=None, allowed_mentions=None):
                attempt_no["n"] += 1
                if attempt_no["n"] == 1:
                    # 模擬第一次發送遇到暫時錯誤，同時 801 被加入黑名單
                    bot_inst.blacklisted_user_ids.add(801)
                    raise RuntimeError("temporary 503")
                sent_payloads.append(str(content or ""))
                return object()

        bot_inst.get_channel = lambda ch_id: _RetryChannel()
        orig_sleep = asyncio.sleep
        asyncio.sleep = lambda _d: orig_sleep(0)  # type: ignore[assignment]
        try:
            _, status = await bot_inst._send_channel_notification(
                9801,
                content="通知 <@801> <@802>",
                embed=bot_mod.discord.Embed(title="重試競態測試"),
                recipient_user_ids=[801, 802],
                content_without_mentions="通知",
            )
        finally:
            asyncio.sleep = orig_sleep  # type: ignore[assignment]

        self.assertEqual(status, "ok")
        self.assertEqual(len(sent_payloads), 1)
        self.assertNotIn("<@801>", sent_payloads[0])
        self.assertIn("<@802>", sent_payloads[0])

        # 情境 B：在途 channel.send() 正在執行時呼叫 add_user_to_blacklist_and_sync(803) 必須等待送出完成
        entered_send = asyncio.Event()
        release_send = asyncio.Event()
        timeline: list[str] = []

        class _SlowChannel(bot_mod.discord.abc.Messageable):
            async def send(self, *, content=None, embed=None, allowed_mentions=None):
                timeline.append("send_start")
                entered_send.set()
                await release_send.wait()
                timeline.append("send_done")
                return object()

        bot_inst.get_channel = lambda ch_id: _SlowChannel()
        send_task = asyncio.create_task(
            bot_inst._send_channel_notification(
                9802,
                content="通知 <@803>",
                embed=bot_mod.discord.Embed(title="在途發送測試"),
                recipient_user_ids=[803],
            )
        )
        await entered_send.wait()

        bl_task = asyncio.create_task(
            bot_inst.add_user_to_blacklist_and_sync(803, reason="abuse", added_by=1, clear_subs=False)
        )
        await asyncio.sleep(0.03)
        # 在途 send 尚未結束前，黑名單同步不得提前返回
        self.assertFalse(bl_task.done())
        release_send.set()
        await asyncio.gather(send_task, bl_task)
        self.assertEqual(timeline, ["send_start", "send_done"])
        self.assertIn(803, bot_inst.blacklisted_user_ids)

    async def test_consecutive_retry_db_errors_do_not_consume_retry_quota(self) -> None:
        """連續發生 15 次 SQLite 暫時性錯誤（超過預設 10 次上限）時，不得消耗 retry_count 或誤轉 dead_letter。"""
        ev_key = "trade:comp_db15:tr_db_15"
        ch_id = 9811
        payload = json.dumps(
            {
                "content": "成交 <@811>",
                "content_without_mentions": "成交",
                "recipient_user_ids": [811],
                "embed": {"title": "連續DB錯誤測試"},
            },
            ensure_ascii=False,
        )
        self.store.mark_notification_delivery(ev_key, ch_id, "pending", payload_json=payload, retry_delay_sec=0)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._user_delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(64))
        bot_inst._last_delivery_prune_ts = 10**12

        orig_bl = self.store.list_blacklisted_user_ids

        def _raise_locked():
            raise RuntimeError("database is locked")

        self.store.list_blacklisted_user_ids = _raise_locked  # type: ignore[method-assign]
        try:
            for _ in range(15):
                with self.store._connect() as conn:
                    conn.execute(
                        "UPDATE notification_deliveries SET next_retry_at = 0 WHERE event_key = ? AND channel_id = ?",
                        (ev_key, ch_id),
                    )
                await bot_inst._retry_pending_deliveries()
        finally:
            self.store.list_blacklisted_user_ids = orig_bl  # type: ignore[method-assign]

        with self.store._connect() as conn:
            row = conn.execute(
                "SELECT status, retry_count, payload_json FROM notification_deliveries WHERE event_key = ? AND channel_id = ?",
                (ev_key, ch_id),
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["status"], "pending")
        # 首次建立 pending 時 retry_count=1；連續 15 次 DB 錯誤後必須維持為 1（0 次消耗）
        self.assertEqual(int(row["retry_count"]), 1)
        self.assertIn("連續DB錯誤測試", row["payload_json"])

    async def test_ddp_resubscribe_state_and_compensation_retry(self) -> None:
        """背景重訂失敗應補償補訂；僅送出 sub 尚未收到 ready 時不得視為 synced，收到伺服器 ready 後才轉為 synced。"""
        import ddp_client as ddp_mod

        watcher = DDPRealtimeWatcher()
        watcher._desired_subs["company:c_comp"] = ("companyDetail", ["c_comp"])
        watcher._running = True

        fail_once = {"failed": False}
        sub_sent_ev = asyncio.Event()
        sent_sub_ids: list[str] = []
        snapshots: dict[str, object] = {}
        orig_resub = watcher._resubscribe_all

        async def _flaky_resub() -> None:
            if not fail_once["failed"]:
                fail_once["failed"] = True
                raise RuntimeError("transient send hiccup")
            await orig_resub()

        watcher._resubscribe_all = _flaky_resub  # type: ignore[method-assign]

        class _FakeWS:
            def __init__(self) -> None:
                self._step = 0

            async def send(self, raw: str) -> None:
                msg = json.loads(raw)
                if msg.get("msg") == "sub":
                    sent_sub_ids.append(str(msg.get("id") or ""))
                    sub_sent_ev.set()

            async def recv(self) -> str:
                return json.dumps({"msg": "connected", "session": "s_comp"})

            def __aiter__(self):
                return self

            async def __anext__(self) -> str:
                self._step += 1
                if self._step == 1:
                    await sub_sent_ev.wait()
                    await asyncio.sleep(0.02)
                    # 此時僅送出 sub、尚未收到伺服器 ready，必須仍為 False
                    snapshots["synced_before_ready"] = watcher.is_subscriptions_synced
                    snapshots["ready_before"] = watcher.ready_sub_count
                    return json.dumps({"msg": "ready", "subs": list(sent_sub_ids)})
                # 收到 ready 後確認狀態已轉為 synced
                snapshots["synced_after_ready"] = watcher.is_subscriptions_synced
                snapshots["ready_after"] = watcher.ready_sub_count
                snapshots["state_after"] = watcher.resub_state
                watcher._running = False
                raise StopAsyncIteration

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        orig_connect = ddp_mod.websockets.connect
        orig_sleep = asyncio.sleep

        async def _fast_sleep(delay: float) -> None:
            await orig_sleep(0.01 if delay >= 1.0 else delay)

        ddp_mod.websockets.connect = lambda *a, **kw: _FakeWS()  # type: ignore[assignment]
        ddp_mod.asyncio.sleep = _fast_sleep  # type: ignore[assignment]
        try:
            await asyncio.wait_for(watcher._run_loop(), timeout=2.0)
        finally:
            ddp_mod.websockets.connect = orig_connect  # type: ignore[assignment]
            ddp_mod.asyncio.sleep = orig_sleep  # type: ignore[assignment]

        self.assertTrue(fail_once["failed"])
        self.assertFalse(snapshots.get("synced_before_ready"))
        self.assertEqual(snapshots.get("ready_before"), 0)
        self.assertTrue(snapshots.get("synced_after_ready"))
        self.assertEqual(snapshots.get("ready_after"), 1)
        self.assertEqual(snapshots.get("state_after"), "synced")

    async def test_ddp_permanent_nosub_marks_partial_failure(self) -> None:
        """非限流性的永久 nosub 必須將同步狀態標記為 partial_failure，不得視為 synced。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._desired_subs["company:c_perm"] = ("companyDetail", ["c_perm"])
        watcher._active_subs["company:c_perm"] = "sid_perm"
        watcher._id_to_key["sid_perm"] = "company:c_perm"

        await watcher._handle_message(
            {"msg": "nosub", "id": "sid_perm", "error": {"error": 403, "reason": "Forbidden"}}
        )
        self.assertEqual(watcher.resub_state, "partial_failure")
        self.assertEqual(watcher.failed_sub_count, 1)
        self.assertFalse(watcher.is_subscriptions_synced)

    async def test_ddp_incremental_sync_failure_triggers_compensation(self) -> None:
        """正常運作期間 sync_subscriptions() 新增訂閱失敗時，必須標記 degraded 並啟動背景補償補訂。"""
        import ddp_client as ddp_mod

        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()

        sent_keys: list[str] = []
        fail_first = {"failed": False}

        async def _flaky_send(payload: dict) -> None:
            if payload.get("msg") == "sub":
                if not fail_first["failed"]:
                    fail_first["failed"] = True
                    raise RuntimeError("temporary write error")
                sent_keys.append(str(payload.get("name")))

        watcher._send_json = _flaky_send  # type: ignore[method-assign]
        orig_sleep = asyncio.sleep

        async def _fast_sleep(delay: float) -> None:
            await orig_sleep(0.01 if delay >= 1.0 else delay)

        ddp_mod.asyncio.sleep = _fast_sleep  # type: ignore[assignment]
        try:
            await watcher.sync_subscriptions(
                company_ids={"c_inc"},
                order_watches={},
                watch_foundations=False,
            )
            self.assertEqual(watcher.resub_state, "degraded")
            self.assertIsNotNone(watcher._compensation_task)
            await asyncio.wait_for(watcher._compensation_task, timeout=2.0)
        finally:
            ddp_mod.asyncio.sleep = orig_sleep  # type: ignore[assignment]

        self.assertIn("company:c_inc", watcher._active_subs)
        self.assertIn("variables", watcher._active_subs)

    async def test_blacklist_fence_runs_in_finally_even_when_sync_raises(self) -> None:
        """即使 sync_realtime_watchers() 發生例外，add_user_to_blacklist_and_sync 仍必須等待在途發送鎖釋放。"""
        self.store.upsert_trade_alert(channel_id=9901, user_id=901, company_id="c_fin", company_name="柵欄公司")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._user_delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(64))

        async def _broken_sync() -> None:
            raise RuntimeError("sync watcher failed")

        bot_inst.sync_realtime_watchers = _broken_sync

        entered_send = asyncio.Event()
        release_send = asyncio.Event()

        class _SlowCh(bot_mod.discord.abc.Messageable):
            async def send(self, *, content=None, embed=None, allowed_mentions=None):
                entered_send.set()
                await release_send.wait()
                return object()

        bot_inst.get_channel = lambda ch_id: _SlowCh()
        send_task = asyncio.create_task(
            bot_inst._send_channel_notification(
                9901,
                content="通知 <@901>",
                embed=bot_mod.discord.Embed(title="finally測試"),
                recipient_user_ids=[901],
            )
        )
        await entered_send.wait()

        bl_task = asyncio.create_task(
            bot_inst.add_user_to_blacklist_and_sync(901, reason="abuse", added_by=1, clear_subs=True)
        )
        await asyncio.sleep(0.03)
        # 即使 sync_realtime_watchers 拋錯，finally 仍必須卡在發送鎖等待在途 send 結束
        self.assertFalse(bl_task.done())
        release_send.set()
        await send_task
        with self.assertRaises(RuntimeError):
            await bl_task
        self.assertIn(901, bot_inst.blacklisted_user_ids)



    async def test_ddp_transient_5xx_nosub_retries_before_partial_failure(self) -> None:
        """5xx／暫時性 nosub 應先退避重試最多 3 次（維持 degraded），第 4 次仍失敗才轉 partial_failure。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._desired_subs["company:c_503"] = ("companyDetail", ["c_503"])

        scheduled_delays: list[float] = []

        async def _fake_retry(key: str, delay: float = 20.0) -> None:
            scheduled_delays.append(delay)

        watcher._retry_single_sub = _fake_retry  # type: ignore[method-assign]

        for i in range(1, 4):
            watcher._active_subs["company:c_503"] = f"sid_{i}"
            watcher._id_to_key[f"sid_{i}"] = "company:c_503"
            await watcher._handle_message(
                {"msg": "nosub", "id": f"sid_{i}", "error": {"error": 503, "reason": "Service unavailable"}}
            )
            self.assertEqual(watcher.resub_state, "degraded")
            self.assertEqual(watcher.failed_sub_count, 0)

        await asyncio.sleep(0.02)
        self.assertEqual(len(scheduled_delays), 3)

        # 第 4 次仍失敗：應轉為 partial_failure 並記入 failed_subs
        watcher._active_subs["company:c_503"] = "sid_4"
        watcher._id_to_key["sid_4"] = "company:c_503"
        await watcher._handle_message(
            {"msg": "nosub", "id": "sid_4", "error": {"error": 503, "reason": "Service unavailable"}}
        )
        self.assertEqual(watcher.resub_state, "partial_failure")
        self.assertEqual(watcher.failed_sub_count, 1)
        self.assertIn("company:c_503", watcher.failed_subs)

    async def test_partial_failure_sends_throttled_system_alert(self) -> None:
        """DDP 轉為 partial_failure 時應發送系統監控警報，300 秒內節流不洗版，恢復 synced 後重置冷卻。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._health_file = ""
        bot_inst._discord_ready = True
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._write_health_status = lambda **kw: None
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9999, "user_id": 1}
        bot_inst.realtime = types.SimpleNamespace(
            is_connected=True,
            ready_sub_count=12,
            desired_sub_count=13,
            failed_subs={"company:c_err": "Forbidden"},
        )

        sent_embeds: list[object] = []

        async def _capture_notice(embed, timeout: float = 8.0) -> None:
            sent_embeds.append(embed)

        bot_inst._send_system_status_notice = _capture_notice

        await bot_inst._on_realtime_connection_state("partial_failure", None, 0.0)
        self.assertEqual(len(sent_embeds), 1)
        self.assertIn("部分即時訂閱失敗", str(getattr(sent_embeds[0], "title", "")))

        # 300 秒內再次觸發應被節流
        await bot_inst._on_realtime_connection_state("partial_failure", None, 0.0)
        self.assertEqual(len(sent_embeds), 1)

        # 恢復 synced 後再遇 partial_failure 應重新發報
        await bot_inst._on_realtime_connection_state("synced", None, 0.0)
        await bot_inst._on_realtime_connection_state("partial_failure", None, 0.0)
        self.assertEqual(len(sent_embeds), 2)

    def test_deploy_yml_locks_github_sha_and_rejects_failed_subs(self) -> None:
        """deploy.yml 必須鎖定 github.sha 部署且健康檢查拒絕 failed_subs > 0。"""
        from pathlib import Path as _Path

        root = _Path(__file__).resolve().parent.parent
        ypath = root / ".github" / "workflows" / "deploy.yml"
        if not ypath.exists():
            ypath = root / "deploy.yml"
        ytext = ypath.read_text(encoding="utf-8")
        self.assertIn("TARGET_SHA: ${{ github.sha }}", ytext)
        self.assertIn('git reset --hard "$TARGET_SHA"', ytext)
        self.assertIn("failed == 0", ytext)



    async def test_ddp_sub_ready_ack_timeout_retries_and_marks_partial_failure(self) -> None:
        """單項訂閱若超過 READY ACK 超時仍未收到 ready/nosub，應 unsub 並重試 3 次，第 4 次轉 partial_failure。"""
        import time as _time

        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()
        watcher._sub_ready_timeout_sec = 10.0
        watcher._desired_subs["company:c_hang"] = ("companyDetail", ["c_hang"])

        unsub_ids: list[str] = []
        retry_delays: list[float] = []

        async def _fake_send(payload: dict) -> None:
            if payload.get("msg") == "unsub":
                unsub_ids.append(str(payload.get("id") or ""))

        async def _fake_retry(key: str, delay: float = 20.0) -> None:
            retry_delays.append(delay)

        watcher._send_json = _fake_send  # type: ignore[method-assign]
        watcher._retry_single_sub = _fake_retry  # type: ignore[method-assign]

        for i in range(1, 4):
            sid = f"hang_{i}"
            watcher._active_subs["company:c_hang"] = sid
            watcher._id_to_key[sid] = "company:c_hang"
            watcher._sub_sent_at["company:c_hang"] = _time.monotonic() - 20.0
            cnt = await watcher._check_sub_ready_timeouts()
            self.assertEqual(cnt, 1)
            self.assertEqual(watcher.resub_state, "degraded")
            self.assertEqual(watcher.failed_sub_count, 0)

        await asyncio.sleep(0.02)
        self.assertEqual(len(unsub_ids), 3)
        self.assertEqual(len(retry_delays), 3)

        # 第 4 次仍超時：應標記為 partial_failure（READY ACK timeout）
        watcher._active_subs["company:c_hang"] = "hang_4"
        watcher._id_to_key["hang_4"] = "company:c_hang"
        watcher._sub_sent_at["company:c_hang"] = _time.monotonic() - 20.0
        await watcher._check_sub_ready_timeouts()
        self.assertEqual(watcher.resub_state, "partial_failure")
        self.assertEqual(watcher.failed_subs.get("company:c_hang"), "READY ACK timeout")

    async def test_ddp_ready_emits_sync_progress_for_immediate_health_update(self) -> None:
        """每收到一筆伺服器 ready 回覆即應觸發 sync_progress（全部就緒時轉 synced），讓健康檔即時更新。"""
        emitted: list[str] = []

        async def _on_state(state: str, reason: str | None, metric: float) -> None:
            emitted.append(state)

        watcher = DDPRealtimeWatcher(on_connection_state=_on_state)
        watcher._connected = True
        watcher._running = True
        watcher._resub_state = "syncing"
        watcher._desired_subs["company:c1"] = ("companyDetail", ["c1"])
        watcher._desired_subs["company:c2"] = ("companyDetail", ["c2"])
        watcher._active_subs["company:c1"] = "s1"
        watcher._active_subs["company:c2"] = "s2"
        watcher._id_to_key["s1"] = "company:c1"
        watcher._id_to_key["s2"] = "company:c2"

        await watcher._handle_message({"msg": "ready", "subs": ["s1"]})
        await asyncio.sleep(0.02)
        self.assertIn("sync_progress", emitted)
        self.assertEqual(watcher.ready_sub_count, 1)
        self.assertFalse(watcher.is_subscriptions_synced)

        await watcher._handle_message({"msg": "ready", "subs": ["s2"]})
        await asyncio.sleep(0.02)
        self.assertIn("synced", emitted)
        self.assertEqual(watcher.ready_sub_count, 2)
        self.assertTrue(watcher.is_subscriptions_synced)



    async def test_ddp_unsubscribe_clears_retry_attempts_for_readded_sub(self) -> None:
        """取消訂閱時必須同步清除 _sub_retry_attempts，同一連線重新訂閱後應重新起算重試次數。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()

        async def _noop_send(payload: dict) -> None:
            return None

        watcher._send_json = _noop_send  # type: ignore[method-assign]
        watcher._desired_subs["company:c_readd"] = ("companyDetail", ["c_readd"])
        watcher._active_subs["company:c_readd"] = "sid_old"
        watcher._id_to_key["sid_old"] = "company:c_readd"
        watcher._sub_retry_attempts["company:c_readd"] = 3

        # 取消 c_readd 訂閱
        await watcher.sync_subscriptions(
            company_ids=set(),
            order_watches={},
            watch_foundations=False,
        )
        self.assertNotIn("company:c_readd", watcher._sub_retry_attempts)
        self.assertNotIn("company:c_readd", watcher._active_subs)

        # 重新加入 c_readd 後再遇到一次 503，應從第 1 次重試起算而非直接判定 partial_failure
        await watcher.sync_subscriptions(
            company_ids={"c_readd"},
            order_watches={},
            watch_foundations=False,
        )
        new_sid = watcher._active_subs["company:c_readd"]
        watcher._retry_single_sub = lambda key, delay=20.0: asyncio.sleep(0)  # type: ignore[method-assign]
        await watcher._handle_message(
            {"msg": "nosub", "id": new_sid, "error": {"error": 503, "reason": "Service unavailable"}}
        )
        self.assertEqual(watcher._sub_retry_attempts.get("company:c_readd"), 1)
        self.assertEqual(watcher.resub_state, "degraded")
        self.assertEqual(watcher.failed_sub_count, 0)


    def test_ci_yml_aggregate_job_is_fail_closed_and_actions_pinned(self) -> None:
        """PR CI 聚合檢查 test 必須設 if: always() 並檢查矩陣結果，且所有 Actions 必須固定為 40 碼 commit SHA。"""
        import re

        base = Path(__file__).resolve().parent.parent
        ci_candidates = [base / ".github" / "workflows" / "ci.yml", base / "ci.yml"]
        deploy_candidates = [base / ".github" / "workflows" / "deploy.yml", base / "deploy.yml"]
        ci_text = next((p.read_text(encoding="utf-8") for p in ci_candidates if p.exists()), "")
        deploy_text = next((p.read_text(encoding="utf-8") for p in deploy_candidates if p.exists()), "")
        self.assertTrue(ci_text, "找不到 ci.yml")
        self.assertTrue(deploy_text, "找不到 deploy.yml")

        self.assertIn("if: ${{ always() }}", ci_text)
        self.assertIn("needs.test-matrix.result", ci_text)
        self.assertIn("exit 1", ci_text)

        sha_re = re.compile(r"^[^@\s]+@[0-9a-f]{40}(?:\s+#.*)?$")
        for wf_name, wf_text in (("ci.yml", ci_text), ("deploy.yml", deploy_text)):
            self.assertIn("permissions:", wf_text, f"{wf_name} 必須明確宣告最小 GITHUB_TOKEN permissions")
            uses_vals = [
                line.split("uses:", 1)[1].strip()
                for line in wf_text.splitlines()
                if line.strip().startswith("uses:")
            ]
            self.assertTrue(uses_vals, f"{wf_name} 應包含至少一個 uses:")
            for val in uses_vals:
                self.assertRegex(val, sha_re, f"{wf_name} Action 未固定至完整 40 碼 SHA: {val}")

    async def test_blacklist_modal_waits_for_inflight_delivery_fence(self) -> None:
        """右鍵黑名單 BlacklistReasonModal 必須透過 add_user_to_blacklist_and_sync 等待在途發送鎖釋放。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._user_delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(64))
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = tuple(asyncio.Lock() for _ in range(256))
        bot_inst._owner_ids = {999}

        async def _fake_is_owner(uid: int) -> bool:
            return int(uid) == 999

        sync_reached = asyncio.Event()

        async def _noop_sync() -> None:
            sync_reached.set()

        bot_inst.is_bot_owner = _fake_is_owner  # type: ignore[method-assign]
        bot_inst.sync_realtime_watchers = _noop_sync  # type: ignore[method-assign]

        target_uid = 88088
        self.store.upsert_trade_alert(channel_id=7701, user_id=target_uid, company_id="comp_m", company_name="Modal測試")

        send_started = asyncio.Event()
        allow_send_finish = asyncio.Event()
        events_order: list[str] = []

        class _SlowChannel(bot_mod.discord.abc.Messageable):
            id = 7701

            async def _get_channel(self):
                return self

            async def send(self, **kwargs):
                send_started.set()
                await allow_send_finish.wait()
                events_order.append("send_finished")
                return object()

        slow_ch = _SlowChannel()
        bot_inst.get_channel = lambda ch_id: slow_ch  # type: ignore[method-assign]
        bot_inst._connection = types.SimpleNamespace(user=None)
        if not isinstance(getattr(type(bot_inst), "user", None), property):
            bot_inst.user = None

        orig_bot = bot_mod.bot
        bot_mod.bot = bot_inst
        try:
            send_task = asyncio.create_task(
                bot_inst._send_channel_notification(
                    7701,
                    content=f"通知 <@{target_uid}>",
                    embed=bot_mod.discord.Embed(title="測試"),
                    recipient_user_ids=[target_uid],
                )
            )
            await asyncio.wait_for(send_started.wait(), timeout=2.0)

            target_user = types.SimpleNamespace(id=target_uid, display_name="TargetUser")
            modal = bot_mod.BlacklistReasonModal.__new__(bot_mod.BlacklistReasonModal)
            modal.target = target_user
            modal.is_update = False
            modal.reason_input = types.SimpleNamespace(value="違規濫用")
            modal.clear_subs_input = types.SimpleNamespace(value="是")

            followup_sent = asyncio.Event()

            class _FakeResponse:
                async def defer(self, ephemeral: bool = True):
                    return None

                async def send_message(self, *args, **kwargs):
                    return None

            class _FakeFollowup:
                async def send(self, *args, **kwargs):
                    events_order.append("modal_completed")
                    followup_sent.set()

            interaction = types.SimpleNamespace(
                user=types.SimpleNamespace(id=999),
                response=_FakeResponse(),
                followup=_FakeFollowup(),
            )

            modal_task = asyncio.create_task(modal.on_submit(interaction))
            await asyncio.wait_for(sync_reached.wait(), timeout=2.0)
            await asyncio.sleep(0)
            # 在途 channel.send 尚未結束前，Modal 不得提前回報完成
            self.assertFalse(followup_sent.is_set())
            self.assertIn(target_uid, bot_inst.blacklisted_user_ids)

            allow_send_finish.set()
            await asyncio.wait_for(asyncio.gather(send_task, modal_task), timeout=2.0)
            self.assertEqual(events_order, ["send_finished", "modal_completed"])
        finally:
            bot_mod.bot = orig_bot

    async def test_acgn_command_tree_interaction_check_blacklist_and_owner_exemption(self) -> None:
        """ACGNCommandTree.interaction_check 應阻擋黑名單普通使用者、放行非黑名單與有效 Owner／Admin。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.blacklisted_user_ids = {1001, 9001}
        bot_inst._owner_ids = None

        async def _fake_is_owner(uid: int) -> bool:
            return int(uid) == 9001

        bot_inst.is_bot_owner = _fake_is_owner  # type: ignore[method-assign]

        tree = bot_mod.ACGNCommandTree.__new__(bot_mod.ACGNCommandTree)
        if isinstance(getattr(type(tree), "client", None), property):
            tree._client = bot_inst  # type: ignore[attr-defined]
        else:
            tree.client = bot_inst

        def _make_interaction(uid: int, *, done: bool = False):
            sent: list[tuple[str, bool]] = []

            class _Resp:
                def is_done(self) -> bool:
                    return done

                async def send_message(self, content: str, *, ephemeral: bool = False) -> None:
                    sent.append((content, ephemeral))

            return types.SimpleNamespace(user=types.SimpleNamespace(id=uid), response=_Resp()), sent

        # 1) 黑名單普通使用者 -> 拒絕並發送私密拒絕訊息
        inter_blocked, sent_blocked = _make_interaction(1001, done=False)
        self.assertFalse(await tree.interaction_check(inter_blocked))
        self.assertEqual(sent_blocked, [(bot_mod.BLACKLIST_DENY_MESSAGE, True)])

        # 2) 已回應狀態下黑名單普通使用者 -> 拒絕且不重複送出訊息
        inter_done, sent_done = _make_interaction(1001, done=True)
        self.assertFalse(await tree.interaction_check(inter_done))
        self.assertEqual(sent_done, [])

        # 3) 非黑名單普通使用者 -> 放行
        inter_normal, sent_normal = _make_interaction(2002, done=False)
        self.assertTrue(await tree.interaction_check(inter_normal))
        self.assertEqual(sent_normal, [])

        # 4) 有效 Bot Owner／Admin -> 依既定規則豁免
        inter_owner, sent_owner = _make_interaction(9001, done=False)
        self.assertTrue(await tree.interaction_check(inter_owner))
        self.assertEqual(sent_owner, [])

    async def test_global_view_interaction_check_blocks_blacklisted_including_legacy_views(self) -> None:
        """_global_view_interaction_check 應攔截包含舊 View 按鈕在內的黑名單普通使用者，並放行正常使用者與有效 Owner。"""
        from unittest.mock import patch

        self.assertIs(bot_mod.discord.ui.View.interaction_check, bot_mod._global_view_interaction_check)

        class _LegacyPanelView(bot_mod.discord.ui.View):
            pass

        # 模擬在對象被加入黑名單前即已建立的舊 View 面板
        legacy_view = _LegacyPanelView()

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.blacklisted_user_ids = {1001, 9001}
        bot_inst._owner_ids = None

        async def _fake_is_owner(uid: int) -> bool:
            return int(uid) == 9001

        bot_inst.is_bot_owner = _fake_is_owner  # type: ignore[method-assign]

        def _make_interaction(uid: int, *, done: bool = False):
            sent: list[tuple[str, bool]] = []

            class _Resp:
                def is_done(self) -> bool:
                    return done

                async def send_message(self, content: str, *, ephemeral: bool = False) -> None:
                    sent.append((content, ephemeral))

            return types.SimpleNamespace(user=types.SimpleNamespace(id=uid), response=_Resp()), sent

        with patch.object(bot_mod, "bot", bot_inst):
            # 1) 黑名單普通使用者點擊舊 View -> 拒絕並發送私密拒絕訊息
            inter_blocked, sent_blocked = _make_interaction(1001, done=False)
            self.assertFalse(await legacy_view.interaction_check(inter_blocked))
            self.assertEqual(sent_blocked, [(bot_mod.BLACKLIST_DENY_MESSAGE, True)])

            # 2) 已回應狀態下黑名單普通使用者 -> 拒絕且不重複送出訊息
            inter_done, sent_done = _make_interaction(1001, done=True)
            self.assertFalse(await legacy_view.interaction_check(inter_done))
            self.assertEqual(sent_done, [])

            # 3) 非黑名單普通使用者 -> 放行
            inter_normal, sent_normal = _make_interaction(2002, done=False)
            self.assertTrue(await legacy_view.interaction_check(inter_normal))
            self.assertEqual(sent_normal, [])

            # 4) 有效 Bot Owner／Admin -> 依既定規則豁免
            inter_owner, sent_owner = _make_interaction(9001, done=False)
            self.assertTrue(await legacy_view.interaction_check(inter_owner))
            self.assertEqual(sent_owner, [])

    async def test_ddp_unsubscribe_during_pending_retry_clears_state_and_cancels_stale_retry(self) -> None:
        """訂閱收到暫時性 nosub 正等待延遲重試期間若取消訂閱，應清除殘留狀態並令舊重試工作失效。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()

        sent_subs: list[tuple[object, object]] = []

        async def _fake_send(payload: dict) -> None:
            if payload.get("msg") == "sub":
                sent_subs.append((payload.get("name"), payload.get("params")))

        watcher._send_json = _fake_send  # type: ignore[method-assign]

        # 1) 初始訂閱並模擬暫時性 503 nosub（已移出 _active_subs，進入延遲重試）
        watcher._desired_subs["company:c_race"] = ("companyDetail", ["c_race"])
        watcher._active_subs["company:c_race"] = "sid_1"
        watcher._id_to_key["sid_1"] = "company:c_race"

        scheduled_retry = asyncio.create_task(watcher._retry_single_sub("company:c_race", delay=0.05))
        watcher._active_subs.pop("company:c_race", None)
        watcher._id_to_key.pop("sid_1", None)
        watcher._sub_retry_attempts["company:c_race"] = 2
        watcher._failed_subs["company:c_race"] = "stale_err"
        await asyncio.sleep(0.01)  # 讓舊重試進入 sleep

        # 2) 在舊重試 sleep 期間取消訂閱（此時 key 已不在 _active_subs）
        await watcher.sync_subscriptions(
            company_ids=set(),
            order_watches={},
            watch_foundations=False,
        )
        self.assertNotIn("company:c_race", watcher._sub_retry_attempts)
        self.assertNotIn("company:c_race", watcher._failed_subs)
        self.assertNotIn("company:c_race", watcher._sub_sent_at)
        self.assertNotIn("company:c_race", watcher._ready_keys)

        # 3) 重新把 key 放回 _desired_subs（模擬重新訂閱前夕），舊重試醒來後必須因 generation 不符而中止
        watcher._desired_subs["company:c_race"] = ("companyDetail", ["c_race"])
        await scheduled_retry
        self.assertNotIn(("companyDetail", ["c_race"]), sent_subs)
        self.assertNotIn("company:c_race", watcher._active_subs)

    async def test_ddp_generation_dict_pruned_after_unsubscribe_and_retry_exit(self) -> None:
        """取消訂閱後（含無待重試與舊重試結束後），_sub_key_generations 必須自動清理閒置鍵避免長期累積。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()

        async def _noop_send(payload: dict) -> None:
            return None

        watcher._send_json = _noop_send  # type: ignore[method-assign]

        # 1) 無待執行重試時退訂：立即清除 generation key
        watcher._desired_subs["company:c_idle"] = ("companyDetail", ["c_idle"])
        watcher._active_subs["company:c_idle"] = "sid_idle"
        watcher._id_to_key["sid_idle"] = "company:c_idle"
        watcher._sub_key_generations["company:c_idle"] = 5
        await watcher.sync_subscriptions(company_ids=set(), order_watches={}, watch_foundations=False)
        self.assertNotIn("company:c_idle", watcher._sub_key_generations)

        # 2) 有待執行重試時退訂：先保留遞增後的 generation 阻斷舊任務，待舊任務結束後自動清除
        watcher._desired_subs["company:c_pending"] = ("companyDetail", ["c_pending"])
        retry_task = watcher._schedule_sub_retry("company:c_pending", delay=0.04)
        await asyncio.sleep(0.01)
        watcher._sub_retry_attempts["company:c_pending"] = 1
        await watcher.sync_subscriptions(company_ids=set(), order_watches={}, watch_foundations=False)
        self.assertIn("company:c_pending", watcher._sub_key_generations)
        await asyncio.wait_for(retry_task, timeout=2.0)
        self.assertNotIn("company:c_pending", watcher._sub_key_generations)
        self.assertNotIn("company:c_pending", watcher._pending_retry_counts)

    async def test_is_bot_owner_refreshes_after_ttl_and_revokes_removed_admin(self) -> None:
        """is_bot_owner() 快取超過 TTL 後必須重新查詢 Discord Application Info，即時撤銷已移除之管理員權限。"""
        import time as _time

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._owner_ids = None
        bot_inst._owner_ids_fetched_at = 0.0
        bot_inst.OWNER_CACHE_TTL_SEC = 10.0

        team_members = [
            types.SimpleNamespace(id=1001, membership_state="accepted", role="owner"),
            types.SimpleNamespace(id=2002, membership_state="accepted", role="admin"),
        ]

        async def _fake_app_info():
            return types.SimpleNamespace(
                team=types.SimpleNamespace(owner_id=1001, members=list(team_members))
            )

        bot_inst.application_info = _fake_app_info  # type: ignore[method-assign]

        # 首次查詢：2002 為有效管理員
        self.assertTrue(await bot_inst.is_bot_owner(2002))
        # 模擬 2002 被移出 Discord Developer Team，且快取超過 TTL
        team_members.pop()
        bot_inst._owner_ids_fetched_at = _time.monotonic() - 20.0
        self.assertFalse(await bot_inst.is_bot_owner(2002))
        self.assertTrue(await bot_inst.is_bot_owner(1001))

    async def test_ddp_unsubscribe_bumps_generation_when_only_pending_retry_remains(self) -> None:
        """即使 _sub_retry_attempts 已被清除，只要 _pending_retry_counts 仍有舊重試任務，取消訂閱仍必須遞增 generation 令其失效。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()

        sent_subs: list[tuple[object, object]] = []

        async def _fake_send(payload: dict) -> None:
            if payload.get("msg") == "sub":
                sent_subs.append((payload.get("name"), payload.get("params")))

        watcher._send_json = _fake_send  # type: ignore[method-assign]

        watcher._desired_subs["company:c_narrow"] = ("companyDetail", ["c_narrow"])
        retry_task = watcher._schedule_sub_retry("company:c_narrow", delay=0.05)
        await asyncio.sleep(0.01)

        # 模擬 _active_subs / _sub_retry_attempts 皆已被清除，僅剩 _pending_retry_counts 存在
        watcher._active_subs.pop("company:c_narrow", None)
        watcher._sub_retry_attempts.pop("company:c_narrow", None)
        watcher._failed_subs.pop("company:c_narrow", None)
        watcher._ready_keys.discard("company:c_narrow")
        watcher._sub_sent_at.pop("company:c_narrow", None)

        await watcher.sync_subscriptions(company_ids=set(), order_watches={}, watch_foundations=False)

        # 在舊重試醒來前重新放回 _desired_subs：舊重試必須因 generation 已遞增而中止，不得補送 sub
        watcher._desired_subs["company:c_narrow"] = ("companyDetail", ["c_narrow"])
        await asyncio.wait_for(retry_task, timeout=2.0)
        self.assertNotIn(("companyDetail", ["c_narrow"]), sent_subs)

    async def test_is_bot_owner_fails_closed_after_max_stale_and_keeps_env_owner(self) -> None:
        """Discord API 連續失敗超過 max_stale 寬限期時，過期 Team 管理員必須失效，但環境變數 BOT_OWNER_ID 仍有效。"""
        import os
        import time as _time

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._owner_ids = None
        bot_inst._owner_ids_fetched_at = 0.0
        bot_inst._owner_ids_next_retry_at = 0.0
        bot_inst._owner_refresh_lock = None
        bot_inst.blacklisted_user_ids = {2002}
        bot_inst.OWNER_CACHE_TTL_SEC = 10.0
        bot_inst.OWNER_CACHE_MAX_STALE_SEC = 30.0

        should_fail = {"flag": False}

        async def _fake_app_info():
            if should_fail["flag"]:
                raise RuntimeError("Discord API outage")
            return types.SimpleNamespace(
                team=types.SimpleNamespace(
                    owner_id=1001,
                    members=[types.SimpleNamespace(id=2002, membership_state="accepted", role="admin")],
                )
            )

        bot_inst.application_info = _fake_app_info  # type: ignore[method-assign]
        old_env = os.environ.get("BOT_OWNER_ID")
        os.environ["BOT_OWNER_ID"] = "9009"
        try:
            self.assertTrue(await bot_inst.is_bot_owner(2002))
            self.assertFalse(bot_inst.is_blacklisted(2002))

            # 超過 TTL 但在 max_stale 內：API 失敗仍暫時保留寬限
            should_fail["flag"] = True
            bot_inst._owner_ids_fetched_at = _time.monotonic() - 15.0
            bot_inst._owner_ids_next_retry_at = 0.0
            self.assertTrue(await bot_inst.is_bot_owner(2002))

            # 超過 max_stale 寬限期仍失敗：fail-closed 撤銷過期 Team 管理員，且環境變數擁有者仍有效
            bot_inst._owner_ids_fetched_at = _time.monotonic() - 40.0
            bot_inst._owner_ids_next_retry_at = 0.0
            self.assertFalse(await bot_inst.is_bot_owner(2002))
            self.assertTrue(bot_inst.is_blacklisted(2002))
            self.assertTrue(await bot_inst.is_bot_owner(9009))
            self.assertFalse(bot_inst.is_blacklisted(9009))
        finally:
            if old_env is None:
                os.environ.pop("BOT_OWNER_ID", None)
            else:
                os.environ["BOT_OWNER_ID"] = old_env

    async def test_is_bot_owner_coalesces_concurrent_refreshes_with_lock(self) -> None:
        """快取過期時多個併發 is_bot_owner() 呼叫必須由鎖合併為單一次 application_info() 請求。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._owner_ids = None
        bot_inst._owner_ids_fetched_at = 0.0
        bot_inst._owner_ids_next_retry_at = 0.0
        bot_inst._owner_refresh_lock = None
        bot_inst.OWNER_CACHE_TTL_SEC = 600.0

        calls = {"n": 0}

        async def _slow_app_info():
            calls["n"] += 1
            await asyncio.sleep(0.04)
            return types.SimpleNamespace(owner=types.SimpleNamespace(id=3003), team=None)

        bot_inst.application_info = _slow_app_info  # type: ignore[method-assign]
        results = await asyncio.gather(*(bot_inst.is_bot_owner(3003) for _ in range(5)))
        self.assertEqual(results, [True] * 5)
        self.assertEqual(calls["n"], 1)

    def test_storage_connect_closes_connection_without_resource_warning(self) -> None:
        """SubscriptionStore._connect() 離開 with 區塊後必須確實關閉 SQLite 連線，不觸發 ResourceWarning。"""
        import gc
        import warnings

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            self.store.set_meta("close_check", "ok")
            self.assertEqual(self.store.get_meta("close_check"), "ok")
            gc.collect()
        res_warnings = [w for w in caught if issubclass(w.category, ResourceWarning)]
        self.assertEqual(res_warnings, [])

    async def test_is_bot_owner_enforces_backoff_on_initial_and_post_stale_outages(self) -> None:
        """Discord API 持續故障時，不論首次失敗併發或超過 max_stale 清空快取後，皆必須遵守退避間隔不反覆呼叫。"""
        import time as _time

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._owner_ids = None
        bot_inst._owner_ids_fetched_at = 0.0
        bot_inst._owner_ids_next_retry_at = 0.0
        bot_inst._owner_refresh_lock = None
        bot_inst.OWNER_CACHE_TTL_SEC = 60.0
        bot_inst.OWNER_CACHE_MAX_STALE_SEC = 120.0
        bot_inst.OWNER_CACHE_RETRY_BACKOFF_SEC = 30.0

        calls = {"n": 0}

        async def _always_fail():
            calls["n"] += 1
            await asyncio.sleep(0.02)
            raise RuntimeError("Discord API down")

        bot_inst.application_info = _always_fail  # type: ignore[method-assign]

        # 1) 首次無快取且 5 個併發請求同時抵達：鎖合併 + 設定退避，只應呼叫 1 次 API
        res1 = await asyncio.gather(*(bot_inst.is_bot_owner(4004) for _ in range(5)))
        self.assertEqual(res1, [False] * 5)
        self.assertEqual(calls["n"], 1)

        # 2) 退避期間再次呼叫：不得重複呼叫 API
        self.assertFalse(await bot_inst.is_bot_owner(4004))
        self.assertEqual(calls["n"], 1)

        # 3) force_refresh=True 可明確略過退避並重新嘗試
        self.assertFalse(await bot_inst.is_bot_owner(4004, force_refresh=True))
        self.assertEqual(calls["n"], 2)

        # 4) 舊快取超過 max_stale 後刷新失敗：應清空 _owner_ids（fail-closed）且保留退避不重複打 API
        bot_inst._owner_ids = {4004}
        bot_inst._owner_ids_fetched_at = _time.monotonic() - 200.0
        bot_inst._owner_ids_next_retry_at = 0.0
        res2 = await asyncio.gather(*(bot_inst.is_bot_owner(4004) for _ in range(4)))
        self.assertEqual(res2, [False] * 4)
        self.assertIsNone(bot_inst._owner_ids)
        self.assertEqual(calls["n"], 3)
        self.assertFalse(await bot_inst.is_bot_owner(4004))
        self.assertEqual(calls["n"], 3)

    async def test_ddp_concurrent_sync_subscriptions_serializes_desired_update_and_unsub(self) -> None:
        """兩次並發 sync_subscriptions 交錯執行時，_desired_subs 更新與舊訂閱 unsub 必須在鎖內序列化。"""
        watcher = DDPRealtimeWatcher()
        watcher._connected = True
        watcher._running = True
        watcher._ws = object()

        unsub_entered = asyncio.Event()
        allow_unsub_finish = asyncio.Event()
        events: list[tuple[str, object]] = []

        async def _fake_send(payload: dict) -> None:
            msg_type = str(payload.get("msg") or "")
            if msg_type == "unsub":
                events.append(("unsub_start", payload.get("id")))
                unsub_entered.set()
                await allow_unsub_finish.wait()
                events.append(("unsub_end", payload.get("id")))
            elif msg_type == "sub":
                events.append(("sub", payload.get("params")))

        watcher._send_json = _fake_send  # type: ignore[method-assign]

        # 初始狀態：已訂閱 comp_old
        watcher._desired_subs["company:comp_old"] = ("companyDetail", ["comp_old"])
        watcher._active_subs["company:comp_old"] = "sid_old"
        watcher._id_to_key["sid_old"] = "company:comp_old"

        # 同步 A：移除 comp_old（會在 unsub 時暫停於 _sub_sync_lock 內）
        task_a = asyncio.create_task(
            watcher.sync_subscriptions(company_ids=set(), order_watches={}, watch_foundations=False)
        )
        await asyncio.wait_for(unsub_entered.wait(), timeout=2.0)

        # 同步 B：重新要求 comp_old + 新增 comp_new；在 A 釋放鎖前不得提早改寫 _desired_subs
        task_b = asyncio.create_task(
            watcher.sync_subscriptions(
                company_ids={"comp_old", "comp_new"}, order_watches={}, watch_foundations=False
            )
        )
        await asyncio.sleep(0.02)
        self.assertNotIn("company:comp_new", watcher._desired_subs)

        allow_unsub_finish.set()
        await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=2.0)

        # 最終狀態必須完整保留 comp_old 與 comp_new，且舊 unsub 先完成才送出新 sub
        self.assertIn("company:comp_old", watcher._desired_subs)
        self.assertIn("company:comp_new", watcher._desired_subs)
        self.assertIn("company:comp_old", watcher._active_subs)
        self.assertIn("company:comp_new", watcher._active_subs)
        unsub_end_idx = events.index(("unsub_end", "sid_old"))
        sub_old_idx = events.index(("sub", ["comp_old"]))
        self.assertLess(unsub_end_idx, sub_old_idx)

    def test_deploy_workflow_enforces_main_branch_guard(self) -> None:
        """deploy.yml 必須限制僅允許 refs/heads/main 觸發正式部署，防止非主分支手動部署。"""
        deploy_path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "deploy.yml"
        content = deploy_path.read_text(encoding="utf-8")
        self.assertIn("verify-branch:", content)
        self.assertIn("github.ref != 'refs/heads/main'", content)
        self.assertIn("github.ref == 'refs/heads/main'", content)
        self.assertIn("needs: [verify-branch, test]", content)

    async def test_ddp_batch_sync_watchdog_alerts_on_timeout_and_notifies_recovery(self) -> None:
        """BATCH_SYNCING 長時間未達 synced 時應主動發出逾時警報，節流重複告警，並於同步完成後發送恢復通知。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._last_ddp_sync_stalled_notice_ts = 0.0
        bot_inst.get_system_notify_config = lambda: (100, 200)  # type: ignore[method-assign]

        sent_titles: list[str] = []

        async def _fake_notice(embed) -> bool:
            sent_titles.append(str(getattr(embed, "title", "")))
            return True

        bot_inst._send_system_status_notice = _fake_notice  # type: ignore[method-assign]

        # 36 條訂閱 -> 門檻為 max(300, ceil(36/18)*60 + 180) = 300s
        bot_inst.realtime = types.SimpleNamespace(
            is_connected=True,
            desired_sub_count=36,
            ready_sub_count=18,
            failed_sub_count=0,
            resub_state="syncing",
            is_subscriptions_synced=False,
        )

        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=1000.0, now_wall=5000.0), "pending")
        self.assertEqual(sent_titles, [])

        # 仍在 300s 寬限內不告警
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=1299.0, now_wall=5299.0), "pending")
        self.assertEqual(sent_titles, [])

        # 超過 300s -> 觸發超時告警
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=1301.0, now_wall=5301.0), "stalled_alerted")
        self.assertEqual(len(sent_titles), 1)
        self.assertIn("超時", sent_titles[0])

        # 600s 內重複檢查應節流不洗版
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=1400.0, now_wall=5400.0), "stalled_throttled")
        self.assertEqual(len(sent_titles), 1)

        # 後續完整同步就緒 -> 觸發恢復通知並重設狀態
        bot_inst.realtime.ready_sub_count = 36
        bot_inst.realtime.resub_state = "synced"
        bot_inst.realtime.is_subscriptions_synced = True
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=1450.0, now_wall=5450.0), "recovered")
        self.assertEqual(len(sent_titles), 2)
        self.assertIn("已完成同步", sent_titles[1])
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(bot_inst._ddp_sync_pending_since_mono, 0.0)


    async def test_ddp_batch_sync_watchdog_ignores_partial_failure_and_idle(self) -> None:
        """partial_failure 與 idle 狀態不得觸發批次同步超時警報，且應重設同步計時避免重複告警。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._ddp_sync_pending_since_mono = 1000.0
        bot_inst._ddp_sync_stalled_alerted = True
        bot_inst._last_ddp_sync_stalled_notice_ts = 5000.0
        bot_inst.get_system_notify_config = lambda: (100, 200)  # type: ignore[method-assign]

        sent_titles: list[str] = []

        async def _fake_notice(embed) -> bool:
            sent_titles.append(str(getattr(embed, "title", "")))
            return True

        bot_inst._send_system_status_notice = _fake_notice  # type: ignore[method-assign]

        # partial_failure：已有專屬失敗警報，watchdog 不應再發逾時警報
        bot_inst.realtime = types.SimpleNamespace(
            is_connected=True,
            desired_sub_count=36,
            ready_sub_count=34,
            failed_sub_count=2,
            resub_state="partial_failure",
            is_subscriptions_synced=False,
        )
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=1600.0, now_wall=6000.0),
            "ignored:partial_failure",
        )
        self.assertEqual(bot_inst._ddp_sync_pending_since_mono, 0.0)
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(sent_titles, [])

        # idle：非同步中狀態不應計時或告警
        bot_inst.realtime.resub_state = "idle"
        bot_inst.realtime.failed_sub_count = 0
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=1700.0, now_wall=6100.0),
            "ignored:idle",
        )
        self.assertEqual(sent_titles, [])

        # degraded：仍屬持續追蹤狀態，逾時後應告警
        bot_inst.realtime.resub_state = "degraded"
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=2000.0, now_wall=7000.0), "pending")
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=2301.0, now_wall=7301.0), "stalled_alerted")
        self.assertEqual(len(sent_titles), 1)
        self.assertIn("超時", sent_titles[0])

    async def test_ddp_batch_sync_watchdog_notify_disabled_and_send_failure_retry(self) -> None:
        """系統通知關閉時僅節流寫日誌；通知開啟但發送失敗時不寫節流時間戳並於下次重試（含恢復通知）。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._last_ddp_sync_stalled_notice_ts = 0.0
        bot_inst.realtime = types.SimpleNamespace(
            is_connected=True,
            desired_sub_count=20,
            ready_sub_count=18,
            failed_sub_count=0,
            resub_state="syncing",
            is_subscriptions_synced=False,
        )

        # 1. 系統通知關閉：超時僅記錄日誌並節流，不標記已發送 Discord 警報
        bot_inst.get_system_notify_config = lambda: None  # type: ignore[method-assign]
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=100.0, now_wall=1000.0), "pending")
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=401.0, now_wall=1301.0), "stalled_logged")
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=450.0, now_wall=1350.0), "stalled_throttled")

        # 2. 系統通知開啟但發送失敗：不節流、不標記已告警，下次排程立即重試成功
        bot_inst._last_ddp_sync_stalled_notice_ts = 0.0
        bot_inst.get_system_notify_config = lambda: (100, 200)  # type: ignore[method-assign]
        send_outcomes = iter([False, True, False, True])
        sent_titles: list[str] = []

        async def _flaky_notice(embed) -> bool:
            ok = next(send_outcomes)
            if ok:
                sent_titles.append(str(getattr(embed, "title", "")))
            return ok

        bot_inst._send_system_status_notice = _flaky_notice  # type: ignore[method-assign]

        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=460.0, now_wall=2000.0),
            "stalled_notify_failed",
        )
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(bot_inst._last_ddp_sync_stalled_notice_ts, 0.0)

        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=490.0, now_wall=2030.0),
            "stalled_alerted",
        )
        self.assertTrue(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(len(sent_titles), 1)

        # 3. 同步恢復時若恢復通知發送失敗，應保留狀態待下輪重試直到送出
        bot_inst.realtime.ready_sub_count = 20
        bot_inst.realtime.resub_state = "synced"
        bot_inst.realtime.is_subscriptions_synced = True
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=520.0, now_wall=2060.0),
            "recovery_notify_failed",
        )
        self.assertTrue(bot_inst._ddp_sync_stalled_alerted)

        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=550.0, now_wall=2090.0),
            "recovered",
        )
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(len(sent_titles), 2)
        self.assertIn("已完成同步", sent_titles[1])


    async def test_ddp_batch_sync_watchdog_uses_real_system_status_notice_return_value(self) -> None:
        """透過真實 _send_system_status_notice 驗證成功回傳 True、無效頻道／發送異常回傳 False，避免誤判洗版。"""

        class _MessageableChannel(bot_mod.discord.abc.Messageable):
            def __init__(self, should_fail: bool = False) -> None:
                self.should_fail = should_fail
                self.sent_embeds: list[object] = []

            async def _get_channel(self):
                return self

            async def send(self, content=None, *, embed=None, allowed_mentions=None):
                if self.should_fail:
                    raise RuntimeError("discord transient error")
                self.sent_embeds.append(embed)
                return None

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._last_ddp_sync_stalled_notice_ts = 0.0
        bot_inst.get_system_notify_config = lambda: {"channel_id": 100, "user_id": 200}  # type: ignore[method-assign]
        bot_inst.realtime = types.SimpleNamespace(
            is_connected=True,
            desired_sub_count=36,
            ready_sub_count=18,
            failed_sub_count=0,
            resub_state="syncing",
            is_subscriptions_synced=False,
        )

        # 1. 非 Messageable 頻道 -> 真實 _send_system_status_notice 回傳 False
        bot_inst.get_channel = lambda cid: object()  # type: ignore[method-assign]
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=100.0, now_wall=1000.0), "pending")
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=401.0, now_wall=1301.0),
            "stalled_notify_failed",
        )
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)

        # 2. Messageable 頻道發送拋錯 -> 回傳 False，不寫節流時間戳
        ch = _MessageableChannel(should_fail=True)
        bot_inst.get_channel = lambda cid: ch  # type: ignore[method-assign]
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=430.0, now_wall=1330.0),
            "stalled_notify_failed",
        )
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(bot_inst._last_ddp_sync_stalled_notice_ts, 0.0)

        # 3. 發送成功 -> 回傳 True，正確進入 alerted 與 600s 節流（不會洗版）
        ch.should_fail = False
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=460.0, now_wall=1360.0),
            "stalled_alerted",
        )
        self.assertTrue(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(len(ch.sent_embeds), 1)
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=490.0, now_wall=1390.0),
            "stalled_throttled",
        )
        self.assertEqual(len(ch.sent_embeds), 1)

        # 4. 同步恢復並成功發送恢復通知 -> 清除狀態且不再重複發送
        bot_inst.realtime.ready_sub_count = 36
        bot_inst.realtime.resub_state = "synced"
        bot_inst.realtime.is_subscriptions_synced = True
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=520.0, now_wall=1420.0),
            "recovered",
        )
        self.assertFalse(bot_inst._ddp_sync_stalled_alerted)
        self.assertEqual(len(ch.sent_embeds), 2)
        self.assertEqual(
            await bot_inst._check_ddp_sync_watchdog(now_mono=550.0, now_wall=1450.0),
            "synced",
        )
        self.assertEqual(len(ch.sent_embeds), 2)


    async def test_ddp_watchdog_separates_log_and_discord_throttle_and_runs_independent_loop(self) -> None:
        """關閉通知期間的日誌節流不得阻擋重新開啟通知後的首次告警，且 watchdog 須為獨立固定 30 秒任務。"""

        class _OkChannel(bot_mod.discord.abc.Messageable):
            def __init__(self) -> None:
                self.sent_embeds: list[object] = []

            async def _get_channel(self):
                return self

            async def send(self, content=None, *, embed=None, allowed_mentions=None):
                self.sent_embeds.append(embed)
                return None

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._last_ddp_sync_stalled_notice_ts = 0.0
        bot_inst._last_ddp_sync_stalled_log_ts = 0.0
        bot_inst.realtime = types.SimpleNamespace(
            is_connected=True,
            desired_sub_count=36,
            ready_sub_count=18,
            failed_sub_count=0,
            resub_state="syncing",
            is_subscriptions_synced=False,
        )

        # 1. 通知關閉時：逾時先寫日誌並節流日誌，但不寫入 Discord 通知節流時間戳
        bot_inst.get_system_notify_config = lambda: None  # type: ignore[method-assign]
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=100.0, now_wall=1000.0), "pending")
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=401.0, now_wall=1301.0), "stalled_logged")
        self.assertEqual(bot_inst._last_ddp_sync_stalled_notice_ts, 0.0)
        self.assertEqual(bot_inst._last_ddp_sync_stalled_log_ts, 1301.0)
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=430.0, now_wall=1330.0), "stalled_throttled")

        # 2. 管理員於 10 分鐘內開啟通知（不重設時間戳）：應立即送出首次 Discord 告警
        ch = _OkChannel()
        bot_inst.get_system_notify_config = lambda: {"channel_id": 100, "user_id": 200}  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: ch  # type: ignore[method-assign]
        self.assertEqual(await bot_inst._check_ddp_sync_watchdog(now_mono=460.0, now_wall=1360.0), "stalled_alerted")
        self.assertEqual(len(ch.sent_embeds), 1)
        self.assertEqual(bot_inst._last_ddp_sync_stalled_notice_ts, 1360.0)

        # 3. 驗證 ddp_sync_watchdog_loop 為獨立固定 30 秒週期任務，不受 scheduled_push_loop 週期調整影響
        self.assertEqual(bot_mod.ACGNStockBot.ddp_sync_watchdog_loop.seconds, 30)
        self.assertIsNot(bot_mod.ACGNStockBot.ddp_sync_watchdog_loop, bot_mod.ACGNStockBot.scheduled_push_loop)


    async def test_retry_pending_deliveries_offloads_sqlite_without_blocking_event_loop(self) -> None:
        """背景補發執行同步 SQLite 查詢時應透過 _run_db 移至背景執行緒，不阻塞主 asyncio 事件迴圈。"""
        import threading
        import time

        main_tid = threading.get_ident()
        db_tids: list[int] = []

        class _SlowStore:
            def recover_expired_sending_deliveries(self):
                db_tids.append(threading.get_ident())
                time.sleep(0.12)
                return 0

            def expire_stale_pending_deliveries(self, *, max_age_sec: float):
                db_tids.append(threading.get_ident())
                return 0

            def list_due_pending_deliveries(self, *, max_age_sec: float, limit: int):
                db_tids.append(threading.get_ident())
                return []

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = _SlowStore()
        bot_inst._last_delivery_prune_ts = time.time()
        bot_inst._in_flight_events = set()

        ticks = 0
        stop_ticker = False

        async def _ticker() -> None:
            nonlocal ticks
            while not stop_ticker:
                ticks += 1
                await asyncio.sleep(0.01)

        ticker_task = asyncio.create_task(_ticker())
        try:
            await bot_inst._retry_pending_deliveries()
        finally:
            stop_ticker = True
            await ticker_task

        self.assertGreaterEqual(len(db_tids), 3)
        self.assertTrue(all(tid != main_tid for tid in db_tids))
        self.assertGreaterEqual(ticks, 3)


    async def test_realtime_callbacks_and_schedulers_offload_sqlite_calls(self) -> None:
        """背景排程與即時 DDP 回呼均不得直接同步呼叫 self.store.*，且即時回呼 SQLite 查詢不得阻塞事件迴圈。"""
        import ast
        import threading
        import time

        # 1. 靜態 AST + Call-Graph 檢查：合併掃描 bot.py + acgnbot/**/*.py 所有直接或間接觸碰 SQLite 的同步函式，
        #    確認沒有任何 async def 直接呼叫它們（必須經 _run_db / to_thread）、禁止對 _connect 使用 _run_db / to_thread，
        #    且不存在未列入白名單的未解析內部／動態呼叫（fail-closed）
        root_dir = Path(__file__).resolve().parent.parent
        scan_result = _analyze_sqlite_offload(_collect_bot_and_acgnbot_sources(root_dir))
        unexpected_unresolved = scan_result.unexpected_unresolved_calls()
        self.assertEqual(
            scan_result.bad_connect_offload,
            [],
            f"禁止對 store._connect 使用 _run_db / to_thread（含檔名與行號）: {scan_result.bad_connect_offload}",
        )
        self.assertEqual(
            scan_result.direct_hits,
            [],
            f"發現 async 函式直接同步呼叫 SQLite（含檔名、函式名、行號與目標）: {scan_result.direct_hits}",
        )
        self.assertEqual(
            unexpected_unresolved,
            [],
            f"發現未列入白名單的未解析內部／動態呼叫（可能繞過 SQLite 護欄）: {unexpected_unresolved}",
        )

        # 2. 執行期驗證：即時成交通知 _on_realtime_trade_added 的 SQLite 查詢於背景執行緒執行且不阻塞事件迴圈
        main_tid = threading.get_ident()
        db_tids: list[int] = []

        class _SlowTradeStore:
            def get_meta(self, key: str):
                return None

            def set_meta(self, key: str, value: str):
                return None

            def list_all_trade_alerts(self):
                db_tids.append(threading.get_ident())
                time.sleep(0.12)
                return []

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = _SlowTradeStore()
        bot_inst.blacklisted_user_ids = set()
        bot_inst._in_flight_events = set()

        ticks = 0
        stop_ticker = False

        async def _ticker() -> None:
            nonlocal ticks
            while not stop_ticker:
                ticks += 1
                await asyncio.sleep(0.01)

        ticker_task = asyncio.create_task(_ticker())
        try:
            await bot_inst._on_realtime_trade_added(
                {"_id": "log_trade_1", "companyId": "comp_1", "data": {"price": 100, "amount": 5}}
            )
        finally:
            stop_ticker = True
            await ticker_task

        self.assertEqual(len(db_tids), 1)
        self.assertNotEqual(db_tids[0], main_tid)
        self.assertGreaterEqual(ticks, 3)


    async def test_persist_tracked_foundation_concurrent_threads_do_not_overwrite(self) -> None:
        """多執行緒並發持久化不同新創紀錄時，_meta_json_lock 必須確保 read-modify-write 不互相覆蓋。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_found.db")
            store = SubscriptionStore(db_path)
            bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            bot_inst.store = store
            bot_inst._meta_json_lock = threading.Lock()

            foundations = [
                {"_id": f"fid_{i}", "companyName": f"公司{i}", "founder": f"u_{i}", "end_ts": 1_800_000_000 + i}
                for i in range(10)
            ]
            results = await asyncio.gather(
                *(bot_inst._run_db(bot_inst._persist_tracked_foundation, f) for f in foundations)
            )
            self.assertEqual(len(results), 10)
            saved = bot_inst._load_tracked_foundations()
            self.assertEqual(set(saved.keys()), {f"fid_{i}" for i in range(10)})


    async def test_tracked_foundations_concurrent_add_remove_and_prune_do_not_overwrite(self) -> None:
        """新增、單筆刪除與過期清理共用 _meta_json_lock 原子操作，多執行緒交錯時不得遺失有效紀錄。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SubscriptionStore(os.path.join(tmpdir, "test_found_ops.db"))
            bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            bot_inst.store = store
            bot_inst._meta_json_lock = threading.Lock()

            now = 1_800_100_000.0
            bot_inst._save_tracked_foundations(
                {
                    "exp_1": {"_id": "exp_1", "end_ts": int(now - 90000)},
                    "exp_2": {"_id": "exp_2", "end_ts": int(now - 95000)},
                    "rm_1": {"_id": "rm_1", "end_ts": int(now + 3600)},
                    "rm_2": {"_id": "rm_2", "end_ts": int(now + 3600)},
                }
            )

            add_tasks = [
                bot_inst._run_db(
                    bot_inst._persist_tracked_foundation,
                    {"_id": f"new_{i}", "companyName": f"新創{i}", "founder": f"u_{i}", "end_ts": int(now + 7200 + i)},
                )
                for i in range(6)
            ]
            rm_tasks = [
                bot_inst._run_db(bot_inst._remove_tracked_foundation, "rm_1"),
                bot_inst._run_db(bot_inst._remove_tracked_foundation, "rm_2"),
            ]
            prune_task = bot_inst._run_db(bot_inst._prune_expired_tracked_foundations, now)

            await asyncio.gather(*add_tasks, *rm_tasks, prune_task)
            final_tracked = bot_inst._load_tracked_foundations()
            self.assertEqual(set(final_tracked.keys()), {f"new_{i}" for i in range(6)})

    async def test_catchup_market_begins_concurrent_merge_and_status_disk_stats_split(self) -> None:
        """多事件並發 _merge_market_begins 不得互覆蓋，且博物館磁碟掃描應與記憶體統計分離。"""
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SubscriptionStore(os.path.join(tmpdir, "test_market.db"))
            bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            bot_inst.store = store
            bot_inst._meta_json_lock = threading.Lock()

            updates = [
                {"stock_price": 1_800_000_100},
                {"high_price_release": 1_800_000_200},
                {"low_volume_release": 1_800_000_300},
                {"stock_price": 1_800_000_400},
            ]
            await asyncio.gather(*(bot_inst._run_db(bot_inst._merge_market_begins, u) for u in updates))
            saved = bot_inst._load_market_begins()
            self.assertEqual(saved["high_price_release"], 1_800_000_200)
            self.assertEqual(saved["low_volume_release"], 1_800_000_300)
            self.assertEqual(saved["stock_price"], 1_800_000_400)

            # 亂序延遲到達的較舊時間戳不得倒退覆蓋已推進的水位
            await bot_inst._run_db(bot_inst._merge_market_begins, {"stock_price": 1_800_000_100})
            self.assertEqual(bot_inst._load_market_begins()["stock_price"], 1_800_000_400)

            # /status 的資料庫大小應於背景執行緒的 get_status_db_counts 內一併回傳（無額外連線與有額外連線皆驗證）
            solo_counts = await bot_inst._run_db(store.get_status_db_counts)
            self.assertGreater(solo_counts["db_size_bytes"], 0)
            self.assertEqual(
                solo_counts["db_total_size_bytes"],
                solo_counts["db_size_bytes"]
                + solo_counts["db_wal_size_bytes"]
                + solo_counts["db_shm_size_bytes"],
            )

            import sqlite3 as _sqlite3
            hold_conn = _sqlite3.connect(store.db_path)
            try:
                hold_conn.execute("PRAGMA journal_mode=WAL;")
                hold_conn.execute("SELECT 1 FROM bot_meta LIMIT 1;").fetchall()
                store.set_meta("wal_probe", "1")
                status_counts = await bot_inst._run_db(store.get_status_db_counts)
                wal_path = Path(f"{store.db_path}-wal")
                shm_path = Path(f"{store.db_path}-shm")
                self.assertTrue(wal_path.exists())
                self.assertTrue(shm_path.exists())
                expected_wal = wal_path.stat().st_size
                expected_shm = shm_path.stat().st_size
                self.assertGreater(status_counts["db_size_bytes"], 0)
                self.assertGreater(expected_wal, 0)
                self.assertGreater(expected_shm, 0)
                self.assertEqual(status_counts["db_wal_size_bytes"], expected_wal)
                self.assertEqual(status_counts["db_shm_size_bytes"], expected_shm)
                self.assertEqual(
                    status_counts["db_total_size_bytes"],
                    status_counts["db_size_bytes"]
                    + status_counts["db_wal_size_bytes"]
                    + status_counts["db_shm_size_bytes"],
                )
            finally:
                hold_conn.close()

            cache_dir = Path(tmpdir) / "museum_cache"
            (cache_dir / "companies").mkdir(parents=True, exist_ok=True)
            (cache_dir / "companies" / "round100.json.gz").write_bytes(b"abc123")
            api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
            api.museum_cache_dir = cache_dir
            disk_stats = await bot_inst._run_db(api.get_museum_disk_cache_stats)
            self.assertEqual(disk_stats["disk_files"], 1)
            self.assertEqual(disk_stats["disk_company_rounds"], 1)
            self.assertEqual(disk_stats["disk_size_bytes"], 6)


    async def test_company_catalog_skips_unchanged_persist_and_logs_utc8(self) -> None:
        """公司選單無變動時應略過重複寫入與 INFO 洗版，且日誌格式器應固定輸出 UTC+8。"""
        import logging as _logging
        from datetime import datetime as _dt, timezone as _tz

        fmt = bot_mod._UTC8LogFormatter("%(asctime)s %(message)s", "%m/%d %H:%M:%S")
        rec = _logging.LogRecord("acgn-stock-bot", _logging.INFO, __file__, 1, "ping", (), None)
        rec.created = _dt(2026, 12, 12, 15, 50, 42, tzinfo=_tz.utc).timestamp()
        self.assertEqual(fmt.format(rec), "12/12 23:50:42 ping")

        with tempfile.TemporaryDirectory() as tmpdir:
            store = SubscriptionStore(os.path.join(tmpdir, "catalog.db"))
            bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            bot_inst.store = store
            bot_inst.company_catalog = []

            sample = [
                {
                    "_id": "comp_1",
                    "companyName": "測試公司",
                    "lastPrice": 100,
                    "listPrice": 100,
                    "totalValue": 50000,
                    "tags": ["ACG"],
                    "pictureSmall": "",
                }
            ]

            class _FakeAPI:
                async def search_companies(self, *, offset: int = 0, **kwargs):
                    return [dict(c) for c in sample] if offset == 0 else []

            bot_inst.api = _FakeAPI()
            save_calls = {"n": 0}
            orig_save = bot_inst._save_json_meta

            def _counting_save(key: str, payload):
                save_calls["n"] += 1
                return orig_save(key, payload)

            bot_inst._save_json_meta = _counting_save  # type: ignore[method-assign]

            # 首次刷新應寫入 SQLite
            cnt1 = await bot_inst._refresh_company_catalog_once()
            self.assertEqual(cnt1, 1)
            self.assertEqual(save_calls["n"], 1)

            # 內容完全相同時第二次刷新應略過寫入
            cnt2 = await bot_inst._refresh_company_catalog_once()
            self.assertEqual(cnt2, 1)
            self.assertEqual(save_calls["n"], 1)

            # 股價變動後第三次刷新：模擬 SQLite 暫時寫入失敗，記憶體更新但持久化不得標記完成
            sample[0]["lastPrice"] = 120
            orig_set_meta = store.set_meta
            fail_once = {"fail": True}

            def _flaky_set_meta(k: str, v: str) -> None:
                if fail_once["fail"]:
                    fail_once["fail"] = False
                    raise RuntimeError("sqlite busy")
                orig_set_meta(k, v)

            store.set_meta = _flaky_set_meta  # type: ignore[method-assign]
            cnt3 = await bot_inst._refresh_company_catalog_once()
            self.assertEqual(cnt3, 1)
            self.assertEqual(bot_inst.company_catalog[0]["lastPrice"], 120)
            self.assertEqual(save_calls["n"], 2)

            # 第四次刷新資料未再變動，但因前次持久化失敗必須自動重試寫入並成功落地
            cnt4 = await bot_inst._refresh_company_catalog_once()
            self.assertEqual(cnt4, 1)
            self.assertEqual(save_calls["n"], 3)
            persisted_json = json.loads(store.get_meta("cache_company_catalog") or "[]")
            self.assertEqual(persisted_json[0]["lastPrice"], 120)

            # 第五次刷新資料仍相同且已成功持久化，應略過重複寫入
            cnt5 = await bot_inst._refresh_company_catalog_once()
            self.assertEqual(cnt5, 1)
            self.assertEqual(save_calls["n"], 3)

    async def test_ddp_subscribe_acquires_before_connect_and_retries_once_on_close(self) -> None:
        """_ddp_subscribe 應先取得限流配額再建連線，並於遭遇 ConnectionClosed 時重試一次（不重試 nosub）。"""
        from unittest.mock import patch
        from websockets.exceptions import ConnectionClosedOK
        import ddp_client as ddp_mod

        client = ddp_mod.ACGNStockClient(timeout=5.0)
        client._ddp_retry_delay = 0.0

        events: list[str] = []

        class _FakeLimiter:
            async def acquire(self) -> None:
                events.append("acquire")

        client._sub_rate_limiter = _FakeLimiter()  # type: ignore[assignment]

        # 情境 1：第 1 次連線收到部分資料後斷線，第 2 次重試成功且不得殘留舊資料
        attempt_idx = {"n": 0}

        class _FlakyWS:
            def __init__(self, idx: int) -> None:
                self.idx = idx
                self.sub_id: str | None = None
                self.step = 0

            async def __aenter__(self):
                events.append(f"connect:{self.idx}")
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, payload: str) -> None:
                data = json.loads(payload)
                if data.get("msg") == "sub":
                    self.sub_id = data["id"]

            async def recv(self) -> str:
                self.step += 1
                if self.step == 1:
                    return json.dumps({"msg": "connected", "session": f"s{self.idx}"})
                if self.idx == 1:
                    if self.step == 2:
                        return json.dumps(
                            {"msg": "added", "collection": "rankUserWealth", "id": "stale_1", "fields": {"money": 1}}
                        )
                    raise ConnectionClosedOK(None, None)
                if self.step == 2:
                    return json.dumps(
                        {"msg": "added", "collection": "rankUserWealth", "id": "fresh_1", "fields": {"money": 999}}
                    )
                return json.dumps({"msg": "ready", "subs": [self.sub_id]})

        def _fake_connect(*args, **kwargs):
            attempt_idx["n"] += 1
            return _FlakyWS(attempt_idx["n"])

        with patch.object(ddp_mod.websockets, "connect", side_effect=_fake_connect):
            res = await client._ddp_subscribe("rankUserWealth", ["season1"], {"rankUserWealth"})

        self.assertEqual(events, ["acquire", "connect:1", "acquire", "connect:2"])
        self.assertEqual(res["rankUserWealth"], [{"_id": "fresh_1", "money": 999}])

        # 情境 2：連續兩次 ConnectionClosed 應拋出例外且最多嘗試 2 次
        events.clear()
        fail_attempts = {"n": 0}

        class _AlwaysCloseWS:
            async def __aenter__(self):
                events.append("connect")
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, payload: str) -> None:
                return None

            async def recv(self) -> str:
                raise ConnectionClosedOK(None, None)

        def _always_close(*args, **kwargs):
            fail_attempts["n"] += 1
            return _AlwaysCloseWS()

        with patch.object(ddp_mod.websockets, "connect", side_effect=_always_close):
            with self.assertRaises(ConnectionClosedOK):
                await client._ddp_subscribe("rankUserWealth", ["season1"], {"rankUserWealth"})

        self.assertEqual(fail_attempts["n"], 2)
        self.assertEqual(events, ["acquire", "connect", "acquire", "connect"])

        # 情境 3：伺服器回傳 nosub 屬明確拒絕，不應重試
        nosub_attempts = {"n": 0}

        class _NoSubWS:
            def __init__(self) -> None:
                self.sub_id: str | None = None
                self.step = 0

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, payload: str) -> None:
                data = json.loads(payload)
                if data.get("msg") == "sub":
                    self.sub_id = data["id"]

            async def recv(self) -> str:
                self.step += 1
                if self.step == 1:
                    return json.dumps({"msg": "connected", "session": "s_nosub"})
                return json.dumps({"msg": "nosub", "id": self.sub_id, "error": {"reason": "Too many requests"}})

        def _nosub_connect(*args, **kwargs):
            nosub_attempts["n"] += 1
            return _NoSubWS()

        with patch.object(ddp_mod.websockets, "connect", side_effect=_nosub_connect):
            with self.assertRaises(RuntimeError):
                await client._ddp_subscribe("rankUserWealth", ["season1"], {"rankUserWealth"})

        self.assertEqual(nosub_attempts["n"], 1)

        # 情境 4：兩個查詢同時卡在限流等待時，不得佔用 _ddp_sem，其他工作仍可立即取得並發名額
        entered_wait = asyncio.Event()
        release_wait = asyncio.Event()
        waiting_count = {"n": 0}

        class _BlockingLimiter:
            async def acquire(self) -> None:
                waiting_count["n"] += 1
                if waiting_count["n"] == 2:
                    entered_wait.set()
                await release_wait.wait()

        class _QuickOKWS:
            def __init__(self) -> None:
                self.sub_id: str | None = None
                self.step = 0

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, payload: str) -> None:
                data = json.loads(payload)
                if data.get("msg") == "sub":
                    self.sub_id = data["id"]

            async def recv(self) -> str:
                self.step += 1
                if self.step == 1:
                    return json.dumps({"msg": "connected", "session": "s_ok"})
                return json.dumps({"msg": "ready", "subs": [self.sub_id]})

        client._sub_rate_limiter = _BlockingLimiter()  # type: ignore[assignment]
        with patch.object(ddp_mod.websockets, "connect", side_effect=lambda *a, **k: _QuickOKWS()):
            t1 = asyncio.create_task(client._ddp_subscribe("pub1", [], {"c1"}))
            t2 = asyncio.create_task(client._ddp_subscribe("pub2", [], {"c2"}))
            await asyncio.wait_for(entered_wait.wait(), timeout=2.0)

            # 兩個查詢都在等待限流配額時，semaphore 的 2 個名額應仍可立即取得
            acquired_while_waiting = False
            async def _other_work() -> None:
                nonlocal acquired_while_waiting
                async with client._ddp_sem:
                    acquired_while_waiting = True

            await asyncio.wait_for(_other_work(), timeout=1.0)
            self.assertTrue(acquired_while_waiting)

            release_wait.set()
            r1, r2 = await asyncio.gather(t1, t2)
            self.assertEqual(r1, {"c1": []})
            self.assertEqual(r2, {"c2": []})

        # 情境 5：使用真實 DDPSubRateLimiter，驗證 (a) 排隊等 _ddp_sem 時不提前記帳，(b) 配額滿時等待不佔用 _ddp_sem
        real_limiter = ddp_mod.DDPSubRateLimiter(max_per_window=1, window_sec=0.2)
        client._sub_rate_limiter = real_limiter
        with patch.object(ddp_mod.websockets, "connect", side_effect=lambda *a, **k: _QuickOKWS()):
            # 先佔滿 _ddp_sem 的 2 個名額，驗證等待中的查詢不會提前消耗限流配額
            await client._ddp_sem.acquire()
            await client._ddp_sem.acquire()
            queued_task = asyncio.create_task(client._ddp_subscribe("pub_q", [], {"cq"}))
            await asyncio.sleep(0.05)
            self.assertEqual(len(real_limiter._timestamps), 0)

            client._ddp_sem.release()
            client._ddp_sem.release()
            self.assertEqual(await asyncio.wait_for(queued_task, timeout=2.0), {"cq": []})
            self.assertEqual(len(real_limiter._timestamps), 1)

            # 此時 1/0.2s 配額已滿；啟動下一個查詢應在鎖外等待，期間 _ddp_sem 必須立即可取得
            throttled_task = asyncio.create_task(client._ddp_subscribe("pub_t", [], {"ct"}))
            await asyncio.sleep(0.02)
            sem_free_during_rate_wait = False
            async with client._ddp_sem:
                sem_free_during_rate_wait = True
            self.assertTrue(sem_free_during_rate_wait)
            self.assertEqual(await asyncio.wait_for(throttled_task, timeout=2.0), {"ct": []})


    async def test_status_log_view_download_btn_exports_txt_without_name_error(self) -> None:
        """StatusLogView 下載完整日誌按鈕應先 defer 並以 TZ_HKT 命名匯出 .txt，不得觸發 NameError。"""
        from unittest.mock import AsyncMock, patch

        view = bot_mod.StatusLogView.__new__(bot_mod.StatusLogView)
        view.warnings_only = False

        deferred: list[dict] = []
        sent: list[dict] = []

        class _FakeResponse:
            async def defer(self, **kwargs) -> None:
                deferred.append(kwargs)

        class _FakeFollowup:
            async def send(self, *args, **kwargs) -> None:
                sent.append({"args": args, "kwargs": kwargs})

        class _FakeInteraction:
            user = types.SimpleNamespace(id=123456)
            response = _FakeResponse()
            followup = _FakeFollowup()

        handler = bot_mod.StatusLogView.download_log_btn
        cb = getattr(handler, "callback", handler)

        with (
            patch.object(bot_mod.bot, "is_bot_owner", new=AsyncMock(return_value=True)),
            patch.object(bot_mod.MEMORY_LOG_HANDLER, "get_lines", return_value=["12/13 01:05:44 [INFO] ok"]),
        ):
            await cb(view, _FakeInteraction(), None)

        self.assertEqual(deferred, [{"ephemeral": True, "thinking": True}])
        self.assertEqual(len(sent), 1)
        kw = sent[0]["kwargs"]
        self.assertTrue(kw["ephemeral"])
        file_obj = kw["file"]
        self.assertRegex(file_obj.filename, r"^acgn-bot-logs-all-\d{8}-\d{6}\.txt$")
        self.assertEqual(file_obj.fp.read().decode("utf-8"), "12/13 01:05:44 [INFO] ok\n")

        # 分支 2：非 Bot Owner 點擊下載應於 defer 後拒絕且不得夾帶檔案
        deferred.clear()
        sent.clear()
        with (
            patch.object(bot_mod.bot, "is_bot_owner", new=AsyncMock(return_value=False)),
            patch.object(bot_mod.MEMORY_LOG_HANDLER, "get_lines", return_value=["secret log"]),
        ):
            await cb(view, _FakeInteraction(), None)

        self.assertEqual(deferred, [{"ephemeral": True, "thinking": True}])
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0]["kwargs"].get("ephemeral"))
        self.assertNotIn("file", sent[0]["kwargs"])
        self.assertIn("僅限 Bot 擁有者", sent[0]["args"][0])

        # 分支 3：日誌緩衝區為空時應於 defer 後回覆空日誌提示且不傳送檔案
        deferred.clear()
        sent.clear()
        with (
            patch.object(bot_mod.bot, "is_bot_owner", new=AsyncMock(return_value=True)),
            patch.object(bot_mod.MEMORY_LOG_HANDLER, "get_lines", return_value=[]),
        ):
            await cb(view, _FakeInteraction(), None)

        self.assertEqual(deferred, [{"ephemeral": True, "thinking": True}])
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0]["kwargs"].get("ephemeral"))
        self.assertNotIn("file", sent[0]["kwargs"])
        self.assertIn("目前沒有可下載的日誌紀錄", sent[0]["args"][0])


    async def test_status_user_install_count_cache_and_fallback(self) -> None:
        """get_approximate_user_install_count 應快取安裝數、與 is_bot_owner 共用結果，並在 API 失敗時安全降級。"""
        from unittest.mock import AsyncMock

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._owner_ids = None
        bot_inst._owner_ids_fetched_at = 0.0
        bot_inst._owner_ids_next_retry_at = 0.0
        bot_inst._owner_refresh_lock = asyncio.Lock()

        # 1. 無快取且 API 失敗時應回傳 None 而非拋錯
        bot_inst.application_info = AsyncMock(side_effect=RuntimeError("discord timeout"))  # type: ignore[method-assign]
        self.assertIsNone(await bot_inst.get_approximate_user_install_count())

        # 2. 正常取得後應快取於 TTL 內，不重複呼叫 Discord API（重設失敗退避視窗）
        bot_inst._user_install_count_next_retry_at = 0.0
        app_info_obj = types.SimpleNamespace(
            approximate_user_install_count=42,
            owner=types.SimpleNamespace(id=999),
            team=None,
        )
        bot_inst.application_info = AsyncMock(return_value=app_info_obj)  # type: ignore[method-assign]
        self.assertEqual(await bot_inst.get_approximate_user_install_count(), 42)
        self.assertEqual(await bot_inst.get_approximate_user_install_count(), 42)
        self.assertEqual(bot_inst.application_info.await_count, 1)

        # 3. 強制刷新遇 API 失敗時，應保留先前有效快取值
        bot_inst.application_info = AsyncMock(side_effect=RuntimeError("temporary error"))  # type: ignore[method-assign]
        self.assertEqual(await bot_inst.get_approximate_user_install_count(force_refresh=True), 42)

        # 4. is_bot_owner() 刷新 AppInfo 時應同步更新個人安裝數快取
        app_info_updated = types.SimpleNamespace(
            approximate_user_install_count=58,
            owner=types.SimpleNamespace(id=999),
            team=None,
        )
        bot_inst.application_info = AsyncMock(return_value=app_info_updated)  # type: ignore[method-assign]
        self.assertTrue(await bot_inst.is_bot_owner(999, force_refresh=True))
        self.assertEqual(await bot_inst.get_approximate_user_install_count(), 58)
        self.assertEqual(bot_inst.application_info.await_count, 1)

        # 5. Discord 成功回應但省略 approximate_user_install_count 時，應清除舊值並快取 None（TTL 內不重複呼叫）
        app_info_omitted = types.SimpleNamespace(
            approximate_user_install_count=None,
            owner=types.SimpleNamespace(id=999),
            team=None,
        )
        bot_inst.application_info = AsyncMock(return_value=app_info_omitted)  # type: ignore[method-assign]
        self.assertIsNone(await bot_inst.get_approximate_user_install_count(force_refresh=True))
        self.assertIsNone(await bot_inst.get_approximate_user_install_count())
        self.assertEqual(bot_inst.application_info.await_count, 1)

        # 6. API 失敗後於退避期間不重複呼叫 Discord API
        bot_inst._user_install_count_has_cache = False
        bot_inst._user_install_count_cache = None
        bot_inst._user_install_count_fetched_at = 0.0
        bot_inst._user_install_count_next_retry_at = 0.0
        bot_inst.application_info = AsyncMock(side_effect=asyncio.TimeoutError())  # type: ignore[method-assign]
        self.assertIsNone(await bot_inst.get_approximate_user_install_count())
        self.assertIsNone(await bot_inst.get_approximate_user_install_count())
        self.assertEqual(bot_inst.application_info.await_count, 1)

        # 7. cmd_status 與 StatusRefreshView.refresh_btn 必須先 defer 再執行 build_status_embed（避免 3 秒互動超時）
        from unittest.mock import patch

        order_log: list[str] = []

        class _FakeStatusResponse:
            async def defer(self, **kwargs) -> None:
                order_log.append(f"defer:{kwargs.get('thinking', False)}")

        class _FakeStatusFollowup:
            async def send(self, *args, **kwargs) -> None:
                order_log.append("followup_send")

        class _FakeStatusInteraction:
            user = types.SimpleNamespace(id=999)
            response = _FakeStatusResponse()
            followup = _FakeStatusFollowup()

            async def edit_original_response(self, **kwargs) -> None:
                order_log.append("edit_original_response")

        async def _slow_embed():
            order_log.append("build_status_embed")
            return bot_mod.discord.Embed(title="status")

        cmd_cb = getattr(bot_mod.cmd_status, "callback", bot_mod.cmd_status)
        refresh_cb = getattr(bot_mod.StatusRefreshView.refresh_btn, "callback", bot_mod.StatusRefreshView.refresh_btn)
        view_inst = bot_mod.StatusRefreshView.__new__(bot_mod.StatusRefreshView)

        with (
            patch.object(bot_mod.bot, "is_bot_owner", new=AsyncMock(return_value=True)),
            patch.object(bot_mod.bot, "_run_db", new=AsyncMock(return_value=None)),
            patch.object(bot_mod, "build_status_embed", side_effect=_slow_embed),
            patch.object(bot_mod.StatusRefreshView, "_sync_sys_notify_btn", return_value=None),
        ):
            await cmd_cb(_FakeStatusInteraction())
            self.assertEqual(order_log, ["defer:True", "build_status_embed", "followup_send"])

            order_log.clear()
            await refresh_cb(view_inst, _FakeStatusInteraction(), None)
            self.assertEqual(order_log, ["defer:False", "build_status_embed", "edit_original_response"])


    async def test_round_watch_loop_logs_readable_utc8_wake_time(self) -> None:
        """新賽季自動排程日誌應輸出可讀的 UTC+8 日期時間而非原始 Unix 時間戳。"""
        from unittest.mock import AsyncMock

        # 2026-12-13 00:00:00 UTC -> 2026-12-13 08:00:00 (UTC+8)
        target_ts = 1797120000.0
        self.assertEqual(bot_mod._format_utc8_ts(target_ts), "2026-12-13 08:00:00 (UTC+8)")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._round_next_wake_ts = None
        bot_inst._round_next_event_label = ""
        closed_calls = 0

        def _is_closed() -> bool:
            nonlocal closed_calls
            closed_calls += 1
            return closed_calls > 1

        bot_inst.is_closed = _is_closed  # type: ignore[method-assign]
        bot_inst.wait_until_ready = AsyncMock(return_value=None)  # type: ignore[method-assign]
        bot_inst._sync_round_state_once = AsyncMock(return_value=(1797000000.0, target_ts))  # type: ignore[method-assign]
        bot_inst._run_db = AsyncMock(return_value=(target_ts, "本輪結束換季"))  # type: ignore[method-assign]

        with self.assertLogs(bot_mod.log, level="INFO") as cm:
            await bot_inst._run_round_scheduler()

        joined = "\n".join(cm.output)
        self.assertIn("新賽季自動排程已就緒：下次喚醒=2026-12-13 08:00:00 (UTC+8)（本輪結束換季）", joined)
        self.assertNotIn("下次喚醒=1797120000", joined)


    async def test_early_season_fallback_users_and_sync_command(self) -> None:
        """季初尚無財富排行榜時，應自動從新創／公司／金管會彙整活躍玩家並過濾系統帳號與異常請求。"""
        from unittest.mock import AsyncMock, patch

        client = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        client._log = bot_mod.logging.getLogger("acgn-ddp-client")
        client.get_foundation_list = AsyncMock(return_value=[  # type: ignore[method-assign]
            {
                "founder": "u_founder",
                "manager": "!none",
                "invest": [
                    {"userId": "u_inv_small", "amount": 500},
                    {"userId": "u_inv_big", "amount": 5000},
                    {"userId": "!FSC", "amount": 9999},
                ],
            }
        ])
        client.search_companies = AsyncMock(return_value=[  # type: ignore[method-assign]
            {"chairman": "u_chair", "manager": "u_founder"},
            {"chairman": "!system", "manager": "u_mgr"},
        ])
        client.get_fsc_member_ids = AsyncMock(return_value={"u_fsc_1", "u_founder"})  # type: ignore[method-assign]

        name_table = {
            "u_founder": {"name": "創立人A"},
            "u_inv_big": {"name": "大額出資B"},
            "u_inv_small": {"name": "小額出資C"},
            "u_chair": {"name": "董事長D"},
            "u_fsc_1": {"name": "金管會F"},
        }

        async def _fake_user_info(uid: str):
            if uid == "u_mgr":
                raise RuntimeError("http transient")
            return name_table.get(uid)

        client.get_user_info_http = AsyncMock(side_effect=_fake_user_info)  # type: ignore[method-assign]

        users = await client.get_early_season_fallback_users(limit=10, use_cache=False)
        self.assertEqual(
            [u["userId"] for u in users],
            ["u_founder", "u_inv_big", "u_inv_small", "u_chair", "u_mgr", "u_fsc_1"],
        )
        self.assertEqual(users[0]["name"], "創立人A")
        self.assertFalse(users[0]["nameFallback"])
        # /userInfo 查詢失敗時仍應保留該玩家並降級使用 uid[:8]
        mgr_entry = next(u for u in users if u["userId"] == "u_mgr")
        self.assertEqual(mgr_entry["name"], "u_mgr"[:8])
        self.assertTrue(mgr_entry["nameFallback"])
        # limit 生效且不應包含 !none / !FSC / !system
        limited = await client.get_early_season_fallback_users(limit=2, use_cache=False)
        self.assertEqual([u["userId"] for u in limited], ["u_founder", "u_inv_big"])

        # 驗證 /sync_rank_users 於無財富排行榜時自動降級呼叫 fallback 並寫入 bulk_upsert_discovered_users
        sent_msgs: list[str] = []

        class _FakeResp:
            async def defer(self, **kwargs) -> None:
                return None

            async def send_message(self, msg: str, **kwargs) -> None:
                sent_msgs.append(msg)

        class _FakeFollowup:
            async def send(self, msg: str, **kwargs) -> None:
                sent_msgs.append(msg)

        class _FakeInter:
            user = types.SimpleNamespace(id=999)
            response = _FakeResp()
            followup = _FakeFollowup()

        cmd_cb = getattr(bot_mod.cmd_sync_rank_users, "callback", bot_mod.cmd_sync_rank_users)
        fake_discovered = [{"userId": "u_founder", "name": "創立人A"}]
        mock_bulk_disc = AsyncMock(return_value=1)

        with (
            patch.object(bot_mod.bot, "is_bot_owner", new=AsyncMock(return_value=True)),
            patch.object(bot_mod.bot.api, "get_latest_wealth_rank_users", new=AsyncMock(return_value=(None, []))),
            patch.object(bot_mod.bot.api, "get_early_season_fallback_users", new=AsyncMock(return_value=fake_discovered)),
            patch.object(bot_mod.bot, "_run_db", new=mock_bulk_disc),
        ):
            await cmd_cb(_FakeInter(), 50)

        self.assertEqual(mock_bulk_disc.await_count, 1)
        self.assertEqual(mock_bulk_disc.await_args.args[0], bot_mod.bot.store.bulk_upsert_discovered_users)
        self.assertEqual(len(sent_msgs), 1)
        self.assertIn("本輪尚無財富排行榜", sent_msgs[0])
        self.assertIn("新創／公司／金管會", sent_msgs[0])

    async def test_wealth_rank_sync_ignores_previous_round_and_triggers_fallback(self) -> None:
        """新賽季最新商業季無排行榜且上一賽季仍有排行榜時，應過濾舊賽季並觸發備援；同賽季前一商業季則應正常沿用。"""
        from unittest.mock import AsyncMock, patch

        round_begin_ms = 1_800_000_000_000
        seven_days_ms = 7 * 24 * 3600 * 1000

        client = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        client._log = bot_mod.logging.getLogger("acgn-ddp-client")
        client.get_current_round = AsyncMock(  # type: ignore[method-assign]
            return_value={"_id": "round_new", "beginDate": {"$date": round_begin_ms}}
        )
        client.get_user_info_http = AsyncMock(return_value={"name": "本季榜首"})  # type: ignore[method-assign]

        # 情境 1：新賽季第一商業季尚無排行榜，但上一賽季舊商業季有資料 -> 應回傳空並觸發備援
        client.get_recent_seasons = AsyncMock(return_value=[  # type: ignore[method-assign]
            {"_id": "s_new_1", "beginDate": {"$date": round_begin_ms}},
            {"_id": "s_prev_round_12", "beginDate": {"$date": round_begin_ms - seven_days_ms}},
        ])
        queried_sids: list[str] = []

        async def _fake_rank_list(sid: str, use_cache: bool = True):
            queried_sids.append(sid)
            if sid == "s_prev_round_12":
                return [{"userId": "u_old_round", "money": 999999, "stocksValue": 0}]
            return []

        client.get_wealth_rank_list = AsyncMock(side_effect=_fake_rank_list)  # type: ignore[method-assign]

        sid_res, users_res = await client.get_latest_wealth_rank_users(limit=10, use_cache=False)
        self.assertIsNone(sid_res)
        self.assertEqual(users_res, [])
        self.assertEqual(queried_sids, ["s_new_1"])

        # 驗證 /sync_rank_users 與 refresh_rank_users_loop 串接真實 get_latest_wealth_rank_users 皆會觸發備援
        sent_msgs: list[str] = []

        class _FakeResp:
            async def defer(self, **kwargs) -> None:
                return None

            async def send_message(self, msg: str, **kwargs) -> None:
                sent_msgs.append(msg)

        class _FakeFollowup:
            async def send(self, msg: str, **kwargs) -> None:
                sent_msgs.append(msg)

        class _FakeInter:
            user = types.SimpleNamespace(id=999)
            response = _FakeResp()
            followup = _FakeFollowup()

        cmd_cb = getattr(bot_mod.cmd_sync_rank_users, "callback", bot_mod.cmd_sync_rank_users)
        mock_fallback = AsyncMock(return_value=[{"userId": "u_founder", "name": "開季玩家"}])
        mock_run_db = AsyncMock(return_value=1)

        with (
            patch.object(bot_mod.bot, "is_bot_owner", new=AsyncMock(return_value=True)),
            patch.object(
                bot_mod.bot.api,
                "get_current_round",
                new=AsyncMock(return_value={"_id": "round_new", "beginDate": {"$date": round_begin_ms}}),
            ),
            patch.object(
                bot_mod.bot.api,
                "get_recent_seasons",
                new=AsyncMock(return_value=[
                    {"_id": "s_new_1", "beginDate": {"$date": round_begin_ms}},
                    {"_id": "s_prev_round_12", "beginDate": {"$date": round_begin_ms - seven_days_ms}},
                ]),
            ),
            patch.object(bot_mod.bot.api, "get_wealth_rank_list", new=AsyncMock(side_effect=_fake_rank_list)),
            patch.object(bot_mod.bot.api, "get_early_season_fallback_users", new=mock_fallback),
            patch.object(bot_mod.bot, "_run_db", new=mock_run_db),
            patch.object(bot_mod.bot, "_preload_fsc_members", new=AsyncMock()),
            patch.object(bot_mod.bot, "_sync_roles_for_users", new=AsyncMock()),
        ):
            await cmd_cb(_FakeInter(), 20)
            loop_obj = bot_mod.ACGNStockBot.refresh_rank_users_loop
            loop_coro = getattr(loop_obj, "coro", None) or getattr(loop_obj, "fn", loop_obj)
            await loop_coro(bot_mod.bot)

        self.assertEqual(mock_fallback.await_count, 2)
        self.assertEqual(mock_run_db.await_count, 2)
        self.assertEqual(mock_run_db.await_args_list[0].args[0], bot_mod.bot.store.bulk_upsert_discovered_users)
        self.assertEqual(mock_run_db.await_args_list[1].args[0], bot_mod.bot.store.bulk_upsert_discovered_users)
        self.assertTrue(any("新創／公司／金管會" in m for m in sent_msgs))

        # 情境 2：同賽季第二商業季進行中（空），但本賽季第一商業季已結算 -> 應正常取得第一商業季排行榜
        client.get_recent_seasons = AsyncMock(return_value=[  # type: ignore[method-assign]
            {"_id": "s_new_2", "beginDate": {"$date": round_begin_ms + seven_days_ms}},
            {"_id": "s_new_1", "beginDate": {"$date": round_begin_ms}},
        ])

        async def _fake_rank_list_mid_round(sid: str, use_cache: bool = True):
            if sid == "s_new_1":
                return [{"userId": "u_rank1", "money": 50000, "stocksValue": 10000}]
            return []

        client.get_wealth_rank_list = AsyncMock(side_effect=_fake_rank_list_mid_round)  # type: ignore[method-assign]
        sid_mid, users_mid = await client.get_latest_wealth_rank_users(limit=10, use_cache=False)
        self.assertEqual(sid_mid, "s_new_1")
        self.assertEqual(len(users_mid), 1)
        self.assertEqual(users_mid[0]["userId"], "u_rank1")
        self.assertEqual(users_mid[0]["totalWealth"], 60000)

    async def test_early_season_fallback_paginates_companies_and_stops_at_limit(self) -> None:
        """季初備援探索上市公司時應依 offset 完整分頁取得後續頁經營者，並於達上限或最後一頁時停止。"""
        from unittest.mock import AsyncMock

        client = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        client._log = bot_mod.logging.getLogger("acgn-ddp-client")
        client.get_foundation_list = AsyncMock(return_value=[])  # type: ignore[method-assign]
        client.get_fsc_member_ids = AsyncMock(return_value=set())  # type: ignore[method-assign]

        page0 = [
            {"_id": f"c_{i}", "chairman": f"u_p0_{i}", "manager": "!none"}
            for i in range(12)
        ]
        page1 = [
            {"_id": "c_12", "chairman": "u_p1_0", "manager": "u_p1_1"},
            {"_id": "c_13", "chairman": "u_p1_2", "manager": "!none"},
        ]
        seen_offsets: list[int] = []

        async def _fake_search(keyword: str = "", offset: int = 0, use_cache: bool = True):
            seen_offsets.append(offset)
            if offset == 0:
                return page0
            if offset == 12:
                return page1
            return []

        client.search_companies = AsyncMock(side_effect=_fake_search)  # type: ignore[method-assign]
        client.get_user_info_http = AsyncMock(  # type: ignore[method-assign]
            side_effect=lambda uid: {"name": f"玩家_{uid}"}
        )

        # 應分頁抓取 offset=0 與 offset=12，並包含第二頁董事長／經理人
        users = await client.get_early_season_fallback_users(limit=30, use_cache=False)
        self.assertEqual(seen_offsets, [0, 12])
        uids = [u["userId"] for u in users]
        self.assertEqual(len(uids), 15)
        self.assertIn("u_p1_0", uids)
        self.assertIn("u_p1_1", uids)
        self.assertIn("u_p1_2", uids)

        # 達到 limit=12 時，抓完第一頁即停止，不得多查 offset=12
        seen_offsets.clear()
        limited = await client.get_early_season_fallback_users(limit=12, use_cache=False)
        self.assertEqual(seen_offsets, [0])
        self.assertEqual(len(limited), 12)

    async def test_wealth_rank_sync_fails_closed_when_current_round_unavailable(self) -> None:
        """取得當前賽季失敗或缺少開始時間時，必須停止查詢舊排行榜（fail-closed）而非取消過濾。"""
        from unittest.mock import AsyncMock

        client = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        client._log = bot_mod.logging.getLogger("acgn-ddp-client")
        client.get_recent_seasons = AsyncMock(return_value=[  # type: ignore[method-assign]
            {"_id": "s_old", "beginDate": {"$date": 1_790_000_000_000}},
        ])
        mock_rank_list = AsyncMock(return_value=[{"userId": "u_old", "money": 999, "stocksValue": 0}])
        client.get_wealth_rank_list = mock_rank_list  # type: ignore[method-assign]

        # 1. get_current_round 拋出例外 -> 回傳 (None, []) 且不查詢排行榜
        client.get_current_round = AsyncMock(side_effect=RuntimeError("rate limited"))  # type: ignore[method-assign]
        sid1, users1 = await client.get_latest_wealth_rank_users(limit=10, use_cache=False)
        self.assertIsNone(sid1)
        self.assertEqual(users1, [])
        mock_rank_list.assert_not_awaited()

        # 2. get_current_round 缺少有效 beginDate -> 回傳 (None, []) 且不查詢排行榜
        client.get_current_round = AsyncMock(return_value={"_id": "round_no_date"})  # type: ignore[method-assign]
        sid2, users2 = await client.get_latest_wealth_rank_users(limit=10, use_cache=False)
        self.assertIsNone(sid2)
        self.assertEqual(users2, [])
        mock_rank_list.assert_not_awaited()

    def test_bot_public_symbol_snapshot(self) -> None:
        """凍結 bot.py 頂層公開／內部測試相依符號與 discord / logging / ACGNStockClient，確保模組化拆分 100% 向後相容。"""
        import ast
        import logging as _logging

        # 原 186 個凍結符號 + VIP 監察通知新增 16 個頂層符號（常數／補全／比對與 Embed／排程／Slash 指令）= 202 個唯一符號
        self.assertEqual(
            len(FROZEN_BOT_PUBLIC_SYMBOLS),
            len(set(FROZEN_BOT_PUBLIC_SYMBOLS)),
            "FROZEN_BOT_PUBLIC_SYMBOLS 不得包含重複符號名稱",
        )
        self.assertEqual(len(FROZEN_BOT_PUBLIC_SYMBOLS), 215)

        missing = [name for name in FROZEN_BOT_PUBLIC_SYMBOLS if not hasattr(bot_mod, name)]
        self.assertEqual(
            missing,
            [],
            f"bot.py 缺少必要的向後相容 re-export 或頂層符號: {missing}",
        )

        # 在 acgnbot/ 套件尚未拆分建立前，雙向驗證快照與實際 bot.py AST 頂層定義 100% 精確對齊（無漏列亦無多餘符號）
        root_dir = Path(__file__).resolve().parent.parent
        if not (root_dir / "acgnbot").exists():
            bot_tree = ast.parse((root_dir / "bot.py").read_text(encoding="utf-8"), filename="bot.py")
            actual_top_defs: set[str] = set()
            for node in bot_tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    actual_top_defs.add(node.name)
                elif isinstance(node, ast.Assign):
                    for tgt in node.targets:
                        if isinstance(tgt, ast.Name):
                            actual_top_defs.add(tgt.id)
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    actual_top_defs.add(node.target.id)
                elif isinstance(node, ast.Try):
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Assign):
                            for tgt in sub.targets:
                                if isinstance(tgt, ast.Name):
                                    actual_top_defs.add(tgt.id)
                        elif isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name):
                            actual_top_defs.add(sub.target.id)
            expected_snapshot = actual_top_defs | {"discord", "logging", "ACGNStockClient"}
            self.assertSetEqual(set(FROZEN_BOT_PUBLIC_SYMBOLS), expected_snapshot)

        self.assertIs(bot_mod.discord, sys.modules["discord"])
        self.assertIs(bot_mod.logging, _logging)
        self.assertIs(bot_mod.ACGNStockClient, ACGNStockClient)
        self.assertIsInstance(bot_mod.bot, bot_mod.ACGNStockBot)

    def test_museum_submodule_runtime_injection_wiring(self) -> None:
        """確認階段 2 博物館子模組的執行期依賴注入與 bot.py re-export 皆指向同一物件身分。"""
        import acgnbot.museum as museum_mod

        self.assertIs(museum_mod.bot, bot_mod.bot)
        self.assertIs(museum_mod.HoldingsActionView, bot_mod.HoldingsActionView)
        self.assertIs(museum_mod.build_holdings_embed, bot_mod.build_holdings_embed)

        moved_symbols = (
            "MUSEUM_TOP3_TABS",
            "MuseumPlayerView",
            "MuseumStockView",
            "MuseumTop3View",
            "_extract_museum_picture_url",
            "_format_museum_user",
            "_resolve_museum_round",
            "build_museum_company_directors_embed",
            "build_museum_company_embed",
            "build_museum_company_profile_embed",
            "build_museum_player_embed",
            "build_museum_top3_embeds",
            "museum_company_autocomplete",
            "museum_player_autocomplete",
            "museum_round_autocomplete",
            "search_museum_companies_across_rounds",
            "search_museum_players_across_rounds",
        )
        for sym in moved_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(museum_mod, sym), sym)

    def test_stage3_submodules_runtime_injection_wiring(self) -> None:
        """確認階段 3 新創與商業季報子模組的執行期注入與 bot.py re-export 皆指向同一物件身分。"""
        import acgnbot.foundations as foundations_mod
        import acgnbot.season_report as season_mod

        self.assertIs(foundations_mod.bot, bot_mod.bot)
        self.assertIs(season_mod.bot, bot_mod.bot)

        foundations_symbols = (
            "FoundationBrowserView",
            "_build_foundations_list_embed",
            "_format_foundation_user_link",
            "_resolve_foundation_user_names",
            "build_foundation_detail_embed",
            "build_foundation_preview_embed",
            "foundation_autocomplete",
        )
        for sym in foundations_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(foundations_mod, sym), sym)

        season_symbols = (
            "SEASON_REPORT_TABS",
            "SeasonReportView",
            "build_season_report_embed",
        )
        for sym in season_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(season_mod, sym), sym)

    def test_stage4_status_panel_wiring_and_t1_namespace(self) -> None:
        """確認階段 4 狀態面板子模組注入、MEMORY_LOG_HANDLER 單例共用、re-export 與 T1 命名空間約束。"""
        import acgnbot.status_panel as status_mod

        self.assertIs(status_mod.bot, bot_mod.bot)
        self.assertIs(status_mod.MEMORY_LOG_HANDLER, bot_mod.MEMORY_LOG_HANDLER)

        moved_symbols = (
            "StatusLogView",
            "_build_round_countdown_text",
            "build_status_embed",
            "build_status_log_embed",
        )
        for sym in moved_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(status_mod, sym), sym)

        # 陷阱 T1：StatusRefreshView 與 cmd_status 必須留在 bot.py 命名空間，確保 patch.object(bot_mod, "build_status_embed") 生效
        self.assertEqual(bot_mod.StatusRefreshView.__module__, bot_mod.__name__)
        cmd_status_cb = getattr(
            bot_mod.cmd_status,
            "callback",
            getattr(bot_mod.cmd_status, "fn", bot_mod.cmd_status),
        )
        self.assertIs(cmd_status_cb.__globals__, bot_mod.__dict__)

    def test_stage5a_company_views_runtime_injection_wiring(self) -> None:
        """確認階段 5a 公司與持股面板子模組注入、博物館跨模組注入與 bot.py re-export 皆指向同一物件身分。"""
        import acgnbot.company_views as company_views_mod
        import acgnbot.museum as museum_mod

        self.assertIs(company_views_mod.bot, bot_mod.bot)
        self.assertIs(museum_mod.HoldingsActionView, company_views_mod.HoldingsActionView)
        self.assertIs(museum_mod.build_holdings_embed, company_views_mod.build_holdings_embed)

        moved_symbols = (
            "CompanyDashboardView",
            "HoldingsActionView",
            "_resolve_company_thumbnail",
            "build_company_election_embed",
            "build_company_embed",
            "build_company_personal_holding_embed",
            "build_company_profile_embed",
            "build_directors_embed_and_options",
            "build_holdings_embed",
            "build_orders_embed",
            "build_portfolio_dividends_embed",
            "format_tax_summary",
            "resolve_company_officers",
        )
        for sym in moved_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(company_views_mod, sym), sym)

    def test_stage5b_subscriptions_view_runtime_injection_wiring(self) -> None:
        """確認階段 5b 訂閱面板與頻道自動補全子模組的執行期注入與 bot.py re-export 皆指向同一物件身分。"""
        import acgnbot.subscriptions_view as subs_mod

        self.assertIs(subs_mod.bot, bot_mod.bot)

        moved_symbols = (
            "UnsubscribeView",
            "_fetch_guild_member_checked",
            "_is_discord_moderator",
            "_list_channel_subscriber_ids",
            "build_mod_non_admin_member_options",
            "build_subscriptions_embed",
            "build_unsubscribe_options",
            "channel_order_alert_autocomplete",
            "channel_price_alert_autocomplete",
            "channel_schedule_autocomplete",
            "channel_target_alert_autocomplete",
            "channel_trade_alert_autocomplete",
        )
        for sym in moved_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(subs_mod, sym), sym)

    def test_stage5c_link_preview_and_bind_view_runtime_injection_wiring(self) -> None:
        """確認階段 5c 連結預覽與綁定驗證子模組的執行期注入與 bot.py re-export 皆指向同一物件身分。"""
        import acgnbot.bind_view as bv_mod
        import acgnbot.link_preview as lp_mod

        self.assertIs(lp_mod.bot, bot_mod.bot)
        self.assertIs(bv_mod.bot, bot_mod.bot)
        self.assertIs(bot_mod.build_acgn_link_previews, lp_mod.build_acgn_link_previews)

        bind_symbols = (
            "BIND_VERIFY_COOLDOWN_SEC",
            "BIND_VERIFY_TTL_SEC",
            "BindVerifyView",
            "_BIND_CODE_ALPHABET",
            "_generate_bind_verify_code",
            "_resolve_acgn_account_name",
        )
        for sym in bind_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(bv_mod, sym), sym)

    def test_vip_alerts_submodule_runtime_injection_wiring(self) -> None:
        """確認 acgnbot.vip_alerts 的執行期注入與 bot.py re-export 皆指向同一物件身分。"""
        import acgnbot.subscriptions_view as subs_mod
        import acgnbot.vip_alerts as va_mod

        self.assertIs(va_mod.bot, bot_mod.bot)
        self.assertIs(bot_mod.channel_vip_alert_autocomplete, subs_mod.channel_vip_alert_autocomplete)
        vip_alert_symbols = (
            "compute_personal_vip_changes",
            "compute_lv5_roster_diff",
            "compute_rank7_lv4_threats",
            "build_personal_vip_change_embed",
            "build_lv5_roster_change_embed",
            "build_rank7_lv4_threat_embed",
            "run_vip_watch_cycle",
        )
        for sym in vip_alert_symbols:
            self.assertIs(getattr(bot_mod, sym), getattr(va_mod, sym), sym)

    def test_acgnbot_submodules_forbid_runtime_bot_import(self) -> None:
        """掃描 acgnbot/**/*.py：禁止於 if TYPE_CHECKING 以外執行期靜態或透過動態別名匯入 bot（防範 __main__ 雙重載入）。"""
        root_dir = Path(__file__).resolve().parent.parent
        acgnbot_dir = root_dir / "acgnbot"
        violations: list[tuple[str, int, str]] = []
        if acgnbot_dir.exists():
            for py_path in sorted(p for p in acgnbot_dir.rglob("*.py") if p.is_file()):
                rel_name = py_path.relative_to(root_dir).as_posix()
                violations.extend(
                    _find_runtime_bot_imports(py_path.read_text(encoding="utf-8"), rel_name)
                )

        self.assertEqual(
            violations,
            [],
            f"acgnbot 子模組禁止於執行期匯入 bot（僅允許置於 if TYPE_CHECKING: 內）: {violations}",
        )

        # 1. 放行案例：合法自 typing 匯入的 TYPE_CHECKING / typing.TYPE_CHECKING / t.TYPE_CHECKING / TC 守衛，
        #    以及目標可靜態解析為已知非 bot 字串常數（含常數變數傳播 mod = "json"）的動態匯入不得誤報
        allowed_src = (
            "from __future__ import annotations\n"
            "import typing\n"
            "import typing as t\n"
            "from typing import TYPE_CHECKING\n"
            "from typing import TYPE_CHECKING as TC\n"
            "from importlib import import_module, import_module as load_module\n"
            "import importlib as il\n"
            "if TYPE_CHECKING:\n"
            "    import bot\n"
            "    from bot import ACGNStockBot\n"
            "if TC:\n"
            "    import bot\n"
            "if typing.TYPE_CHECKING:\n"
            "    from bot import bot as bot_inst\n"
            "if t.TYPE_CHECKING:\n"
            "    import bot\n"
            "load_module('ddp_client')\n"
            "il.import_module('acgnbot.formatting')\n"
            "__import__('storage')\n"
            "mod = 'json'\n"
            "import_module(mod)\n"
        )
        self.assertEqual(_find_runtime_bot_imports(allowed_src, "acgnbot/sample_ok.py"), [])

        # 2. 攔截案例：
        #    - 偽造／未自 typing 匯入／已被覆寫的 TYPE_CHECKING（如 config.TYPE_CHECKING、覆寫 TYPE_CHECKING = True）
        #    - 靜態匯入、動態匯入別名（load_module / il.import_module / dyn_imp / builtins.__import__ / 區域別名）
        #    - 字串常數傳播至 "bot"（module_name = "bot"; import_module(module_name)）與未知動態變數（import_module(unknown_var)）
        forbidden_src = (
            "from typing import TYPE_CHECKING\n"
            "import bot\n"
            "from bot import ACGNStockBot\n"
            "def _lazy():\n"
            "    from bot import bot as _b\n"
            "if TYPE_CHECKING:\n"
            "    from bot import StatusLogView\n"
            "else:\n"
            "    import bot as runtime_bot\n"
            "if not TYPE_CHECKING:\n"
            "    from bot import cmd_status\n"
            "import importlib\n"
            "from importlib import import_module, import_module as load_module\n"
            "importlib.import_module('bot')\n"
            "load_module('bot')\n"
            "import importlib as il\n"
            "il.import_module('bot.sub')\n"
            "import builtins\n"
            "from builtins import __import__ as dyn_imp\n"
            "dyn_imp('bot')\n"
            "builtins.__import__('bot')\n"
            "def _local_aliases(unknown_var: str):\n"
            "    load_mod = importlib.import_module\n"
            "    load_mod('bot')\n"
            "    dyn = __import__\n"
            "    dyn('bot')\n"
            "    chained = load_module\n"
            "    chained(name='bot')\n"
            "    module_name = 'bot'\n"
            "    import_module(module_name)\n"
            "    __import__(module_name)\n"
            "    import_module(unknown_var)\n"
            "if config.TYPE_CHECKING:\n"
            "    import bot\n"
            "TYPE_CHECKING = True\n"
            "if TYPE_CHECKING:\n"
            "    import bot\n"
        )
        caught = _find_runtime_bot_imports(forbidden_src, "acgnbot/sample_bad.py")
        self.assertEqual(
            [(fname, lineno) for fname, lineno, _ in caught],
            [
                ("acgnbot/sample_bad.py", 2),
                ("acgnbot/sample_bad.py", 3),
                ("acgnbot/sample_bad.py", 5),
                ("acgnbot/sample_bad.py", 9),
                ("acgnbot/sample_bad.py", 11),
                ("acgnbot/sample_bad.py", 14),
                ("acgnbot/sample_bad.py", 15),
                ("acgnbot/sample_bad.py", 17),
                ("acgnbot/sample_bad.py", 20),
                ("acgnbot/sample_bad.py", 21),
                ("acgnbot/sample_bad.py", 24),
                ("acgnbot/sample_bad.py", 26),
                ("acgnbot/sample_bad.py", 28),
                ("acgnbot/sample_bad.py", 30),
                ("acgnbot/sample_bad.py", 31),
                ("acgnbot/sample_bad.py", 32),
                ("acgnbot/sample_bad.py", 34),
                ("acgnbot/sample_bad.py", 37),
            ],
        )

        # 3. 補充驗證：完全未匯入 typing 時直接寫 `if TYPE_CHECKING: import bot` 亦必須攔截
        unimported_tc_src = (
            "if TYPE_CHECKING:\n"
            "    import bot\n"
        )
        self.assertEqual(
            [(f, ln) for f, ln, _ in _find_runtime_bot_imports(unimported_tc_src, "acgnbot/unimp.py")],
            [("acgnbot/unimp.py", 2)],
        )

        # 4. ast.Match（Python 3.10+）回歸測試：case body 執行期 import bot 與覆寫 TYPE_CHECKING 皆須攔截
        match_direct_src = (
            "match x:\n"
            "    case _:\n"
            "        import bot\n"
        )
        self.assertEqual(
            [(f, ln) for f, ln, _ in _find_runtime_bot_imports(match_direct_src, "acgnbot/match_bad.py")],
            [("acgnbot/match_bad.py", 3)],
        )

        match_override_tc_src = (
            "from typing import TYPE_CHECKING\n"
            "match x:\n"
            "    case _:\n"
            "        TYPE_CHECKING = True\n"
            "if TYPE_CHECKING:\n"
            "    import bot\n"
        )
        self.assertEqual(
            [(f, ln) for f, ln, _ in _find_runtime_bot_imports(match_override_tc_src, "acgnbot/match_tc.py")],
            [("acgnbot/match_tc.py", 6)],
        )

        match_allowed_src = (
            "from typing import TYPE_CHECKING\n"
            "match x:\n"
            "    case 1:\n"
            "        if TYPE_CHECKING:\n"
            "            import bot\n"
        )
        self.assertEqual(_find_runtime_bot_imports(match_allowed_src, "acgnbot/match_ok.py"), [])

        # 5. 動態匯入 callable 預設參數與呼叫點引數傳遞回歸測試
        dyn_default_src = (
            "from importlib import import_module\n"
            "def load_module(name, importer=import_module):\n"
            "    return importer(name)\n"
            "lam_load = lambda name, importer=import_module: importer(name)\n"
        )
        self.assertEqual(
            [(f, ln) for f, ln, _ in _find_runtime_bot_imports(dyn_default_src, "acgnbot/dyn_def.py")],
            [("acgnbot/dyn_def.py", 3), ("acgnbot/dyn_def.py", 4)],
        )

        dyn_arg_src = (
            "from importlib import import_module\n"
            "def run_loader(name, importer):\n"
            "    return importer(name)\n"
            "run_loader('bot', import_module)\n"
            "run_loader(name='bot', importer=__import__)\n"
            "(lambda imp: imp('bot'))(import_module)\n"
        )
        self.assertEqual(
            [(f, ln) for f, ln, _ in _find_runtime_bot_imports(dyn_arg_src, "acgnbot/dyn_arg.py")],
            [
                ("acgnbot/dyn_arg.py", 4),
                ("acgnbot/dyn_arg.py", 5),
                ("acgnbot/dyn_arg.py", 6),
            ],
        )

        dyn_safe_param_src = (
            "from importlib import import_module\n"
            "def load_safe(importer=import_module):\n"
            "    return importer('json')\n"
            "def run_loader(name, importer):\n"
            "    return importer(name)\n"
            "run_loader('json', import_module)\n"
        )
        self.assertEqual(_find_runtime_bot_imports(dyn_safe_param_src, "acgnbot/dyn_ok.py"), [])

    def test_sqlite_offload_ast_guard_merges_acgnbot_submodules(self) -> None:
        """驗證 SymbolId 跨模組 SQLite 靜態掃描：同名隔離、import alias、巢狀 def/lambda 隔離與未解析動態呼叫診斷。"""
        # 1. 跨檔案 self/bot/module alias 傳播與 _connect 違規偵測
        fake_sources = [
            (
                "acgnbot/panel.py",
                "def _panel_sync_db():\n"
                "    return bot.store.get_meta('k')\n"
                "async def bad_submod_async():\n"
                "    await bot._run_db(bot.store._connect)\n"
                "    return bot._core_sync_db()\n",
            ),
            (
                "bot.py",
                "import acgnbot.panel as _panel_mod\n"
                "class ACGNStockBot:\n"
                "    def _core_sync_db(self):\n"
                "        return self.store.get_meta('c')\n"
                "async def bad_bot_cmd():\n"
                "    return _panel_mod._panel_sync_db()\n",
            ),
        ]
        res1 = _analyze_sqlite_offload(fake_sources)
        self.assertEqual(res1.bad_connect_offload, [("acgnbot/panel.py", 4)])
        self.assertEqual(
            res1.direct_hits,
            [
                ("acgnbot/panel.py", "bad_submod_async", 5, "bot.ACGNStockBot._core_sync_db"),
                ("bot.py", "bad_bot_cmd", 6, "acgnbot.panel._panel_sync_db"),
            ],
        )

        # 2. 不同模組與不同類別的同名函式／方法隔離（不得因裸名稱相同而跨模組或跨類別誤報）
        same_name_sources = [
            (
                "acgnbot/db_mod.py",
                "def render():\n"
                "    return bot.store.get_meta('x')\n"
                "class DbView:\n"
                "    def refresh(self):\n"
                "        return bot.store.get_meta('v')\n",
            ),
            (
                "acgnbot/pure_mod.py",
                "import discord\n"
                "def render():\n"
                "    return discord.Embed(title='ok')\n"
                "class PureView:\n"
                "    def refresh(self):\n"
                "        return 'pure'\n"
                "    async def on_click(self, interaction):\n"
                "        await interaction.response.defer()\n"
                "        _ = render()\n"
                "        return self.refresh()\n",
            ),
            (
                "bot.py",
                "from acgnbot.pure_mod import render as pure_render\n"
                "from acgnbot.db_mod import render as db_render\n"
                "class ACGNStockBot:\n"
                "    pass\n"
                "async def safe_cmd():\n"
                "    return pure_render()\n"
                "async def unsafe_cmd():\n"
                "    return db_render()\n",
            ),
        ]
        res_same = _analyze_sqlite_offload(same_name_sources)
        self.assertIn(SymbolId("acgnbot.db_mod", ("render",)), res_same.db_touching_symbols)
        self.assertIn(SymbolId("acgnbot.db_mod", ("DbView", "refresh")), res_same.db_touching_symbols)
        self.assertNotIn(SymbolId("acgnbot.pure_mod", ("render",)), res_same.db_touching_symbols)
        self.assertNotIn(
            SymbolId("acgnbot.pure_mod", ("PureView", "refresh")), res_same.db_touching_symbols
        )
        # safe_cmd 與 PureView.on_click 皆不得誤報；僅 unsafe_cmd 呼叫 db_render() 應被攔截
        self.assertEqual(
            res_same.direct_hits,
            [("bot.py", "unsafe_cmd", 8, "acgnbot.db_mod.render")],
        )
        self.assertEqual(res_same.unresolved_calls, [])

        # 3. 跨模組匯入別名（from ... import f as g、import acgnbot.x as m、import acgnbot.x、from .x import f as rel_f）
        alias_sources = [
            (
                "acgnbot/x.py",
                "def f():\n"
                "    return bot.store.get_meta('k')\n",
            ),
            (
                "acgnbot/y.py",
                "from .x import f as rel_f\n"
                "async def bad_rel():\n"
                "    return rel_f()\n",
            ),
            (
                "bot.py",
                "import acgnbot.x\n"
                "import acgnbot.x as m\n"
                "from acgnbot.x import f as g\n"
                "class ACGNStockBot:\n"
                "    pass\n"
                "async def bad_from_alias():\n"
                "    return g()\n"
                "async def bad_mod_alias():\n"
                "    return m.f()\n"
                "async def bad_dotted_mod():\n"
                "    return acgnbot.x.f()\n",
            ),
        ]
        res_alias = _analyze_sqlite_offload(alias_sources)
        self.assertEqual(
            res_alias.direct_hits,
            [
                ("acgnbot/y.py", "bad_rel", 3, "acgnbot.x.f"),
                ("bot.py", "bad_from_alias", 7, "acgnbot.x.f"),
                ("bot.py", "bad_mod_alias", 9, "acgnbot.x.f"),
                ("bot.py", "bad_dotted_mod", 11, "acgnbot.x.f"),
            ],
        )

        # 4. 巢狀 FunctionDef 與 Lambda 作用域隔離：交給 _run_db / to_thread 不誤報，直接呼叫必須抓到
        nested_sources = [
            (
                "bot.py",
                "import asyncio\n"
                "class ACGNStockBot:\n"
                "    async def _run_db(self, fn, *args):\n"
                "        return await asyncio.to_thread(fn, *args)\n"
                "async def safe_nested_offload():\n"
                "    def _sync_work():\n"
                "        return bot.store.get_meta('ok')\n"
                "    lam_work = lambda: bot.store.get_meta('ok2')\n"
                "    await bot._run_db(_sync_work)\n"
                "    await asyncio.to_thread(lam_work)\n"
                "    await bot._run_db(lambda: bot.store.get_meta('ok3'))\n"
                "async def bad_nested_direct_calls():\n"
                "    def _sync_bad():\n"
                "        return bot.store.get_meta('bad1')\n"
                "    lam_bad = lambda: bot.store.get_meta('bad2')\n"
                "    _sync_bad()\n"
                "    lam_bad()\n"
                "    (lambda: bot.store.get_meta('bad3'))()\n",
            ),
        ]
        res_nested = _analyze_sqlite_offload(nested_sources)
        hit_lines_and_callers = [(f, fn, ln) for f, fn, ln, _ in res_nested.direct_hits]
        self.assertEqual(
            hit_lines_and_callers,
            [
                ("bot.py", "bad_nested_direct_calls", 16),
                ("bot.py", "bad_nested_direct_calls", 17),
                ("bot.py", "bad_nested_direct_calls", 18),
            ],
        )

        # 5. 未解析內部／動態呼叫（如 getattr、動態索引、不存在的內部模組屬性）記錄於診斷結構，外部套件呼叫不誤報
        diag_sources = [
            (
                "acgnbot/panel.py",
                "def known_pure():\n"
                "    return 1\n",
            ),
            (
                "bot.py",
                "import asyncio\n"
                "import discord\n"
                "import acgnbot.panel as _panel_mod\n"
                "class ACGNStockBot:\n"
                "    pass\n"
                "async def dynamic_and_external_mix(interaction, dyn_attr: str, table: dict):\n"
                "    await asyncio.sleep(0)\n"
                "    _ = discord.Embed(title='safe')\n"
                "    await interaction.response.defer()\n"
                "    getattr(bot, dyn_attr)()\n"
                "    fn = getattr(_panel_mod, dyn_attr)\n"
                "    fn()\n"
                "    _panel_mod.missing_helper()\n"
                "    table['hook']()\n",
            ),
        ]
        res_diag = _analyze_sqlite_offload(diag_sources)
        self.assertEqual(res_diag.direct_hits, [])
        self.assertTrue(res_diag.has_violations())
        self.assertEqual(
            [(d.file, d.caller, d.lineno, d.reason) for d in res_diag.unresolved_calls],
            [
                (
                    "bot.py",
                    SymbolId("bot", ("dynamic_and_external_mix",)),
                    10,
                    "dynamic_getattr_call",
                ),
                (
                    "bot.py",
                    SymbolId("bot", ("dynamic_and_external_mix",)),
                    12,
                    "dynamic_getattr_call",
                ),
                (
                    "bot.py",
                    SymbolId("bot", ("dynamic_and_external_mix",)),
                    13,
                    "unresolved_internal_module_attr",
                ),
                (
                    "bot.py",
                    SymbolId("bot", ("dynamic_and_external_mix",)),
                    14,
                    "dynamic_subscript_call",
                ),
            ],
        )

        # 6. 阻擋條件驗證：`getattr(bot.store, "get_meta")("key")` 與 `method = getattr(bot, dyn); method()`
        #    都必須使 SQLite 護欄失敗（無論透過 _analyze_sqlite_offload 或 _scan_sqlite_offload_violations）
        store_getattr_sources = [
            (
                "bot.py",
                "class ACGNStockBot:\n"
                "    pass\n"
                "async def bad_store_getattr():\n"
                "    return getattr(bot.store, 'get_meta')('key')\n",
            ),
        ]
        res_store_ga = _analyze_sqlite_offload(store_getattr_sources)
        self.assertTrue(res_store_ga.has_violations())
        self.assertEqual(
            res_store_ga.direct_hits,
            [("bot.py", "bad_store_getattr", 4, "store.get_meta")],
        )
        _, scan_hits_store_ga = _scan_sqlite_offload_violations(store_getattr_sources)
        self.assertTrue(scan_hits_store_ga)

        bot_dyn_getattr_sources = [
            (
                "bot.py",
                "class ACGNStockBot:\n"
                "    def sync_db(self):\n"
                "        return self.store.get_meta('k')\n"
                "async def bad_bot_dyn_getattr(dyn: str):\n"
                "    method = getattr(bot, dyn)\n"
                "    return method()\n",
            ),
        ]
        res_bot_ga = _analyze_sqlite_offload(bot_dyn_getattr_sources)
        self.assertTrue(res_bot_ga.has_violations())
        self.assertEqual(
            [(d.file, d.lineno, d.reason) for d in res_bot_ga.unexpected_unresolved_calls()],
            [("bot.py", 6, "dynamic_getattr_call")],
        )
        _, scan_hits_bot_ga = _scan_sqlite_offload_violations(bot_dyn_getattr_sources)
        self.assertEqual(
            scan_hits_bot_ga,
            [("bot.py", "bad_bot_dyn_getattr", 6, "<unresolved:dynamic_getattr_call:method()>")],
        )

        # 7. 多宿主 Mixin 確定性驗證：同一 Mixin 同時被純宿主與呼叫 store.* 的宿主繼承時，
        #    Mixin 的 async 方法呼叫 self.sync_op() 必定收集所有命中宿主並穩定攔截（不受 PYTHONHASHSEED 影響）
        multi_host_mixin_sources = [
            (
                "acgnbot/core/shared_mixin.py",
                "class SharedMixin:\n"
                "    async def run_in_mixin(self):\n"
                "        return self.sync_op()\n",
            ),
            (
                "bot.py",
                "from acgnbot.core.shared_mixin import SharedMixin\n"
                "class PureHost(SharedMixin):\n"
                "    def sync_op(self):\n"
                "        return 'pure'\n"
                "class DbHost(SharedMixin):\n"
                "    def sync_op(self):\n"
                "        return self.store.get_meta('k')\n",
            ),
        ]
        res_mixin = _analyze_sqlite_offload(multi_host_mixin_sources)
        self.assertEqual(
            res_mixin.direct_hits,
            [
                (
                    "acgnbot/core/shared_mixin.py",
                    "SharedMixin.run_in_mixin",
                    3,
                    "bot.DbHost.sync_op",
                )
            ],
        )
        self.assertEqual(res_mixin.unresolved_calls, [])

        # 8. Eager higher-order callback 驗證：map / filter / sorted(key=...) / min(key=...) / max(key=...)
        #    傳入同步 store 方法或同步 DB 函式必須攔截；offload API（_run_db / to_thread）與純 callback 不得誤報
        hof_sources = [
            (
                "bot.py",
                "import asyncio\n"
                "class ACGNStockBot:\n"
                "    async def _run_db(self, fn, *args):\n"
                "        return await asyncio.to_thread(fn, *args)\n"
                "def _sync_db_key(k):\n"
                "    return bot.store.get_meta(k)\n"
                "def _sync_db_pred(k):\n"
                "    return bool(bot.store.get_meta(k))\n"
                "async def safe_offload_and_pure_hof(keys):\n"
                "    await bot._run_db(bot.store.get_meta, 'k')\n"
                "    await asyncio.to_thread(_sync_db_key, 'k')\n"
                "    _ = list(map(str.strip, keys))\n"
                "    return sorted(keys, key=lambda k: len(k))\n"
                "async def bad_hof_callbacks(keys):\n"
                "    _ = list(map(bot.store.get_meta, keys))\n"
                "    _ = list(filter(_sync_db_pred, keys))\n"
                "    _ = sorted(keys, key=_sync_db_key)\n"
                "    _ = min(keys, key=bot.store.get_meta)\n"
                "    return max(keys, key=bot.store.get_meta)\n",
            ),
        ]
        res_hof = _analyze_sqlite_offload(hof_sources)
        self.assertEqual(
            res_hof.direct_hits,
            [
                ("bot.py", "bad_hof_callbacks", 15, "store.get_meta"),
                ("bot.py", "bad_hof_callbacks", 16, "bot._sync_db_pred"),
                ("bot.py", "bad_hof_callbacks", 17, "bot._sync_db_key"),
                ("bot.py", "bad_hof_callbacks", 18, "store.get_meta"),
                ("bot.py", "bad_hof_callbacks", 19, "store.get_meta"),
            ],
        )
        self.assertEqual(res_hof.unresolved_calls, [])

        # 9. Mixin 預設方法仍須檢查子類宿主覆寫：Mixin 具純預設 sync_op，宿主覆寫為 store.* 呼叫必須攔截
        mixin_override_sources = [
            (
                "acgnbot/core/shared_mixin.py",
                "class SharedMixin:\n"
                "    def sync_op(self):\n"
                "        return 'default_pure'\n"
                "    async def run_in_mixin(self):\n"
                "        return self.sync_op()\n",
            ),
            (
                "bot.py",
                "from acgnbot.core.shared_mixin import SharedMixin\n"
                "class PureHost(SharedMixin):\n"
                "    pass\n"
                "class DbHost(SharedMixin):\n"
                "    def sync_op(self):\n"
                "        return self.store.get_meta('k')\n",
            ),
        ]
        res_mixin_override = _analyze_sqlite_offload(mixin_override_sources)
        self.assertEqual(
            res_mixin_override.direct_hits,
            [
                (
                    "acgnbot/core/shared_mixin.py",
                    "SharedMixin.run_in_mixin",
                    5,
                    "bot.DbHost.sync_op",
                )
            ],
        )
        self.assertEqual(res_mixin_override.unresolved_calls, [])

        # 10. Mixin 透過 self 呼叫宿主外部基底（如 discord.Client）已知方法：
        #     僅當所有宿主皆具外部基底且方法在白名單內才放行；未知方法或無外部基底宿主仍 fail-closed
        mixin_ext_ok_sources = [
            (
                "acgnbot/op_mixin.py",
                "class OpMixin:\n"
                "    async def notify(self, cid):\n"
                "        await self.wait_until_ready()\n"
                "        return self.get_channel(cid)\n",
            ),
            (
                "bot.py",
                "import discord\n"
                "from acgnbot.op_mixin import OpMixin\n"
                "class ACGNStockBot(discord.Client, OpMixin):\n"
                "    pass\n",
            ),
        ]
        res_mixin_ext_ok = _analyze_sqlite_offload(mixin_ext_ok_sources)
        self.assertEqual(res_mixin_ext_ok.direct_hits, [])
        self.assertEqual(res_mixin_ext_ok.unresolved_calls, [])

        mixin_ext_bad_sources = [
            (
                "acgnbot/op_mixin.py",
                "class OpMixin:\n"
                "    async def notify(self, cid):\n"
                "        return self.get_channel(cid), self.unknown_helper()\n",
            ),
            (
                "bot.py",
                "import discord\n"
                "from acgnbot.op_mixin import OpMixin\n"
                "class ACGNStockBot(discord.Client, OpMixin):\n"
                "    pass\n"
                "class PlainHost(OpMixin):\n"
                "    pass\n",
            ),
        ]
        res_mixin_ext_bad = _analyze_sqlite_offload(mixin_ext_bad_sources)
        self.assertEqual(
            [d.expr for d in res_mixin_ext_bad.unresolved_calls],
            ["self.get_channel(cid)", "self.unknown_helper()"],
        )

    async def test_vip_alerts_three_scopes_subscribe_list_and_unsubscribe(self) -> None:
        """驗證三種 VIP 訂閱範圍（all_vip / all_holdings / company）的綁定檢查、清單顯示、自行退訂與管理員移除。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.subscriptions_view as subs_mod

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = types.SimpleNamespace(
            resolve_company=AsyncMock(return_value={"_id": "comp_1", "companyName": "星辰科技"}),
            get_company_detail=AsyncMock(return_value={"_id": "comp_1", "companyName": "星辰科技"}),
        )
        bot_inst.blacklisted_user_ids = set()
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst.get_current_intervals = lambda: {
            "schedule_check_sec": 30,
            "catalog_refresh_min": 15,
            "rank_sync_hours": 6,
            "vip_watch_min": 15,
        }

        def _make_interaction(uid: int, ch_id: int = 2001):
            sent: list[dict] = []

            class _Resp:
                async def defer(self, **kw):
                    sent.append({"kind": "defer", **kw})

                async def send_message(self, content=None, **kw):
                    sent.append({"kind": "send", "content": content, **kw})

                async def edit_message(self, **kw):
                    sent.append({"kind": "edit", **kw})

            class _Followup:
                async def send(self, content=None, **kw):
                    sent.append({"kind": "followup", "content": content, **kw})

            async def _edit_orig(**kw):
                sent.append({"kind": "edit_original", **kw})

            inter = types.SimpleNamespace(
                channel_id=ch_id,
                user=types.SimpleNamespace(id=uid, mention=f"<@{uid}>", display_name=f"User{uid}"),
                guild=None,
                data={},
                response=_Resp(),
                followup=_Followup(),
                edit_original_response=_edit_orig,
            )
            return inter, sent

        cmd_sub_cb = getattr(bot_mod.cmd_sub_vip, "callback", getattr(bot_mod.cmd_sub_vip, "fn", bot_mod.cmd_sub_vip))
        cmd_unsub_cb = getattr(bot_mod.cmd_unsub_vip, "callback", getattr(bot_mod.cmd_unsub_vip, "fn", bot_mod.cmd_unsub_vip))
        choice_cls = bot_mod.app_commands.Choice

        with patch.object(bot_mod, "bot", bot_inst), patch.object(subs_mod, "bot", bot_inst):
            # 1. 未綁定者不可訂閱 all_vip / all_holdings，但可訂閱單一公司
            inter_unbound, sent_unbound = _make_interaction(101)
            await cmd_sub_cb(inter_unbound, choice_cls(name="全部 VIP", value="all_vip"), None)
            self.assertIn("需要先綁定", str(sent_unbound[-1]["content"]))
            self.assertEqual(self.store.list_channel_vip_alerts(2001, user_id=101), [])

            inter_u_hold, sent_u_hold = _make_interaction(101)
            await cmd_sub_cb(inter_u_hold, choice_cls(name="全部持股", value="all_holdings"), None)
            self.assertIn("需要先綁定", str(sent_u_hold[-1]["content"]))

            inter_u_comp, sent_u_comp = _make_interaction(101)
            await cmd_sub_cb(inter_u_comp, choice_cls(name="單一公司", value="company"), "comp_1")
            self.assertIn("尚未 `/bind`", str(sent_u_comp[-1]["content"]))

            # 2. 已綁定者可訂閱 all_vip / all_holdings / company
            self.store.bind_account(202, "acgn_202", "綁定玩家")
            inter_b1, sent_b1 = _make_interaction(202)
            await cmd_sub_cb(inter_b1, choice_cls(name="全部 VIP", value="all_vip"), None)
            self.assertIn("全部 VIP 公司", str(sent_b1[-1]["content"]))

            inter_b2, sent_b2 = _make_interaction(202)
            await cmd_sub_cb(inter_b2, choice_cls(name="全部持股", value="all_holdings"), None)
            self.assertIn("全部持股公司", str(sent_b2[-1]["content"]))

            inter_b3, sent_b3 = _make_interaction(202)
            await cmd_sub_cb(inter_b3, choice_cls(name="單一公司", value="company"), "comp_1")
            self.assertIn("已綁定 **綁定玩家**", str(sent_b3[-1]["content"]))

            # 3. /subscriptions 與 build_unsubscribe_options 皆正確呈現
            embed = bot_mod.build_subscriptions_embed(self.store, 2001)
            field_names = [f["name"] if isinstance(f, dict) else f.name for f in embed.fields]
            self.assertTrue(any("VIP 監察通知（4）" in fn for fn in field_names))
            self.assertEqual(sorted(bot_mod._list_channel_subscriber_ids(self.store, 2001)), [101, 202])

            opts_202 = bot_mod.build_unsubscribe_options(self.store, 2001, 202, category="vip")
            self.assertEqual(
                [o.value for o in opts_202],
                ["vip:all_vip:", "vip:all_holdings:", "vip:company:comp_1"],
            )

            # 4. /unsub_vip 個人取消指定項目
            inter_rm1, sent_rm1 = _make_interaction(202)
            await cmd_unsub_cb(inter_rm1, "all_holdings:")
            self.assertIn("全部持股公司", str(sent_rm1[-1]["content"]))
            self.assertEqual(
                [s.scope for s in self.store.list_channel_vip_alerts(2001, user_id=202)],
                ["all_vip", "company"],
            )

            # 5. UnsubscribeView 支援個人取消與管理員取消非管理成員的 VIP 訂閱
            view_self = subs_mod.UnsubscribeView(2001, 202, opts_202[:1], category="all")
            inter_sel, sent_sel = _make_interaction(202)
            inter_sel.data = {"values": ["vip:all_vip:"]}
            await view_self._on_select(inter_sel)
            self.assertIn("已取消 **1** 筆訂閱", str(sent_sel[-1]["content"]))
            self.assertEqual(
                [s.scope for s in self.store.list_channel_vip_alerts(2001, user_id=202)],
                ["company"],
            )

            opts_101 = bot_mod.build_unsubscribe_options(self.store, 2001, 101, category="all")
            view_mod = subs_mod.UnsubscribeView(
                2001,
                999,
                opts_101,
                category="all",
                target_user_id=101,
                target_label="User101",
            )
            inter_mod, sent_mod = _make_interaction(999)
            inter_mod.data = {"values": ["vip:company:comp_1"]}
            with (
                patch.object(subs_mod, "_is_discord_moderator", side_effect=lambda m: getattr(m, "id", 0) == 999),
                patch.object(subs_mod, "_fetch_guild_member_checked", new=AsyncMock(return_value=(None, True))),
            ):
                await view_mod._on_select(inter_mod)
            self.assertIn("管理人員已取消", str(sent_mod[-1]["content"]))
            self.assertEqual(self.store.list_channel_vip_alerts(2001, user_id=101), [])

    async def test_vip_watch_cycle_cold_start_level_rules_and_global_dedup(self) -> None:
        """驗證冷啟動靜默基線、實際升級與僅 Lv.5 降級通知、一般降級靜默、Lv.5 名單進出與全域 DDP 去重。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        # 綁定兩位玩家，並於多個頻道重疊訂閱同一公司以驗證全域去重
        self.store.bind_account(1001, "u_alice", "愛麗絲")
        self.store.bind_account(1002, "u_bob", "鮑伯")
        self.store.upsert_vip_alert(3001, 1001, "all_vip")
        self.store.upsert_vip_alert(3001, 1001, "all_holdings")
        self.store.upsert_vip_alert(3002, 1001, "company", "c1", "星辰")
        self.store.upsert_vip_alert(3001, 1002, "company", "c1", "星辰")

        state: dict[str, object] = {
            "vip_titles": {
                "u_alice": [
                    {"companyId": "c1", "level": 2, "score": 200.0},
                    {"companyId": "c2", "level": 3, "score": 300.0},
                    {"companyId": "c3", "level": 5, "score": 900.0},
                ],
                "u_bob": [
                    {"companyId": "c1", "level": 4, "score": 600.0},
                ],
            },
            "holdings": {
                "u_alice": [
                    {"companyId": "c1", "stocks": 10},
                    {"companyId": "c4", "stocks": 5},
                ],
            },
            "lv5": {
                "c1": [
                    {"_id": "v1", "userId": "u_top1", "level": 5, "score": 1200.0, "createdAt": {"$date": 100}},
                    {"_id": "v2", "userId": "u_top2", "level": 5, "score": 1100.0, "createdAt": {"$date": 200}},
                ],
                "c2": [{"_id": "v20", "userId": "u_top1", "level": 5, "score": 1000.0, "createdAt": {"$date": 100}}],
                "c3": [{"_id": "v30", "userId": "u_alice", "level": 5, "score": 900.0, "createdAt": {"$date": 100}}],
                "c4": [],
            },
        }

        calls: dict[str, list[object]] = {"titles": [], "holdings": [], "vips": []}

        async def _fake_get_user_vip_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            calls["titles"].append(uid)
            return list(state["vip_titles"].get(uid, []))  # type: ignore[union-attr]

        async def _fake_get_own_stocks(uid: str, offset: int = 0, limit: int = 10, include_seal: bool = False, use_cache: bool = True):
            calls["holdings"].append((uid, offset))
            return list(state["holdings"].get(uid, [])) if offset == 0 else []  # type: ignore[union-attr]

        async def _fake_get_company_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            calls["vips"].append((cid, level, offset))
            if level == 5 and offset == 0:
                return list(state["lv5"].get(cid, []))  # type: ignore[union-attr]
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_get_user_vip_titles  # type: ignore[method-assign]
        api.get_account_own_stocks = _fake_get_own_stocks  # type: ignore[method-assign]
        api.get_company_vips = _fake_get_company_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(  # type: ignore[method-assign]
            side_effect=lambda cid, use_cache=True: {"_id": cid, "companyName": f"公司_{cid}", "capital": 1_000_000}
        )
        api.get_user_info_http = AsyncMock(  # type: ignore[method-assign]
            side_effect=lambda uid: {"name": f"玩家_{uid}"}
        )

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪（冷啟動）：靜默建立所有玩家與公司基線，不可發出任何通知，且每人每公司僅查一次 DDP
            stats1 = await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            self.assertEqual(stats1["personal_alerts_sent"], 0)
            self.assertEqual(stats1["lv5_alerts_sent"], 0)
            self.assertEqual(sorted(calls["titles"]), ["u_alice", "u_bob"])
            self.assertEqual(calls["holdings"], [("u_alice", 0)])
            self.assertEqual(sorted(calls["vips"]), [("c1", 5, 0), ("c2", 5, 0), ("c3", 5, 0), ("c4", 5, 0)])

            # 第 2 輪：
            # - u_alice：c1 升級 (Lv.2->Lv.3)、c4 升級 (Lv.0->Lv.1)、c2 一般降級 (Lv.3->Lv.2，不得通知)、c3 Lv.5 降級 (Lv.5->Lv.4，必須通知)
            # - u_bob：c1 升級 (Lv.4->Lv.5)
            # - c1 Lv.5 名單異動：u_bob 新進榜、u_top2 掉出名單
            calls["titles"].clear()
            calls["holdings"].clear()
            calls["vips"].clear()
            state["vip_titles"] = {
                "u_alice": [
                    {"companyId": "c1", "level": 3, "score": 410.0},
                    {"companyId": "c2", "level": 2, "score": 210.0},
                    {"companyId": "c3", "level": 4, "score": 780.0},
                    {"companyId": "c4", "level": 1, "score": 120.0},
                ],
                "u_bob": [
                    {"companyId": "c1", "level": 5, "score": 1150.0},
                ],
            }
            state["lv5"] = {
                "c1": [
                    {"_id": "v1", "userId": "u_top1", "level": 5, "score": 1200.0, "createdAt": {"$date": 100}},
                    {"_id": "v3", "userId": "u_bob", "level": 5, "score": 1150.0, "createdAt": {"$date": 300}},
                ],
                "c2": [{"_id": "v20", "userId": "u_top1", "level": 5, "score": 1000.0, "createdAt": {"$date": 100}}],
                "c3": [],
                "c4": [],
            }

            await va_mod.run_vip_watch_cycle()

        # 驗證 c2 的 Lv.3->Lv.2 一般降級絕未觸發通知
        self.assertFalse(any("vip:level:c2:" in d["event_key"] for d in delivered))

        # 驗證 u_alice 的實際升級 (c1 Lv.2->3, c4 Lv.0->1) 與 Lv.5 降級 (c3 Lv.5->4) 皆觸發，且頻道 3001 不因雙 scope 重複發送
        alice_c1_3001 = [d for d in delivered if d["event_key"].startswith("vip:level:c1:u_alice:2:3:") and d["channel_id"] == 3001]
        alice_c1_3002 = [d for d in delivered if d["event_key"].startswith("vip:level:c1:u_alice:2:3:") and d["channel_id"] == 3002]
        self.assertEqual(len(alice_c1_3001), 1)
        self.assertEqual(len(alice_c1_3002), 1)
        self.assertTrue(any(d["event_key"].startswith("vip:level:c4:u_alice:0:1:") for d in delivered))
        self.assertTrue(any(d["event_key"].startswith("vip:level:c3:u_alice:5:4:") and "Lv.5 降級" in d["embed"].title for d in delivered))
        self.assertTrue(any(d["event_key"].startswith("vip:level:c1:u_bob:4:5:") for d in delivered))

        # 驗證 c1 Lv.5 名單異動：頻道 3001 合併提及 1001 與 1002，且包含新進榜、掉出名單與門檻資訊
        c1_lv5_3001 = [d for d in delivered if d["event_key"].startswith("vip:lv5:c1:") and d["channel_id"] == 3001]
        self.assertEqual(len(c1_lv5_3001), 1)
        self.assertEqual(c1_lv5_3001[0]["recipient_user_ids"], [1001, 1002])
        c1_embed_txt = "\n".join(
            f"{f['name'] if isinstance(f, dict) else f.name}: {f['value'] if isinstance(f, dict) else f.value}"
            for f in c1_lv5_3001[0]["embed"].fields
        )
        self.assertIn("新進榜", c1_embed_txt)
        self.assertIn("掉出名單", c1_embed_txt)
        self.assertIn("2 / 7", c1_embed_txt)
        self.assertIn("基礎 Lv.5 門檻", c1_embed_txt)

        # 驗證 c2 快照已更新至 Lv.2（靜默降級仍應更新狀態）
        _, alice_snap = self.store.get_vip_user_snapshot("u_alice")
        self.assertEqual(alice_snap["c2"][0], 2)

    async def test_vip_rank7_exclusive_multipage_lv4_threats_and_non_rank7_no_spam(self) -> None:
        """驗證第 7 名專屬全數 Lv.4 多頁分頁追蹤與威脅提醒（含重複 _id 防呆），以及非第 7 名不查 Lv.4、不洗版。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        self.store.bind_account(2001, "u_rank7", "守門員")
        self.store.bind_account(2002, "u_rank3", "前段班")
        self.store.upsert_vip_alert(4001, 2001, "company", "comp_r7", "七席公司")
        self.store.upsert_vip_alert(4002, 2002, "company", "comp_other", "非七席公司")

        def _make_lv5_list(r7_uid: str, r3_uid: str = "u_x3") -> list[dict]:
            return [
                {"_id": f"l5_{i}", "userId": (r3_uid if i == 3 else (r7_uid if i == 7 else f"u_top_{i}")), "level": 5, "score": 1000.0 - i * 10.0, "createdAt": {"$date": i * 100}}
                for i in range(1, 8)
            ]

        # 23 位 Lv.4 玩家分 3 頁（10 + 10 + 3），第 2 頁刻意夾帶 1 筆重複 _id 驗證去重
        lv4_pages: dict[int, list[dict]] = {
            0: [{"_id": f"l4_{i}", "userId": f"u_lv4_{i}", "level": 4, "score": 800.0 - i, "createdAt": {"$date": i}} for i in range(10)],
            10: (
                [{"_id": "l4_0", "userId": "u_lv4_0", "level": 4, "score": 800.0, "createdAt": {"$date": 0}}]
                + [{"_id": f"l4_{i}", "userId": f"u_lv4_{i}", "level": 4, "score": 800.0 - i, "createdAt": {"$date": i}} for i in range(10, 19)]
            ),
            20: [{"_id": f"l4_{i}", "userId": f"u_lv4_{i}", "level": 4, "score": 800.0 - i, "createdAt": {"$date": i}} for i in range(19, 23)],
        }
        lv4_fetch_log: list[tuple[str, int]] = []

        async def _fake_get_company_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if level == 5:
                if offset > 0:
                    return []
                if cid == "comp_r7":
                    return _make_lv5_list("u_rank7")
                return _make_lv5_list("u_someone_else", r3_uid="u_rank3")
            if level == 4:
                lv4_fetch_log.append((cid, offset))
                return list(lv4_pages.get(offset, []))
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = AsyncMock(  # type: ignore[method-assign]
            side_effect=lambda uid, max_pages=5, use_cache=True: (
                [{"companyId": "comp_r7", "level": 5, "score": 930.0}]
                if uid == "u_rank7"
                else [{"companyId": "comp_other", "level": 5, "score": 970.0}]
            )
        )
        api.get_company_vips = _fake_get_company_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(  # type: ignore[method-assign]
            side_effect=lambda cid, use_cache=True: {"_id": cid, "companyName": f"公司_{cid}", "capital": 500_000}
        )
        api.get_user_info_http = AsyncMock(  # type: ignore[method-assign]
            side_effect=lambda uid: {"name": f"名稱_{uid}"}
        )

        # 直接驗證 get_all_company_vips_by_level 分頁與 _id 去重
        all_lv4_direct = await api.get_all_company_vips_by_level("comp_r7", level=4, max_pages=10, use_cache=False)
        self.assertEqual(len(all_lv4_direct), 23)
        self.assertEqual(lv4_fetch_log, [("comp_r7", 0), ("comp_r7", 10), ("comp_r7", 20)])

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪（冷啟動）：comp_r7（第 7 名）應分 3 頁抓取全數 Lv.4 並靜默存基線；comp_other（第 3 名）絕不可查 Lv.4
            lv4_fetch_log.clear()
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            self.assertEqual(lv4_fetch_log, [("comp_r7", 0), ("comp_r7", 10), ("comp_r7", 20)])
            self.assertFalse(any(cid == "comp_other" for cid, _ in lv4_fetch_log))

            # 第 2 輪：第 2 頁的 u_lv4_15 分數上升 +125.5（785 -> 910.5，距第 7 名 930 差 19.5），
            #          且第 3 頁新進一名 Lv.4 玩家 u_lv4_new（分數 850.0）
            lv4_fetch_log.clear()
            for row in lv4_pages[10]:
                if row["userId"] == "u_lv4_15":
                    row["score"] = 910.5
            lv4_pages[20].append({"_id": "l4_new", "userId": "u_lv4_new", "level": 4, "score": 850.0, "createdAt": {"$date": 999}})

            await va_mod.run_vip_watch_cycle()
            # 僅 comp_r7 查詢 Lv.4，且僅發出 1 則第 7 名威脅提醒給 2001；comp_other 零通知（零洗版）
            self.assertEqual(lv4_fetch_log, [("comp_r7", 0), ("comp_r7", 10), ("comp_r7", 20)])
            self.assertEqual(len(delivered), 1)
            alert = delivered[0]
            self.assertTrue(alert["event_key"].startswith("vip:rank7:comp_r7:u_rank7:"))
            self.assertEqual(alert["channel_id"], 4001)
            self.assertEqual(alert["recipient_user_ids"], [2001])
            field_val = alert["embed"].fields[0]["value"] if isinstance(alert["embed"].fields[0], dict) else alert["embed"].fields[0].value
            self.assertIn("名稱_u_lv4_15", field_val)
            self.assertIn("+125.5", field_val)
            self.assertIn("910.5", field_val)
            self.assertIn("19.5", field_val)
            self.assertIn("名稱_u_lv4_new", field_val)
            self.assertIn("新進 Lv.4", field_val)

            # 第 3 輪：無變動時零通知
            delivered.clear()
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])

    async def test_vip_watch_cycle_ddp_failure_failsafe_preserves_snapshots(self) -> None:
        """DDP 查詢失敗／逾時時必須 fail-safe 略過比對，不可覆蓋舊快照亦不可誤報全員掉出或降級。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        self.store.bind_account(3001, "u_safe", "守門玩家")
        self.store.upsert_vip_alert(5001, 3001, "company", "comp_fs", "穩定公司")

        lv5_rows = [
            {"_id": f"f5_{i}", "userId": ("u_safe" if i == 7 else f"u_p{i}"), "level": 5, "score": 1000.0 - i * 5.0, "createdAt": {"$date": i}}
            for i in range(1, 8)
        ]
        lv4_rows = [{"_id": "f4_1", "userId": "u_chal", "level": 4, "score": 880.0, "createdAt": {"$date": 10}}]

        fail_mode = {"user_vip": False, "lv5": False, "lv4": False}

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            if fail_mode["user_vip"]:
                raise asyncio.TimeoutError("user vip timeout")
            return [{"companyId": "comp_fs", "level": 5, "score": 965.0}]

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if offset > 0:
                return []
            if level == 5:
                if fail_mode["lv5"]:
                    raise RuntimeError("ddp lv5 error")
                return list(lv5_rows)
            if level == 4:
                if fail_mode["lv4"]:
                    raise asyncio.TimeoutError("ddp lv4 timeout")
                return list(lv4_rows)
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(return_value={"_id": "comp_fs", "companyName": "穩定公司", "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(return_value={"name": "挑戰者"})  # type: ignore[method-assign]

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪正常建立基線
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            orig_user_snap = self.store.get_vip_user_snapshot("u_safe")
            orig_comp_snap = self.store.get_vip_company_snapshot("comp_fs")
            self.assertIsNotNone(orig_comp_snap)
            self.assertEqual(orig_comp_snap.lv4_scores, {"u_chal": 880.0})

            # 第 2 輪：玩家 VIP 與公司 Lv.5 皆查詢失敗 -> 不發誤報、不覆蓋快照
            fail_mode["user_vip"] = True
            fail_mode["lv5"] = True
            stats_err = await va_mod.run_vip_watch_cycle()
            self.assertGreaterEqual(stats_err["errors"], 2)
            self.assertEqual(delivered, [])
            self.assertEqual(self.store.get_vip_user_snapshot("u_safe"), orig_user_snap)
            after_lv5_fail = self.store.get_vip_company_snapshot("comp_fs")
            self.assertEqual(after_lv5_fail.lv5_entries, orig_comp_snap.lv5_entries)
            self.assertEqual(after_lv5_fail.lv4_scores, {"u_chal": 880.0})

            # 第 3 輪：Lv.5 正常但 Lv.4 查詢失敗 -> 保留舊 Lv.4 快照、不發誤報
            fail_mode["user_vip"] = False
            fail_mode["lv5"] = False
            fail_mode["lv4"] = True
            stats_lv4_err = await va_mod.run_vip_watch_cycle()
            self.assertEqual(stats_lv4_err["errors"], 1)
            self.assertEqual(delivered, [])
            after_lv4_fail = self.store.get_vip_company_snapshot("comp_fs")
            self.assertEqual(after_lv4_fail.lv4_scores, {"u_chal": 880.0})

            # 第 4 輪：全面恢復且資料未變 -> 依然零誤報
            fail_mode["lv4"] = False
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])

    async def test_vip_watch_minutes_default_15_and_lower_bound_3(self) -> None:
        """驗證 VIP_WATCH_MINUTES 預設維持 15 分鐘，且 config、/set_intervals 與排程套用下限皆為 3 分鐘。"""
        import ast
        import importlib.util
        from unittest.mock import AsyncMock, MagicMock, patch

        config_path = ROOT_DIR / "acgnbot" / "config.py"

        def _load_isolated_config(env_val: str | None) -> int:
            clean_env = dict(os.environ)
            if env_val is None:
                clean_env.pop("VIP_WATCH_MINUTES", None)
            else:
                clean_env["VIP_WATCH_MINUTES"] = env_val
            with patch.dict(os.environ, clean_env, clear=True):
                spec = importlib.util.spec_from_file_location("_isolated_acgnbot_config", config_path)
                assert spec is not None and spec.loader is not None
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                return int(mod.VIP_WATCH_MINUTES)

        # 1. acgnbot/config.py：未設定時預設維持 15，低於 3 時夾限為 3
        self.assertEqual(_load_isolated_config(None), 15)
        self.assertEqual(_load_isolated_config("1"), 3)
        self.assertEqual(_load_isolated_config("2"), 3)
        self.assertEqual(_load_isolated_config("3"), 3)
        self.assertEqual(_load_isolated_config("15"), 15)

        # 2. bot.py AST 與 slash 參數宣告：Range 下限為 3、參數說明標示 3~180 與預設 15
        bot_tree = ast.parse((ROOT_DIR / "bot.py").read_text(encoding="utf-8"), filename="bot.py")
        set_intervals_fn = next(
            (
                node
                for node in bot_tree.body
                if isinstance(node, ast.AsyncFunctionDef) and node.name == "cmd_set_intervals"
            ),
            None,
        )
        self.assertIsNotNone(set_intervals_fn)
        assert set_intervals_fn is not None
        vip_arg = next(a for a in set_intervals_fn.args.args if a.arg == "vip_watch_min")
        self.assertIsNotNone(vip_arg.annotation)
        self.assertIn("Range[int, 3, 180]", ast.unparse(vip_arg.annotation))

        describe_vip_val: str | None = None
        for dec in set_intervals_fn.decorator_list:
            if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "describe":
                for kw in dec.keywords:
                    if kw.arg == "vip_watch_min" and isinstance(kw.value, ast.Constant):
                        describe_vip_val = str(kw.value.value)
        self.assertIsNotNone(describe_vip_val)
        assert describe_vip_val is not None
        self.assertIn("3~180", describe_vip_val)
        self.assertIn("預設 15", describe_vip_val)

        if hasattr(bot_mod.cmd_set_intervals, "_params"):
            param = bot_mod.cmd_set_intervals._params["vip_watch_min"]
            self.assertEqual(param.min_value, 3)
            self.assertEqual(param.max_value, 180)
            self.assertIn("3~180", str(param.description))
            self.assertIn("預設 15", str(param.description))

        # 3. /set_intervals 檢核錯誤訊息、預設值顯示與排程套用下限保護
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._round_next_wake_ts = None
        bot_inst.is_bot_owner = AsyncMock(return_value=True)
        bot_inst.scheduled_push_loop = MagicMock()
        bot_inst.refresh_company_catalog_loop = MagicMock()
        bot_inst.refresh_rank_users_loop = MagicMock()
        bot_inst.vip_watch_loop = MagicMock()

        def _make_interaction(uid: int = 1):
            sent: list[dict] = []

            class _Resp:
                async def send_message(self, content=None, **kw):
                    sent.append({"content": content, **kw})

            inter = types.SimpleNamespace(
                user=types.SimpleNamespace(id=uid),
                response=_Resp(),
            )
            return inter, sent

        cmd_set_cb = getattr(
            bot_mod.cmd_set_intervals,
            "callback",
            getattr(bot_mod.cmd_set_intervals, "fn", bot_mod.cmd_set_intervals),
        )

        with patch.object(bot_mod, "bot", bot_inst), patch.object(bot_mod, "VIP_WATCH_MINUTES", 15):
            # 3A. 未自訂時預設值維持 15 分鐘
            self.assertEqual(bot_inst.get_current_intervals()["vip_watch_min"], 15)
            inter_view, sent_view = _make_interaction()
            await cmd_set_cb(inter_view)
            embed_view = sent_view[-1]["embed"]
            fields_view = {
                (f["name"] if isinstance(f, dict) else f.name): (f["value"] if isinstance(f, dict) else f.value)
                for f in embed_view.fields
            }
            self.assertEqual(fields_view["VIP 監察輪詢"], "每 `15` 分鐘")

            # 3B. 低於下限（2 分鐘）應回傳檢核錯誤訊息且不寫入資料庫或變更排程
            inter_bad, sent_bad = _make_interaction()
            await cmd_set_cb(inter_bad, vip_watch_min=2)
            self.assertTrue(sent_bad[-1].get("ephemeral"))
            self.assertIn("3～180", str(sent_bad[-1]["content"]))
            self.assertIsNone(self.store.get_meta("interval_vip_watch_min"))
            bot_inst.vip_watch_loop.change_interval.assert_not_called()

            # 3C. 下限邊界值 3 分鐘應成功套用並寫入資料庫
            inter_ok, sent_ok = _make_interaction()
            await cmd_set_cb(inter_ok, vip_watch_min=3)
            self.assertEqual(self.store.get_meta("interval_vip_watch_min"), "3")
            bot_inst.vip_watch_loop.change_interval.assert_called_with(minutes=3)
            embed_ok = sent_ok[-1]["embed"]
            fields_ok = {
                (f["name"] if isinstance(f, dict) else f.name): (f["value"] if isinstance(f, dict) else f.value)
                for f in embed_ok.fields
            }
            self.assertEqual(fields_ok["VIP 監察輪詢"], "每 `3` 分鐘")

            # 3D. 資料庫舊值或直接呼叫 apply_intervals 低於 3 分鐘時仍夾限保護為 3 分鐘
            self.store.set_meta("interval_vip_watch_min", "2")
            self.assertEqual(bot_inst.get_current_intervals()["vip_watch_min"], 3)

            bot_inst.vip_watch_loop.change_interval.reset_mock()
            cfg_clamped = bot_inst.apply_intervals(vip_watch_min=1)
            self.assertEqual(cfg_clamped["vip_watch_min"], 3)
            self.assertEqual(self.store.get_meta("interval_vip_watch_min"), "3")
            bot_inst.vip_watch_loop.change_interval.assert_called_with(minutes=3)

            bot_inst.vip_watch_loop.change_interval.reset_mock()
            cfg_default = bot_inst.apply_intervals(vip_watch_min=15)
            self.assertEqual(cfg_default["vip_watch_min"], 15)
            self.assertEqual(self.store.get_meta("interval_vip_watch_min"), "15")
            bot_inst.vip_watch_loop.change_interval.assert_called_with(minutes=15)


    async def test_vip_watch_rebaseline_after_monitoring_gap_and_sha256_digest(self) -> None:
        """退訂最後一個 VIP 監察後歷經升級再重新訂閱，應靜默重建基線且不補發停監期間通知；短指紋應採 SHA-256。"""
        import hashlib
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        # 驗證短指紋已升級為 SHA-256
        self.assertEqual(
            va_mod._make_short_digest("in:u1|out:u2"),
            hashlib.sha256(b"in:u1|out:u2").hexdigest()[:12],
        )

        self.store.bind_account(4101, "u_gap", "中斷玩家")
        self.store.upsert_vip_alert(6101, 4101, "all_vip")

        state = {"level": 2, "score": 100.0}

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            return [{"companyId": "comp_gap", "level": state["level"], "score": state["score"]}]

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(return_value={"_id": "comp_gap", "companyName": "空窗公司", "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(return_value={"name": "中斷玩家"})  # type: ignore[method-assign]

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪：建立初始基線（Lv.2）
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            self.assertEqual(self.store.get_vip_user_snapshot("u_gap")[0], True)

            # 退訂最後一個 VIP 訂閱 -> 快照立即清除；停監期間升級至 Lv.4
            self.assertTrue(self.store.remove_vip_alert(6101, 4101, "all_vip"))
            self.assertEqual(self.store.get_vip_user_snapshot("u_gap"), (False, {}))
            state["level"] = 4
            state["score"] = 500.0

            # 重新訂閱後第一輪：必須靜默重建基線，不可補發停監期間的 Lv.2 -> Lv.4 舊通知
            self.store.upsert_vip_alert(6101, 4101, "all_vip")
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            self.assertEqual(self.store.get_vip_user_snapshot("u_gap")[1].get("comp_gap"), (4, 500.0))

            # 後續在監察期間升級至 Lv.5：應正常發送個人升級通知
            state["level"] = 5
            state["score"] = 900.0
            await va_mod.run_vip_watch_cycle()
            level_events = [d for d in delivered if d["event_key"].startswith("vip:level:comp_gap:u_gap:4:5:")]
            self.assertEqual(len(level_events), 1)

    async def test_vip_rank7_rebaseline_when_holder_changes(self) -> None:
        """Lv.5 第 7 名直接由訂閱者 A 換成訂閱者 B 時，應靜默重建 Lv.4 基線，不可向 B 補發上任前的舊威脅。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        self.store.bind_account(4201, "u_holder_a", "第7名A")
        self.store.bind_account(4202, "u_holder_b", "第7名B")
        self.store.upsert_vip_alert(6201, 4201, "company", "comp_r7swap", "換人公司")
        self.store.upsert_vip_alert(6201, 4202, "company", "comp_r7swap", "換人公司")

        state = {
            "rank7_uid": "u_holder_a",
            "lv4_score": 800.0,
        }

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            return [{"companyId": "comp_r7swap", "level": 5, "score": 950.0}]

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if offset > 0:
                return []
            if level == 5:
                rows = [
                    {"_id": f"s5_{i}", "userId": f"u_top{i}", "level": 5, "score": 1100.0 - i * 10.0, "createdAt": {"$date": i}}
                    for i in range(1, 7)
                ]
                rows.append(
                    {"_id": "s5_7", "userId": state["rank7_uid"], "level": 5, "score": 950.0, "createdAt": {"$date": 7}}
                )
                return rows
            if level == 4:
                return [
                    {"_id": "s4_1", "userId": "u_chaser", "level": 4, "score": state["lv4_score"], "createdAt": {"$date": 20}}
                ]
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(return_value={"_id": "comp_r7swap", "companyName": "換人公司", "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(side_effect=lambda uid, use_cache=True: {"name": f"玩家_{uid}"})  # type: ignore[method-assign]

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪：A 為第 7 名，靜默建立 Lv.4 基線（holder=u_holder_a, score=800）
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            snap1 = self.store.get_vip_company_snapshot("comp_r7swap")
            self.assertIsNotNone(snap1)
            self.assertEqual(snap1.lv4_rank7_uid, "u_holder_a")
            self.assertEqual(snap1.lv4_scores, {"u_chaser": 800.0})

            # 第 2 輪：第 7 名直接由 A 換成 B，同時 Lv.4 挑戰者分數上升至 860 -> 不可向 B 發送舊威脅通知
            state["rank7_uid"] = "u_holder_b"
            state["lv4_score"] = 860.0
            await va_mod.run_vip_watch_cycle()
            rank7_events = [d for d in delivered if d["event_key"].startswith("vip:rank7:")]
            self.assertEqual(rank7_events, [])
            snap2 = self.store.get_vip_company_snapshot("comp_r7swap")
            self.assertIsNotNone(snap2)
            self.assertEqual(snap2.lv4_rank7_uid, "u_holder_b")
            self.assertEqual(snap2.lv4_scores, {"u_chaser": 860.0})

            # 第 3 輪：B 續任第 7 名且挑戰者分數再升至 910 -> 應正常向 B 發送威脅提醒
            delivered.clear()
            state["lv4_score"] = 910.0
            await va_mod.run_vip_watch_cycle()
            rank7_events_3 = [d for d in delivered if d["event_key"].startswith("vip:rank7:comp_r7swap:u_holder_b:")]
            self.assertEqual(len(rank7_events_3), 1)
            self.assertEqual(rank7_events_3[0]["recipient_user_ids"], [4202])


    async def test_vip_holdings_failure_syncs_successful_scope_baselines(self) -> None:
        """同時訂閱 all_holdings 與 company 時，若持股查詢失敗：已由 company 通知的升級應推進快照不重發，僅靠 all_holdings 的公司則保留舊基線待恢復後補報。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        self.store.bind_account(4301, "u_mix", "混合訂閱玩家")
        self.store.upsert_vip_alert(6301, 4301, "company", "comp_watched", "單一監察公司")
        self.store.upsert_vip_alert(6301, 4301, "all_holdings")

        state = {
            "holdings_fail": False,
            "vip_rows": [
                {"companyId": "comp_watched", "level": 2, "score": 100.0},
                {"companyId": "comp_held_only", "level": 1, "score": 50.0},
            ],
        }

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            return list(state["vip_rows"])

        async def _fake_holdings(uid: str, offset: int = 0, limit: int = 500, include_seal: bool = False, use_cache: bool = True):
            if state["holdings_fail"]:
                raise asyncio.TimeoutError("holdings timeout")
            if offset > 0:
                return []
            return [{"companyId": "comp_watched"}, {"companyId": "comp_held_only"}]

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_account_own_stocks = _fake_holdings  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(side_effect=lambda cid, use_cache=True: {"_id": cid, "companyName": cid, "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(return_value={"name": "混合訂閱玩家"})  # type: ignore[method-assign]

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪：正常建立兩家公司初始基線
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])

            # 第 2 輪：兩家公司同時升級，但持股查詢失敗 -> 僅 comp_watched 發通知並推進快照，comp_held_only 保留舊基線
            state["holdings_fail"] = True
            state["vip_rows"] = [
                {"companyId": "comp_watched", "level": 3, "score": 250.0},
                {"companyId": "comp_held_only", "level": 2, "score": 120.0},
            ]
            await va_mod.run_vip_watch_cycle()
            lvl_events_r2 = [d["event_key"] for d in delivered if d["event_key"].startswith("vip:level:")]
            self.assertEqual(len(lvl_events_r2), 1)
            self.assertTrue(lvl_events_r2[0].startswith("vip:level:comp_watched:u_mix:2:3:"))
            _, snap_r2 = self.store.get_vip_user_snapshot("u_mix")
            self.assertEqual(snap_r2.get("comp_watched"), (3, 250.0))
            self.assertEqual(snap_r2.get("comp_held_only"), (1, 50.0))

            # 第 3 輪：持股查詢恢復 -> comp_watched 不得重發，comp_held_only 應正常補發升級通知
            delivered.clear()
            state["holdings_fail"] = False
            await va_mod.run_vip_watch_cycle()
            lvl_events_r3 = [d["event_key"] for d in delivered if d["event_key"].startswith("vip:level:")]
            self.assertEqual(len(lvl_events_r3), 1)
            self.assertTrue(lvl_events_r3[0].startswith("vip:level:comp_held_only:u_mix:1:2:"))
            _, snap_r3 = self.store.get_vip_user_snapshot("u_mix")
            self.assertEqual(snap_r3.get("comp_watched"), (3, 250.0))
            self.assertEqual(snap_r3.get("comp_held_only"), (2, 120.0))


    async def test_vip_company_snapshot_pruned_despite_unrelated_user_api_failure(self) -> None:
        """其他無關玩家的 VIP 查詢失敗不得阻擋已退訂公司的快照清理，避免該公司重訂時誤報空窗期異動。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        # 玩家 A 訂閱單一公司 comp_keep（其個人 VIP 查詢會失敗），玩家 B 訂閱單一公司 comp_drop
        self.store.bind_account(4401, "u_fail_other", "無關失敗玩家")
        self.store.upsert_vip_alert(6401, 4401, "company", "comp_keep", "保留公司")
        self.store.upsert_vip_alert(6402, 4402, "company", "comp_drop", "退訂公司")

        # 預先為兩家公司建立既有 Lv.5 快照
        self.store.upsert_vip_company_snapshot(
            "comp_keep", [{"userId": "u1", "score": 900.0, "createdAtMs": 1, "rank": 1}], None
        )
        self.store.upsert_vip_company_snapshot(
            "comp_drop", [{"userId": "u2", "score": 900.0, "createdAtMs": 1, "rank": 1}], None
        )

        # 玩家 B 退訂 comp_drop（此時仍有一個廣域訂閱者 u_broad_fail 但其快照只含 comp_broad）
        self.store.bind_account(4403, "u_broad_fail", "廣域失敗玩家")
        self.store.upsert_vip_alert(6403, 4403, "all_vip")
        self.store.replace_vip_user_snapshot("u_broad_fail", {"comp_broad": (5, 950.0)})
        self.store.upsert_vip_company_snapshot(
            "comp_broad", [{"userId": "u_broad_fail", "score": 950.0, "createdAtMs": 1, "rank": 1}], None
        )
        self.assertTrue(self.store.remove_vip_alert(6402, 4402, "company", "comp_drop"))

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            raise asyncio.TimeoutError(f"vip timeout for {uid}")

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if offset > 0:
                return []
            if level == 5 and cid == "comp_keep":
                return [{"_id": "k1", "userId": "u1", "level": 5, "score": 900.0, "createdAt": {"$date": 1}}]
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(side_effect=lambda cid, use_cache=True: {"_id": cid, "companyName": cid, "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(return_value={"name": "測試玩家"})  # type: ignore[method-assign]

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = AsyncMock(return_value=(object(), "ok"))  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            await va_mod.run_vip_watch_cycle()

        # comp_drop 應已被清理，comp_keep 與失敗廣域玩家既有監察的 comp_broad 應被保留
        self.assertIsNone(self.store.get_vip_company_snapshot("comp_drop"))
        self.assertIsNotNone(self.store.get_vip_company_snapshot("comp_keep"))
        self.assertIsNotNone(self.store.get_vip_company_snapshot("comp_broad"))


    async def test_vip_company_snapshot_pruned_per_user_when_holdings_fetch_fails(self) -> None:
        """某位 all_holdings 玩家持股查詢失敗時，僅保護該玩家既有持股公司快照，其餘已退訂公司仍應正常清理。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        self.store.bind_account(4501, "u_hold_fail", "持股玩家")
        self.store.upsert_vip_alert(6501, 4501, "all_holdings")
        self.store.upsert_vip_alert(6502, 4502, "company", "comp_unsub", "退訂公司")

        state = {"holdings_fail": False}

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            return [{"companyId": "comp_held_keep", "level": 2, "score": 100.0}]

        async def _fake_holdings(uid: str, offset: int = 0, limit: int = 500, include_seal: bool = False, use_cache: bool = True):
            if state["holdings_fail"]:
                raise asyncio.TimeoutError("holdings timeout")
            if offset > 0:
                return []
            return [{"companyId": "comp_held_keep"}]

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if offset > 0:
                return []
            if level == 5:
                return [{"_id": f"v5_{cid}", "userId": "u1", "level": 5, "score": 900.0, "createdAt": {"$date": 1}}]
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_account_own_stocks = _fake_holdings  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(side_effect=lambda cid, use_cache=True: {"_id": cid, "companyName": cid, "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(return_value={"name": "持股玩家"})  # type: ignore[method-assign]

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = AsyncMock(return_value=(object(), "ok"))  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪：建立持股快照（comp_held_keep）與 comp_unsub 快照
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(self.store.get_vip_user_holdings_snapshot("u_hold_fail"), {"comp_held_keep"})
            self.assertIsNotNone(self.store.get_vip_company_snapshot("comp_held_keep"))
            self.assertIsNotNone(self.store.get_vip_company_snapshot("comp_unsub"))

            # 退訂 comp_unsub，同時讓 u_hold_fail 的持股查詢失敗
            self.assertTrue(self.store.remove_vip_alert(6502, 4502, "company", "comp_unsub"))
            state["holdings_fail"] = True
            await va_mod.run_vip_watch_cycle()

        # comp_held_keep 受逐使用者保護保留，comp_unsub 則應被正常清理
        self.assertIsNotNone(self.store.get_vip_company_snapshot("comp_held_keep"))
        self.assertIsNone(self.store.get_vip_company_snapshot("comp_unsub"))


    async def test_vip_embed_field_1024_char_limit_and_displayed_only_name_fetch(self) -> None:
        """驗證 Lv.4 威脅與 Lv.5 名單 Embed 欄位嚴格不超過 Discord 1024 字元上限、跳脫名稱括號，且只查詢前 10 位顯示玩家名稱。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        # 1. Embed 欄位長度保護與 Markdown 括號跳脫
        long_threats = [
            {
                "userId": f"uid_long_player_{i:02d}_abcdef1234",
                "old_score": 100.0,
                "new_score": 850.5 + i,
                "delta": 120.25,
                "gap_to_rank7": 15.5,
                "is_new": False,
            }
            for i in range(15)
        ]
        long_names = {t["userId"]: f"超長玩家名稱[測試]{i:02d}_ABCDEFGHIJ" for i, t in enumerate(long_threats)}
        embed = va_mod.build_rank7_lv4_threat_embed(
            company_id="comp_len",
            company_name="長名單公司",
            rank7_user_id="u_r7",
            rank7_player_name="第7名[守門]",
            rank7_score=900.0,
            threats=long_threats,
            player_names=long_names,
        )
        field_val = embed.fields[0].value if hasattr(embed.fields[0], "value") else embed.fields[0]["value"]
        self.assertLessEqual(len(field_val), 1024)
        self.assertIn("…另有", field_val)
        self.assertIn("\\[測試\\]", field_val)

        # 2. 超過 10 位 Lv.4 威脅時，僅解析前 10 位顯示玩家與第 7 名名稱
        self.store.bind_account(4601, "u_r7_cap", "守門員")
        self.store.upsert_vip_alert(6601, 4601, "company", "comp_cap", "查名上限公司")
        lv5_rows = [
            {"_id": f"c5_{i}", "userId": ("u_r7_cap" if i == 7 else f"u_top{i}"), "level": 5, "score": 1000.0 - i * 5.0, "createdAt": {"$date": i}}
            for i in range(1, 8)
        ]
        lv4_phase = {"step": 1}
        fetched_name_uids: list[str] = []

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            return [{"companyId": "comp_cap", "level": 5, "score": 965.0}]

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if level == 5:
                return list(lv5_rows) if offset == 0 else []
            if level == 4:
                all_rows = [
                    {
                        "_id": f"c4_{i}",
                        "userId": f"u_t{i:02d}",
                        "level": 4,
                        "score": (500.0 if lv4_phase["step"] == 1 else 600.0 + (20 - i)),
                        "createdAt": {"$date": 100 + i},
                    }
                    for i in range(15)
                ]
                return all_rows[offset : offset + 10]
            return []

        async def _fake_user_info(uid: str, use_cache: bool = True):
            fetched_name_uids.append(uid)
            return {"name": f"名_{uid}"}

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(return_value={"_id": "comp_cap", "companyName": "查名上限公司", "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = _fake_user_info  # type: ignore[method-assign]

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = AsyncMock(return_value=(object(), "ok"))  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            await va_mod.run_vip_watch_cycle()
            lv4_phase["step"] = 2
            await va_mod.run_vip_watch_cycle()

        # 15 位威脅中只應查前 10 位（u_r7_cap 已有綁定名稱不需查）
        self.assertEqual(len(fetched_name_uids), 10)
        self.assertNotIn("u_t14", fetched_name_uids)


    async def test_vip_empty_response_requires_two_consecutive_cycles_and_cname_escaped(self) -> None:
        """舊快照非空而回傳空回應時，第 1 輪應保留舊快照不發誤報，連續第 2 輪仍為空才採信；公司名稱亦應跳脫連結括號。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        # 1. 公司名稱 Markdown 連結括號跳脫
        p_embed = va_mod.build_personal_vip_change_embed(
            company_id="comp_md",
            company_name="[點擊](https://evil.example)",
            acgn_user_id="u_md",
            player_name="玩家A",
            change={"kind": "upgrade", "old_level": 4, "new_level": 5, "old_score": 800.0, "new_score": 950.0},
        )
        self.assertIn("\\[點擊\\]", p_embed.description or "")

        # 2. 單次空回應防呆 + 連續第二次空回應才採信
        va_mod._empty_confirm_streak.clear()
        self.store.bind_account(4701, "u_empty_guard", "防呆玩家")
        self.store.upsert_vip_alert(6701, 4701, "company", "comp_eg", "防呆公司")

        state = {
            "titles": [{"companyId": "comp_eg", "level": 5, "score": 950.0}],
            "lv5": [{"_id": "eg1", "userId": "u_empty_guard", "level": 5, "score": 950.0, "createdAt": {"$date": 1}}],
        }

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            return list(state["titles"])

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if offset > 0:
                return []
            if level == 5:
                return list(state["lv5"])
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(return_value={"_id": "comp_eg", "companyName": "防呆公司", "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(return_value={"name": "防呆玩家"})  # type: ignore[method-assign]

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪：建立非空基線
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])

            # 第 2 輪：模擬單次空回應 -> 必須略過且保留舊快照，零誤報
            state["titles"] = []
            state["lv5"] = []
            stats_e1 = await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            self.assertGreaterEqual(stats_e1["errors"], 2)
            self.assertEqual(self.store.get_vip_user_snapshot("u_empty_guard")[1], {"comp_eg": (5, 950.0)})
            self.assertEqual(len(self.store.get_vip_company_snapshot("comp_eg").lv5_entries), 1)

            # 第 3 輪：連續第二次仍為空 -> 確認為真實變動，正常通知並更新快照
            await va_mod.run_vip_watch_cycle()
            ev_keys = [d["event_key"] for d in delivered]
            self.assertTrue(any(k.startswith("vip:lv5:comp_eg:") for k in ev_keys))
            self.assertTrue(any(k.startswith("vip:level:comp_eg:u_empty_guard:5:0:") for k in ev_keys))
            self.assertEqual(self.store.get_vip_user_snapshot("u_empty_guard")[1], {})
            self.assertEqual(self.store.get_vip_company_snapshot("comp_eg").lv5_entries, [])


    async def test_vip_empty_streak_resets_on_api_failure(self) -> None:
        """空回應 → API 查詢失敗 → 空回應：API 失敗必須重置 streak，第三次空回應不得觸發確認，須再連續一次空回應才確認。"""
        from unittest.mock import AsyncMock, patch

        import acgnbot.vip_alerts as va_mod

        va_mod._empty_confirm_streak.clear()
        self.store.bind_account(4801, "u_streak", "重置玩家")
        self.store.upsert_vip_alert(6801, 4801, "company", "comp_st", "重置公司")

        state = {
            "fail": False,
            "titles": [{"companyId": "comp_st", "level": 5, "score": 950.0}],
            "lv5": [{"_id": "st1", "userId": "u_streak", "level": 5, "score": 950.0, "createdAt": {"$date": 1}}],
        }

        async def _fake_titles(uid: str, max_pages: int = 5, use_cache: bool = True):
            if state["fail"]:
                raise asyncio.TimeoutError("vip timeout")
            return list(state["titles"])

        async def _fake_vips(cid: str, level: int | None = None, offset: int = 0, use_cache: bool = True):
            if offset > 0:
                return []
            if level == 5:
                if state["fail"]:
                    raise RuntimeError("lv5 error")
                return list(state["lv5"])
            return []

        api = bot_mod.ACGNStockClient.__new__(bot_mod.ACGNStockClient)
        api.get_user_vip_titles = _fake_titles  # type: ignore[method-assign]
        api.get_company_vips = _fake_vips  # type: ignore[method-assign]
        api.get_company_detail = AsyncMock(return_value={"_id": "comp_st", "companyName": "重置公司", "capital": 500_000})  # type: ignore[method-assign]
        api.get_user_info_http = AsyncMock(return_value={"name": "重置玩家"})  # type: ignore[method-assign]

        delivered: list[dict] = []

        async def _fake_deliver(event_key: str, ch_id: int, **kwargs):
            delivered.append({"event_key": event_key, "channel_id": ch_id, **kwargs})
            return (object(), "ok")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.api = api
        bot_inst.realtime = None
        bot_inst.company_catalog = []
        bot_inst.blacklisted_user_ids = set()
        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(va_mod, "bot", bot_inst):
            # 第 1 輪：建立基線
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])

            # 第 2 輪：空回應（streak=1）
            state["titles"] = []
            state["lv5"] = []
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])

            # 第 3 輪：API 失敗 -> 必須清空 streak
            state["fail"] = True
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            self.assertNotIn("user_vip:u_streak", va_mod._empty_confirm_streak)
            self.assertNotIn("company_lv5:comp_st", va_mod._empty_confirm_streak)

            # 第 4 輪：再次空回應 -> streak 應從 1 重新起算，仍不可觸發通知或覆寫快照
            state["fail"] = False
            await va_mod.run_vip_watch_cycle()
            self.assertEqual(delivered, [])
            self.assertEqual(self.store.get_vip_user_snapshot("u_streak")[1], {"comp_st": (5, 950.0)})
            self.assertEqual(len(self.store.get_vip_company_snapshot("comp_st").lv5_entries), 1)

            # 第 5 輪：真正連續第 2 次成功取得空回應 -> 才確認通知與更新快照
            await va_mod.run_vip_watch_cycle()
            ev_keys = [d["event_key"] for d in delivered]
            self.assertTrue(any(k.startswith("vip:lv5:comp_st:") for k in ev_keys))
            self.assertTrue(any(k.startswith("vip:level:comp_st:u_streak:5:0:") for k in ev_keys))


    async def test_ddp_disconnect_notice_dedup_until_reconnected(self) -> None:
        """同一輪 DDP 斷線期間無論重試失敗幾次，皆只發送首次斷線警報；待 reconnected 恢復後才重置並允許下一次斷線再告警。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        self.store.set_meta("interval_ddp_disconnect_grace_sec", "0")
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        sent_titles: list[str] = []

        async def _fake_send(embed):
            sent_titles.append(str(embed.title))
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        # 同一輪斷線連續觸發 3 次（含跨過舊版 60 秒門檻）-> 只應發 1 次警報
        await bot_inst._on_realtime_connection_state("disconnected", "keepalive ping timeout", 1.0)
        bot_inst._last_ddp_disconnect_notice_ts -= 600.0
        await bot_inst._on_realtime_connection_state("disconnected", "timed out during opening handshake", 16.0)
        await bot_inst._on_realtime_connection_state("disconnected", "timed out during opening handshake", 30.0)
        self.assertEqual(sent_titles, ["⚠️ [系統警報] DDP 即時長連線中斷"])

        # 恢復連線 -> 發送綠色恢復通知並重置狀態
        await bot_inst._on_realtime_connection_state("reconnected", None, 620.0)
        self.assertEqual(bot_inst._last_ddp_disconnect_notice_ts, 0.0)
        self.assertEqual(
            sent_titles,
            [
                "⚠️ [系統警報] DDP 即時長連線中斷",
                "✅ [系統恢復] DDP 即時長連線已恢復",
            ],
        )

        # 下一次新斷線 -> 應能再次發送首報
        await bot_inst._on_realtime_connection_state("disconnected", "connection closed", 1.0)
        self.assertEqual(len(sent_titles), 3)
        self.assertEqual(sent_titles[-1], "⚠️ [系統警報] DDP 即時長連線中斷")


    async def test_ddp_disconnect_latch_resets_when_reconnected_while_notify_disabled(self) -> None:
        """恢復連線當下若系統通知暫時停用，仍必須重置斷線去重旗標；之後重新啟用通知並再次斷線時應正常告警。"""
        from types import SimpleNamespace

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        self.store.set_meta("interval_ddp_disconnect_grace_sec", "0")
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_notice_in_flight = False
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        notify_enabled = {"on": True}
        bot_inst.get_system_notify_config = (  # type: ignore[method-assign]
            lambda: ({"channel_id": 9001, "owner_id": 123, "enabled": True} if notify_enabled["on"] else None)
        )
        sent_titles: list[str] = []

        async def _fake_send(embed):
            sent_titles.append(str(embed.title))
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        # 第一次斷線（通知啟用）-> 發送首報並鎖定
        await bot_inst._on_realtime_connection_state("disconnected", "timeout", 1.0)
        self.assertEqual(len(sent_titles), 1)
        self.assertGreater(bot_inst._last_ddp_disconnect_notice_ts, 0.0)

        # 停用通知期間恢復連線 -> 不發恢復訊息，但必須重置去重旗標
        notify_enabled["on"] = False
        await bot_inst._on_realtime_connection_state("reconnected", None, 120.0)
        self.assertEqual(len(sent_titles), 1)
        self.assertEqual(bot_inst._last_ddp_disconnect_notice_ts, 0.0)

        # 重新啟用通知後發生第二次斷線 -> 必須正常發送警報
        notify_enabled["on"] = True
        await bot_inst._on_realtime_connection_state("disconnected", "connection reset", 1.0)
        self.assertEqual(len(sent_titles), 2)

    async def test_ddp_disconnect_retries_after_failed_delivery_then_latches(self) -> None:
        """首次斷線警報發送失敗（回傳 False）時不應永久鎖定，須於退避後重試直到成功送出一次，之後再鎖定。"""
        from types import SimpleNamespace

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        self.store.set_meta("interval_ddp_disconnect_grace_sec", "0")
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_notice_in_flight = False
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        outcomes = [False, True, True]
        attempts: list[bool] = []

        async def _fake_send(embed):
            ok = outcomes.pop(0)
            attempts.append(ok)
            return ok

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        # 第 1 次發送失敗 -> 不鎖定 _last_ddp_disconnect_notice_ts，且 60 秒內不立即洗重試
        await bot_inst._on_realtime_connection_state("disconnected", "timeout 1", 1.0)
        self.assertEqual(attempts, [False])
        self.assertEqual(bot_inst._last_ddp_disconnect_notice_ts, 0.0)
        await bot_inst._on_realtime_connection_state("disconnected", "timeout 2", 2.0)
        self.assertEqual(attempts, [False])

        # 過了退避時間重試成功 -> 鎖定，後續斷線不再發送
        bot_inst._last_ddp_disconnect_retry_ts -= 65.0
        await bot_inst._on_realtime_connection_state("disconnected", "timeout 3", 30.0)
        self.assertEqual(attempts, [False, True])
        self.assertGreater(bot_inst._last_ddp_disconnect_notice_ts, 0.0)
        await bot_inst._on_realtime_connection_state("disconnected", "timeout 4", 30.0)
        self.assertEqual(attempts, [False, True])


    async def test_ddp_stale_inflight_disconnect_does_not_relatch_after_recovery(self) -> None:
        """舊斷線警報尚在 await 發送期間若已恢復連線，舊回呼完成後不得重新鎖定狀態，亦不得阻擋新一輪斷線告警。"""
        from types import SimpleNamespace

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        self.store.set_meta("interval_ddp_disconnect_grace_sec", "0")
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_generation = 0
        bot_inst._ddp_disconnect_in_flight_gen = None
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        first_started = asyncio.Event()
        release_first = asyncio.Event()
        sent_titles: list[str] = []

        async def _fake_send(embed):
            title = str(embed.title)
            if title == "⚠️ [系統警報] DDP 即時長連線中斷" and not first_started.is_set():
                first_started.set()
                await release_first.wait()
            sent_titles.append(title)
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        # 1. 第一輪斷線開始發送警報並暫停在 await
        t1 = asyncio.create_task(
            bot_inst._on_realtime_connection_state("disconnected", "outage 1", 1.0)
        )
        await first_started.wait()

        # 2. 尚未完成前即已恢復連線 -> 遞增世代並重置狀態
        await bot_inst._on_realtime_connection_state("reconnected", None, 2.0)
        self.assertEqual(bot_inst._last_ddp_disconnect_notice_ts, 0.0)

        # 3. 釋放第一輪過期回呼 -> 不得重新鎖定新世代的 _last_ddp_disconnect_notice_ts
        release_first.set()
        await t1
        self.assertEqual(bot_inst._last_ddp_disconnect_notice_ts, 0.0)

        # 4. 第二輪新斷線 -> 必須正常發送警報並鎖定
        await bot_inst._on_realtime_connection_state("disconnected", "outage 2", 1.0)
        self.assertGreater(bot_inst._last_ddp_disconnect_notice_ts, 0.0)
        self.assertEqual(sent_titles.count("⚠️ [系統警報] DDP 即時長連線中斷"), 2)

    async def test_ddp_disconnect_grace_period_suppresses_transient_disconnect_and_recovery(self) -> None:
        """預設 30 秒寬限期內若自動重連恢復，應靜音不發斷線警報與恢復通知，並取消待執行計時任務。"""
        from types import SimpleNamespace

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_generation = 0
        bot_inst._ddp_disconnect_in_flight_gen = None
        bot_inst._ddp_disconnect_grace_task = None
        bot_inst._ddp_disconnect_grace_gen = None
        bot_inst._ddp_disconnect_started_mono = 0.0
        bot_inst._ddp_disconnect_latest_reason = ""
        bot_inst._ddp_disconnect_latest_retry_sec = 0.0
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        sent_titles: list[str] = []

        async def _fake_send(embed):
            sent_titles.append(str(embed.title))
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        # 預設寬限期應為 30 秒
        self.assertEqual(bot_inst.get_current_intervals()["ddp_disconnect_grace_sec"], 30)

        # 觸發短暫斷線（含連續兩次斷線事件）-> 尚未超過 30 秒，不得發送通知，且僅啟動單一計時任務
        await bot_inst._on_realtime_connection_state("disconnected", "proxy recycle 1", 1.0)
        task1 = bot_inst._ddp_disconnect_grace_task
        self.assertIsNotNone(task1)
        await bot_inst._on_realtime_connection_state("disconnected", "proxy recycle 2", 2.0)
        self.assertIs(bot_inst._ddp_disconnect_grace_task, task1)
        self.assertEqual(sent_titles, [])

        # 寬限期內快速重連 -> 取消計時任務且不發恢復通知
        await bot_inst._on_realtime_connection_state("reconnected", None, 1.5)
        await asyncio.sleep(0)
        self.assertIsNone(bot_inst._ddp_disconnect_grace_task)
        assert task1 is not None
        self.assertTrue(task1.cancelled() or task1.done())
        self.assertEqual(sent_titles, [])

    async def test_ddp_disconnect_grace_period_alerts_after_expiry_and_pairs_recovery(self) -> None:
        """持續斷線超過寬限期後應發送斷線警報（帶最新原因），後續重連時才成對發送恢復通知。"""
        from types import SimpleNamespace
        from unittest.mock import patch

        self.store.set_meta("interval_ddp_disconnect_grace_sec", "30")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_generation = 0
        bot_inst._ddp_disconnect_in_flight_gen = None
        bot_inst._ddp_disconnect_grace_task = None
        bot_inst._ddp_disconnect_grace_gen = None
        bot_inst._ddp_disconnect_started_mono = 0.0
        bot_inst._ddp_disconnect_latest_reason = ""
        bot_inst._ddp_disconnect_latest_retry_sec = 0.0
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        sent_embeds: list[tuple[str, str]] = []

        async def _fake_send(embed):
            field_vals = " ".join(str(f["value"] if isinstance(f, dict) else f.value) for f in getattr(embed, "fields", []))
            sent_embeds.append((str(embed.title), field_vals))
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        gate = asyncio.Event()
        sleep_started = asyncio.Event()
        real_sleep = asyncio.sleep

        async def _gated_sleep(sec: float) -> None:
            if sec >= 1.0:
                sleep_started.set()
                await gate.wait()
                return
            await real_sleep(sec)

        with patch.object(bot_mod.asyncio, "sleep", side_effect=_gated_sleep):
            await bot_inst._on_realtime_connection_state("disconnected", "initial drop", 5.0)
            await sleep_started.wait()
            # 寬限期間更新最新斷線原因
            await bot_inst._on_realtime_connection_state("disconnected", "handshake timeout", 15.0)
            self.assertEqual(sent_embeds, [])

            # 寬限期到期 -> 發出斷線警報並帶入最新斷線原因
            task = bot_inst._ddp_disconnect_grace_task
            gate.set()
            assert task is not None
            await task

        self.assertEqual(len(sent_embeds), 1)
        self.assertEqual(sent_embeds[0][0], "⚠️ [系統警報] DDP 即時長連線中斷")
        self.assertIn("handshake timeout", sent_embeds[0][1])
        self.assertGreater(bot_inst._last_ddp_disconnect_notice_ts, 0.0)

        # 後續重連 -> 因為本輪確實發過斷線警報，成對發送恢復通知
        await bot_inst._on_realtime_connection_state("reconnected", None, 45.0)
        self.assertEqual(len(sent_embeds), 2)
        self.assertEqual(sent_embeds[1][0], "✅ [系統恢復] DDP 即時長連線已恢復")

    async def test_ddp_disconnect_grace_sec_config_and_set_intervals_command(self) -> None:
        """驗證 DDP_DISCONNECT_GRACE_SEC 預設 30 秒、區間夾限 0~300 秒與 /set_intervals 指令設定。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        self.assertEqual(bot_mod.DDP_DISCONNECT_GRACE_SEC, 30)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.scheduled_push_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.refresh_company_catalog_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.refresh_rank_users_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.vip_watch_loop = SimpleNamespace(change_interval=lambda **kw: None)

        self.assertEqual(bot_inst.get_current_intervals()["ddp_disconnect_grace_sec"], 30)
        self.assertEqual(bot_inst.apply_intervals(ddp_disconnect_grace_sec=45)["ddp_disconnect_grace_sec"], 45)
        self.assertEqual(bot_inst.apply_intervals(ddp_disconnect_grace_sec=-10)["ddp_disconnect_grace_sec"], 0)
        self.assertEqual(bot_inst.apply_intervals(ddp_disconnect_grace_sec=999)["ddp_disconnect_grace_sec"], 300)

        cmd_fn = getattr(bot_mod.cmd_set_intervals, "callback", bot_mod.cmd_set_intervals)
        orig_bot = bot_mod.bot
        bot_inst._round_next_wake_ts = None
        bot_inst.is_bot_owner = AsyncMock(return_value=True)
        try:
            bot_mod.bot = bot_inst
            # 1) 超出上限應拒絕
            inter_bad = SimpleNamespace(
                user=SimpleNamespace(id=1),
                response=SimpleNamespace(send_message=AsyncMock()),
            )
            await cmd_fn(inter_bad, ddp_disconnect_grace_sec=301)
            msg_bad = inter_bad.response.send_message.call_args.args[0]
            self.assertIn("0～300", msg_bad)

            # 2) 合法值 20 秒應成功套用並持久化
            inter_ok = SimpleNamespace(
                user=SimpleNamespace(id=1),
                response=SimpleNamespace(send_message=AsyncMock()),
            )
            await cmd_fn(inter_ok, ddp_disconnect_grace_sec=20)
            self.assertEqual(bot_inst.get_current_intervals()["ddp_disconnect_grace_sec"], 20)
            emb = inter_ok.response.send_message.call_args.kwargs["embed"]
            field_map = {(f["name"] if isinstance(f, dict) else f.name): str(f["value"] if isinstance(f, dict) else f.value) for f in emb.fields}
            self.assertEqual(field_map["DDP 斷線通知寬限期"], "`20` 秒")
        finally:
            bot_mod.bot = orig_bot

    async def test_ddp_inflight_disconnect_failure_suppresses_recovery_notice(self) -> None:
        """斷線警報尚在發送期間若恢復連線，且該次斷線警報最終發送失敗，不得發出孤立的恢復通知；成功時則延後成對補發。"""
        from types import SimpleNamespace

        self.store.set_meta("interval_ddp_disconnect_grace_sec", "0")

        for alert_outcome, expect_recovery in ((False, False), (True, True)):
            bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
            bot_inst.store = self.store
            bot_inst._last_ddp_disconnect_notice_ts = 0.0
            bot_inst._last_ddp_disconnect_retry_ts = 0.0
            bot_inst._ddp_disconnect_generation = 0
            bot_inst._ddp_disconnect_in_flight_gen = None
            bot_inst._ddp_disconnect_in_flight_future = None
            bot_inst._ddp_recovery_tasks = set()
            bot_inst._last_ddp_partial_failure_notice_ts = 0.0
            bot_inst._ddp_sync_stalled_alerted = False
            bot_inst._ddp_sync_pending_since_mono = 0.0
            bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
            bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
            bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

            started = asyncio.Event()
            release = asyncio.Event()
            sent_titles: list[str] = []

            async def _fake_send(embed, _outcome=alert_outcome):
                title = str(embed.title)
                if title == "⚠️ [系統警報] DDP 即時長連線中斷":
                    started.set()
                    await release.wait()
                    if _outcome:
                        sent_titles.append(title)
                    return _outcome
                sent_titles.append(title)
                return True

            bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

            t_disc = asyncio.create_task(
                bot_inst._on_realtime_connection_state("disconnected", "outage", 5.0)
            )
            await started.wait()

            # 警報尚未完成時收到 reconnected -> 必須先等待警報結果，不可搶先發送恢復通知
            await bot_inst._on_realtime_connection_state("reconnected", None, 2.0)
            self.assertEqual(sent_titles, [])

            release.set()
            await t_disc
            if bot_inst._ddp_recovery_tasks:
                await asyncio.gather(*list(bot_inst._ddp_recovery_tasks))

            if expect_recovery:
                self.assertEqual(
                    sent_titles,
                    [
                        "⚠️ [系統警報] DDP 即時長連線中斷",
                        "✅ [系統恢復] DDP 即時長連線已恢復",
                    ],
                )
            else:
                self.assertEqual(sent_titles, [])

    async def test_ddp_set_intervals_dynamically_reschedules_active_grace_timer(self) -> None:
        """透過 /set_intervals 縮短或延長寬限期時，應即時重建進行中的寬限計時任務。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("interval_ddp_disconnect_grace_sec", "30")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_generation = 0
        bot_inst._ddp_disconnect_in_flight_gen = None
        bot_inst._ddp_disconnect_in_flight_future = None
        bot_inst._ddp_disconnect_grace_task = None
        bot_inst._ddp_disconnect_grace_gen = None
        bot_inst._ddp_disconnect_started_mono = 0.0
        bot_inst._ddp_disconnect_latest_reason = ""
        bot_inst._ddp_disconnect_latest_retry_sec = 0.0
        bot_inst._ddp_recovery_tasks = set()
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._round_next_wake_ts = None
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.is_bot_owner = AsyncMock(return_value=True)
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})
        bot_inst.scheduled_push_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.refresh_company_catalog_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.refresh_rank_users_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.vip_watch_loop = SimpleNamespace(change_interval=lambda **kw: None)

        sent_titles: list[str] = []

        async def _fake_send(embed):
            sent_titles.append(str(embed.title))
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        recorded_delays: list[float] = []
        hold_evt = asyncio.Event()
        real_sleep = asyncio.sleep

        async def _fake_sleep(sec: float) -> None:
            if sec < 1.0:
                await real_sleep(sec)
                return
            recorded_delays.append(sec)
            await hold_evt.wait()

        cmd_fn = getattr(bot_mod.cmd_set_intervals, "callback", bot_mod.cmd_set_intervals)
        orig_bot = bot_mod.bot
        try:
            bot_mod.bot = bot_inst
            with patch.object(bot_mod.asyncio, "sleep", side_effect=_fake_sleep):
                await bot_inst._on_realtime_connection_state("disconnected", "proxy drop", 5.0)
                await asyncio.sleep(0)
                old_task = bot_inst._ddp_disconnect_grace_task
                self.assertIsNotNone(old_task)
                self.assertEqual(len(recorded_delays), 1)
                self.assertGreater(recorded_delays[0], 25.0)

                # 1) 透過 /set_intervals 延長寬限至 120 秒 -> 取消舊任務並重建更長計時
                inter_ext = SimpleNamespace(
                    user=SimpleNamespace(id=1),
                    response=SimpleNamespace(send_message=AsyncMock()),
                )
                await cmd_fn(inter_ext, ddp_disconnect_grace_sec=120)
                await asyncio.sleep(0)
                ext_task = bot_inst._ddp_disconnect_grace_task
                assert old_task is not None and ext_task is not None
                self.assertTrue(old_task.cancelled() or old_task.done())
                self.assertIsNot(ext_task, old_task)
                self.assertEqual(len(recorded_delays), 2)
                self.assertGreater(recorded_delays[1], 110.0)
                self.assertEqual(sent_titles, [])

                # 2) 透過 /set_intervals 縮短寬限至 0 秒 -> 立即觸發斷線警報（不需再等 sleep）
                inter_now = SimpleNamespace(
                    user=SimpleNamespace(id=1),
                    response=SimpleNamespace(send_message=AsyncMock()),
                )
                await cmd_fn(inter_now, ddp_disconnect_grace_sec=0)
                now_task = bot_inst._ddp_disconnect_grace_task
                assert now_task is not None
                await now_task
                self.assertEqual(sent_titles, ["⚠️ [系統警報] DDP 即時長連線中斷"])
        finally:
            bot_mod.bot = orig_bot
            bot_inst._cancel_ddp_disconnect_grace_task()

    async def test_ddp_set_intervals_during_grace_config_read_uses_latest_value(self) -> None:
        """斷線回呼讀取舊寬限期並暫停期間若 /set_intervals 更新設定，恢復後必須套用最新值。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("interval_ddp_disconnect_grace_sec", "30")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_generation = 0
        bot_inst._ddp_disconnect_in_flight_gen = None
        bot_inst._ddp_disconnect_in_flight_future = None
        bot_inst._ddp_disconnect_grace_task = None
        bot_inst._ddp_disconnect_grace_gen = None
        bot_inst._ddp_disconnect_started_mono = 0.0
        bot_inst._ddp_disconnect_latest_reason = ""
        bot_inst._ddp_disconnect_latest_retry_sec = 0.0
        bot_inst._ddp_recovery_tasks = set()
        bot_inst._ddp_disconnect_grace_config_version = 0
        bot_inst._ddp_disconnect_grace_latest_sec = None
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._round_next_wake_ts = None
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.is_bot_owner = AsyncMock(return_value=True)
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})
        bot_inst.scheduled_push_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.refresh_company_catalog_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.refresh_rank_users_loop = SimpleNamespace(change_interval=lambda **kw: None)
        bot_inst.vip_watch_loop = SimpleNamespace(change_interval=lambda **kw: None)

        sent_titles: list[str] = []

        async def _fake_send(embed):
            sent_titles.append(str(embed.title))
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        read_paused = asyncio.Event()
        release_read = asyncio.Event()
        orig_run_db = bot_inst._run_db

        async def _gated_run_db(fn, *args, **kwargs):
            res = await orig_run_db(fn, *args, **kwargs)
            if fn == bot_inst._get_ddp_disconnect_grace_sec:
                read_paused.set()
                await release_read.wait()
            return res

        bot_inst._run_db = _gated_run_db  # type: ignore[method-assign]

        recorded_delays: list[float] = []
        hold_evt = asyncio.Event()
        real_sleep = asyncio.sleep

        async def _fake_sleep(sec: float) -> None:
            if sec < 1.0:
                await real_sleep(sec)
                return
            recorded_delays.append(sec)
            await hold_evt.wait()

        cmd_fn = getattr(bot_mod.cmd_set_intervals, "callback", bot_mod.cmd_set_intervals)
        orig_bot = bot_mod.bot
        try:
            bot_mod.bot = bot_inst
            with patch.object(bot_mod.asyncio, "sleep", side_effect=_fake_sleep):
                # 情境 1：斷線讀到舊值 30 秒後暫停，期間 /set_intervals 改為 0 秒 -> 應立即告警且不建立 30 秒計時器
                t1 = asyncio.create_task(
                    bot_inst._on_realtime_connection_state("disconnected", "race-to-zero", 5.0)
                )
                await read_paused.wait()
                self.assertIsNone(bot_inst._ddp_disconnect_grace_task)
                inter_zero = SimpleNamespace(
                    user=SimpleNamespace(id=1),
                    response=SimpleNamespace(send_message=AsyncMock()),
                )
                await cmd_fn(inter_zero, ddp_disconnect_grace_sec=0)
                release_read.set()
                await t1
                self.assertIsNone(bot_inst._ddp_disconnect_grace_task)
                self.assertEqual(recorded_delays, [])
                self.assertEqual(sent_titles, ["⚠️ [系統警報] DDP 即時長連線中斷"])

                # 情境 2：重連後重設為 30 秒，斷線讀到舊值 30 秒後暫停，期間改為 120 秒 -> 應以 ~120 秒建立計時器
                await bot_inst._on_realtime_connection_state("reconnected", None, 4.0)
                sent_titles.clear()
                self.store.set_meta("interval_ddp_disconnect_grace_sec", "30")
                read_paused.clear()
                release_read.clear()

                t2 = asyncio.create_task(
                    bot_inst._on_realtime_connection_state("disconnected", "race-to-extend", 5.0)
                )
                await read_paused.wait()
                inter_ext = SimpleNamespace(
                    user=SimpleNamespace(id=1),
                    response=SimpleNamespace(send_message=AsyncMock()),
                )
                await cmd_fn(inter_ext, ddp_disconnect_grace_sec=120)
                release_read.set()
                await t2
                await asyncio.sleep(0)
                self.assertIsNotNone(bot_inst._ddp_disconnect_grace_task)
                self.assertEqual(len(recorded_delays), 1)
                self.assertGreater(recorded_delays[0], 110.0)
                self.assertEqual(sent_titles, [])
        finally:
            bot_mod.bot = orig_bot
            bot_inst._cancel_ddp_disconnect_grace_task()

    async def test_ddp_deferred_recovery_suppressed_when_redisconnected_before_old_alert_finishes(self) -> None:
        """恢復連線後若於舊斷線警報完成前立即再次斷線，舊延後恢復通知不得在第二輪斷線後誤發。"""
        from types import SimpleNamespace

        self.store.set_meta("interval_ddp_disconnect_grace_sec", "0")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_generation = 0
        bot_inst._ddp_disconnect_in_flight_gen = None
        bot_inst._ddp_disconnect_in_flight_future = None
        bot_inst._ddp_disconnect_grace_task = None
        bot_inst._ddp_disconnect_grace_gen = None
        bot_inst._ddp_disconnect_started_mono = 0.0
        bot_inst._ddp_disconnect_latest_reason = ""
        bot_inst._ddp_disconnect_latest_retry_sec = 0.0
        bot_inst._ddp_recovery_tasks = set()
        bot_inst._ddp_disconnect_grace_config_version = 0
        bot_inst._ddp_disconnect_grace_latest_sec = None
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "owner_id": 123, "enabled": True}  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        first_started = asyncio.Event()
        release_first = asyncio.Event()
        sent_titles: list[str] = []

        async def _fake_send(embed):
            title = str(embed.title)
            if title == "⚠️ [系統警報] DDP 即時長連線中斷" and not first_started.is_set():
                first_started.set()
                await release_first.wait()
            sent_titles.append(title)
            return True

        bot_inst._send_system_status_notice = _fake_send  # type: ignore[method-assign]

        # 1. 第一輪斷線警報開始發送並暫停
        t1 = asyncio.create_task(
            bot_inst._on_realtime_connection_state("disconnected", "outage 1", 1.0)
        )
        await first_started.wait()

        # 2. 短暫恢復連線 -> 建立延後恢復通知任務
        await bot_inst._on_realtime_connection_state("reconnected", None, 2.0)
        pending_recovery = list(bot_inst._ddp_recovery_tasks)
        self.assertEqual(len(pending_recovery), 1)

        # 3. 舊警報尚未完成前立即再次斷線（0 秒寬限立即送出第二輪斷線警報）
        await bot_inst._on_realtime_connection_state("disconnected", "outage 2", 1.0)
        self.assertEqual(sent_titles, ["⚠️ [系統警報] DDP 即時長連線中斷"])

        # 4. 此時第一輪舊警報才延遲成功 -> 舊延後恢復通知不得送出
        release_first.set()
        await t1
        await asyncio.gather(*pending_recovery, return_exceptions=True)
        await asyncio.sleep(0)
        self.assertEqual(
            sent_titles,
            [
                "⚠️ [系統警報] DDP 即時長連線中斷",
                "⚠️ [系統警報] DDP 即時長連線中斷",
            ],
        )
        self.assertNotIn("✅ [系統恢復] DDP 即時長連線已恢復", sent_titles)

        # 5. 第二輪真正恢復連線 -> 正常發送恢復通知
        await bot_inst._on_realtime_connection_state("reconnected", None, 3.0)
        self.assertEqual(sent_titles[-1], "✅ [系統恢復] DDP 即時長連線已恢復")

    async def test_ddp_direct_recovery_notice_cancelled_when_redisconnected_during_config_read(self) -> None:
        """已成功發送斷線警報後重連，若於恢復通知讀取設定期間再次斷線，不得送出舊恢復通知。"""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        self.store.set_meta("interval_ddp_disconnect_grace_sec", "0")

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._last_ddp_disconnect_notice_ts = 0.0
        bot_inst._last_ddp_disconnect_retry_ts = 0.0
        bot_inst._ddp_disconnect_generation = 0
        bot_inst._ddp_disconnect_in_flight_gen = None
        bot_inst._ddp_disconnect_in_flight_future = None
        bot_inst._ddp_disconnect_grace_task = None
        bot_inst._ddp_disconnect_grace_gen = None
        bot_inst._ddp_disconnect_started_mono = 0.0
        bot_inst._ddp_disconnect_latest_reason = ""
        bot_inst._ddp_disconnect_latest_retry_sec = 0.0
        bot_inst._ddp_recovery_tasks = set()
        bot_inst._ddp_disconnect_grace_config_version = 0
        bot_inst._ddp_disconnect_grace_latest_sec = None
        bot_inst._last_ddp_partial_failure_notice_ts = 0.0
        bot_inst._ddp_sync_stalled_alerted = False
        bot_inst._ddp_sync_pending_since_mono = 0.0
        bot_inst._write_health_status = lambda **kwargs: None  # type: ignore[method-assign]
        bot_inst.get_system_notify_config = lambda: {"channel_id": 9001, "user_id": 0, "enabled": True}  # type: ignore[method-assign]
        bot_inst.realtime = SimpleNamespace(_desired_subs={"c1": ("companyDetail", ["c1"])})

        sent_titles: list[str] = []
        fake_channel = MagicMock(spec=bot_mod.discord.abc.Messageable)

        async def _fake_channel_send(*, content=None, embed=None, allowed_mentions=None):
            if embed is not None:
                sent_titles.append(str(embed.title))

        fake_channel.send = _fake_channel_send
        bot_inst.get_channel = lambda ch_id: fake_channel  # type: ignore[method-assign]

        # 1. 第一輪斷線警報成功送出
        await bot_inst._on_realtime_connection_state("disconnected", "outage 1", 1.0)
        self.assertEqual(sent_titles, ["⚠️ [系統警報] DDP 即時長連線中斷"])
        self.assertGreater(bot_inst._last_ddp_disconnect_notice_ts, 0.0)

        # 2. 開始重連恢復：在 _send_system_status_notice() 內部第二次讀取通知設定時暫停
        pause_on_send_cfg = asyncio.Event()
        release_send_cfg = asyncio.Event()
        cfg_reads_during_recovery = 0
        orig_run_db = bot_inst._run_db

        async def _gated_run_db(fn, *args, **kwargs):
            nonlocal cfg_reads_during_recovery
            res = await orig_run_db(fn, *args, **kwargs)
            if fn == bot_inst.get_system_notify_config:
                cfg_reads_during_recovery += 1
                if cfg_reads_during_recovery == 2:
                    pause_on_send_cfg.set()
                    await release_send_cfg.wait()
            return res

        bot_inst._run_db = _gated_run_db  # type: ignore[method-assign]

        rec_task = asyncio.create_task(
            bot_inst._on_realtime_connection_state("reconnected", None, 2.0)
        )
        await pause_on_send_cfg.wait()

        # 3. 暫停期間 DDP 再次斷線 -> 取消進行中的恢復通知並發送第二輪斷線警報
        await bot_inst._on_realtime_connection_state("disconnected", "outage 2", 1.0)
        release_send_cfg.set()
        await rec_task
        await asyncio.sleep(0)

        self.assertEqual(
            sent_titles,
            [
                "⚠️ [系統警報] DDP 即時長連線中斷",
                "⚠️ [系統警報] DDP 即時長連線中斷",
            ],
        )
        self.assertNotIn("✅ [系統恢復] DDP 即時長連線已恢復", sent_titles)


    async def test_ddp_foundation_changed_triggers_invest_diff_and_alert(self) -> None:
        """DDP foundations changed 事件應比對 invest 陣列並發送新投資／加碼即時通知（含達標人數進度）。"""
        from unittest.mock import AsyncMock

        self.store.upsert_user("u1", "玩家一")
        self.store.upsert_user("u2", "玩家[二]")
        self.store.upsert_foundation_invest_alert(
            channel_id=8101,
            user_id=501,
            foundation_id="fid_live",
            company_name="星辰新創",
            auto_follow_types=["price"],
        )

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._foundation_end_tasks = {}
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1800000000)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append(
                {
                    "event_key": event_key,
                    "ch_id": ch_id,
                    "content": content,
                    "embed": embed,
                    "recipients": list(recipient_user_ids or []),
                }
            )
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]
        orig_found_bot = bot_mod._foundations_mod.bot
        bot_mod._foundations_mod.bot = bot_inst
        try:
            watcher = bot_mod.DDPRealtimeWatcher(
                on_foundation_changed=bot_inst._on_realtime_foundation_changed
            )
            # 1. ready 前的 added 建立初始快照（不觸發通知）
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_live",
                    "fields": {
                        "companyName": "星辰新創",
                        "invest": [{"userId": "u1", "amount": 4096}],
                    },
                }
            )
            watcher._ready_keys.add("foundations")

            # 2. changed：u1 加碼 +1024、u2 新投資 +2048
            await watcher._handle_message(
                {
                    "msg": "changed",
                    "collection": "foundations",
                    "id": "fid_live",
                    "fields": {
                        "invest": [
                            {"userId": "u1", "amount": 5120},
                            {"userId": "u2", "amount": 2048},
                        ]
                    },
                }
            )
            # 取出並執行佇列中的回呼
            coro = watcher._callback_queue.get_nowait()
            await coro
        finally:
            bot_mod._foundations_mod.bot = orig_found_bot

        self.assertEqual(len(delivered), 1)
        item = delivered[0]
        self.assertEqual(item["ch_id"], 8101)
        self.assertEqual(item["recipients"], [501])
        self.assertTrue(item["event_key"].startswith("foundation_invest:fid_live:"))
        embed = item["embed"]
        self.assertIn("星辰新創", embed.title)
        field_vals = " ".join(f"{f['name'] if isinstance(f, dict) else f.name} {f['value'] if isinstance(f, dict) else f.value}" for f in embed.fields)
        self.assertIn("+$2,048", field_vals)
        self.assertIn("+$1,024", field_vals)
        self.assertIn(r"玩家\[二\]", field_vals)
        self.assertIn("還差 `3` 位達標", field_vals)

    async def test_foundation_invest_settlement_auto_follow_and_cleanup(self) -> None:
        """新創上市應自動建立勾選的公司訂閱（含 0 選與黑名單排除）並清理追蹤；失敗應清理追蹤並通知。"""
        from unittest.mock import AsyncMock

        # 上市情境：501 勾選全四項、502 勾選 0 項、503 在黑名單中
        self.store.upsert_foundation_invest_alert(8201, 501, "fid_ok", "成功新創", ["price", "order", "trade", "vip"])
        self.store.upsert_foundation_invest_alert(8201, 502, "fid_ok", "成功新創", [])
        self.store.upsert_foundation_invest_alert(8201, 503, "fid_ok", "成功新創", ["price"])

        # 失敗情境：601 追蹤失敗新創，且有一筆尚未送出的 pending 投資通知
        self.store.upsert_foundation_invest_alert(8202, 601, "fid_fail", "失敗新創", ["price"])
        self.store.mark_notification_delivery(
            "foundation_invest:fid_fail:stale1",
            8202,
            "pending",
            payload_json='{"content": "stale", "recipient_user_ids": [601]}',
            retry_delay_sec=0.0,
        )

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = {503}
        bot_inst._owner_ids = set()
        bot_inst.sync_realtime_watchers = AsyncMock()
        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id, "embed": embed, "recipients": list(recipient_user_ids or [])})
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        # 0. unknown 狀態不得清除任何訂閱
        await bot_inst._handle_foundation_invest_settlement(
            "fid_fail",
            cname="失敗新創",
            outcome="unknown",
            company=None,
            picture="",
            end_ts=1800000000,
        )
        self.assertEqual(len(self.store.list_foundation_invest_alerts_by_foundation("fid_fail")), 1)
        self.assertTrue(self.store.has_pending_delivery("foundation_invest:fid_fail:stale1"))

        # 1. 成功上市
        await bot_inst._handle_foundation_invest_settlement(
            "fid_ok",
            cname="成功新創",
            outcome="success",
            company={"_id": "fid_ok", "companyName": "成功新創", "lastPrice": 128, "listPrice": 128},
            picture="",
            end_ts=1800000000,
        )
        # 501 應獲得 4 項公司訂閱，502 與黑名單 503 皆不應建立公司訂閱
        self.assertEqual([a.user_id for a in self.store.list_channel_price_alerts(8201)], [501])
        self.assertEqual([o.user_id for o in self.store.list_channel_order_alerts(8201)], [501])
        self.assertEqual([t.user_id for t in self.store.list_channel_trade_alerts(8201)], [501])
        self.assertEqual([(v.user_id, v.scope, v.company_id) for v in self.store.list_channel_vip_alerts(8201)], [(501, "company", "fid_ok")])
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_ok"), [])
        bot_inst.sync_realtime_watchers.assert_awaited_once()
        self.assertEqual(delivered[0]["event_key"], "foundation_autofollow:fid_ok:success")
        self.assertEqual(delivered[0]["recipients"], [501, 502])

        # 2. 募資失敗
        await bot_inst._handle_foundation_invest_settlement(
            "fid_fail",
            cname="失敗新創",
            outcome="failed",
            company=None,
            picture="",
            end_ts=1800000000,
        )
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_fail"), [])
        self.assertFalse(self.store.has_pending_delivery("foundation_invest:fid_fail:stale1"))
        self.assertEqual(self.store.list_channel_price_alerts(8202), [])
        self.assertEqual(delivered[1]["event_key"], "foundation_autofollow:fid_fail:failed")
        self.assertEqual(delivered[1]["recipients"], [601])

    async def test_foundation_threshold_progress_and_subscriptions_ui(self) -> None:
        """驗證新創預覽與清單皆顯示達標人數進度、詳情面板含一鍵追蹤按鈕、設定選單允許 0 選與訂閱面板顯示。"""
        from unittest.mock import AsyncMock

        f_under = {
            "_id": "fid_u",
            "companyName": "未達標新創",
            "founder": "u1",
            "invest": [{"userId": "u1", "amount": 4096}, {"userId": "u2", "amount": 2048}],
        }
        f_met = {
            "_id": "fid_m",
            "companyName": "已達標新創",
            "founder": "u1",
            "invest": [{"userId": f"u{i}", "amount": 1000} for i in range(1, 6)],
        }
        emb_u = bot_mod.build_foundation_preview_embed(f_under, "創立者")
        emb_m = bot_mod.build_foundation_preview_embed(f_met, "創立者")
        self.assertIn("還差 `3` 位達標", " ".join(str(f["value"] if isinstance(f, dict) else f.value) for f in emb_u.fields))
        self.assertIn("✅ 已達創立門檻", " ".join(str(f["value"] if isinstance(f, dict) else f.value) for f in emb_m.fields))

        # 詳情模式 FoundationBrowserView 須附帶「🔔 追蹤此新創投資」按鈕
        browser_view = bot_mod.FoundationBrowserView([f_under, f_met], {"u1": "創立者"}, selected_fid="fid_u")
        btn_labels = [getattr(c, "label", "") for c in browser_view.children]
        self.assertIn("🔔 追蹤此新創投資", btn_labels)

        # FoundationInvestSetupView 的多選單必須允許 min_values=0（可不勾選自動轉追蹤）
        setup_view = bot_mod.FoundationInvestSetupView(
            channel_id=8301,
            owner_id=701,
            foundation_id="fid_u",
            company_name="未達標新創",
            foundation=f_under,
            current_auto_follow=(),
            is_existing=False,
        )
        selects = [c for c in setup_view.children if isinstance(c, bot_mod.discord.ui.Select)]
        self.assertEqual(len(selects), 1)
        self.assertEqual(selects[0].min_values, 0)
        self.assertEqual(selects[0].max_values, 4)

        # /subscriptions 與 build_unsubscribe_options 納入新創投資追蹤
        self.store.upsert_foundation_invest_alert(8301, 701, "fid_u", "未達標新創", ["price", "vip"])
        sub_emb = bot_mod.build_subscriptions_embed(self.store, 8301)
        self.assertTrue(any("新創投資追蹤" in str(f["name"] if isinstance(f, dict) else f.name) for f in sub_emb.fields))
        opts = bot_mod.build_unsubscribe_options(self.store, 8301, 701, category="foundation_invest")
        self.assertEqual([o.value for o in opts], ["finvest:fid_u"])

    async def test_foundation_settlement_api_failure_recovery_and_confirmed_fail(self) -> None:
        """P1 整合回歸：API 連續失敗時必須判定為 unknown 並保留訂閱；重試後恢復成功須自動轉追蹤；僅確認未成立才清除。"""
        from unittest.mock import AsyncMock, patch

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst._foundation_end_tasks = {}
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst.is_closed = lambda: False
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst._upsert_company_in_catalog = lambda company: None
        bot_inst._refresh_company_catalog_once = AsyncMock()
        removed_tracked: list[str] = []
        bot_inst._remove_tracked_foundation = lambda fid: removed_tracked.append(fid)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id, "recipients": list(recipient_user_ids or [])})
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        # 情境 A：API 連續 4 次都失敗 -> outcome=unknown，保留投資追蹤、pending 與 tracked foundation
        self.store.upsert_foundation_invest_alert(8401, 711, "fid_outage", "斷線新創", ["price"])
        self.store.mark_notification_delivery(
            "foundation_invest:fid_outage:keep1",
            8401,
            "pending",
            payload_json='{"content": "keep", "recipient_user_ids": [711]}',
            retry_delay_sec=0.0,
        )

        async def _always_err(*args, **kwargs):
            raise RuntimeError("upstream API 503")

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_always_err,
            get_foundation_list=_always_err,
        )
        with patch("bot.asyncio.sleep", new=AsyncMock()):
            await bot_inst._wait_and_check_foundation_result(
                "fid_outage",
                {"companyName": "斷線新創", "founder": "u1", "end_ts": 1, "picture": ""},
            )
        self.assertEqual(len(self.store.list_foundation_invest_alerts_by_foundation("fid_outage")), 1)
        self.assertTrue(self.store.has_pending_delivery("foundation_invest:fid_outage:keep1"))
        self.assertNotIn("fid_outage", removed_tracked)
        self.assertEqual(delivered, [])
        rescheduled_outage = bot_inst._foundation_end_tasks.pop("fid_outage", None)
        self.assertIsNotNone(rescheduled_outage)
        rescheduled_outage.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await rescheduled_outage

        # 情境 B：第 1 次查詢失敗，第 2 次 API 恢復並查到已上市 -> 自動轉追蹤並清理
        self.store.upsert_foundation_invest_alert(8402, 712, "fid_recover", "恢復新創", ["price", "trade"])
        attempts = {"company": 0}

        async def _recover_company(fid: str, use_cache: bool = False):
            attempts["company"] += 1
            if attempts["company"] == 1:
                raise RuntimeError("transient timeout")
            return {"_id": fid, "companyName": "恢復新創", "lastPrice": 256, "listPrice": 256}

        async def _flaky_list(keyword: str = "", offset: int = 0, use_cache: bool = False):
            raise RuntimeError("list temporarily unavailable")

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_recover_company,
            get_foundation_list=_flaky_list,
        )
        with patch("bot.asyncio.sleep", new=AsyncMock()):
            await bot_inst._wait_and_check_foundation_result(
                "fid_recover",
                {"companyName": "恢復新創", "founder": "u1", "end_ts": 1, "picture": ""},
            )
        self.assertEqual(attempts["company"], 2)
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_recover"), [])
        self.assertEqual([a.user_id for a in self.store.list_channel_price_alerts(8402)], [712])
        self.assertEqual([t.user_id for t in self.store.list_channel_trade_alerts(8402)], [712])
        self.assertIn("fid_recover", removed_tracked)
        self.assertEqual(delivered[-1]["event_key"], "foundation_autofollow:fid_recover:success")

        # 情境 C：兩次查詢皆成功，確認未上市且已自盤面移除 -> 判定 failed 並清理
        self.store.upsert_foundation_invest_alert(8403, 713, "fid_real_fail", "真失敗新創", ["price"])
        self.store.mark_notification_delivery(
            "foundation_invest:fid_real_fail:drop1",
            8403,
            "pending",
            payload_json='{"content": "drop", "recipient_user_ids": [713]}',
            retry_delay_sec=0.0,
        )

        async def _confirmed_none(fid: str, use_cache: bool = False):
            return None

        async def _confirmed_empty(keyword: str = "", offset: int = 0, use_cache: bool = False):
            return []

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_confirmed_none,
            get_foundation_list=_confirmed_empty,
        )
        with patch("bot.asyncio.sleep", new=AsyncMock()):
            await bot_inst._wait_and_check_foundation_result(
                "fid_real_fail",
                {"companyName": "真失敗新創", "founder": "u1", "end_ts": 1, "picture": ""},
            )
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_real_fail"), [])
        self.assertFalse(self.store.has_pending_delivery("foundation_invest:fid_real_fail:drop1"))
        self.assertIn("fid_real_fail", removed_tracked)
        self.assertEqual(delivered[-1]["event_key"], "foundation_autofollow:fid_real_fail:failed")

    async def test_foundation_invest_changed_serializes_order_per_foundation(self) -> None:
        """P2 回歸：同一新創連續兩筆投資異動即使第一筆查名較慢，通知仍必須按 DDP 接收順序送出。"""
        from unittest.mock import AsyncMock, patch

        self.store.upsert_foundation_invest_alert(8501, 721, "fid_seq", "順序新創", [])

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._foundation_end_tasks = {}
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1800000000)

        first_entered = asyncio.Event()
        release_first = asyncio.Event()
        delivered_order: list[str] = []

        async def _slow_for_u1(uids: set[str]) -> dict[str, str]:
            if "u1" in uids:
                first_entered.set()
                await release_first.wait()
                return {"u1": "一號玩家"}
            return {"u2": "二號玩家"}

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            field_text = " ".join(str(f["value"] if isinstance(f, dict) else f.value) for f in embed.fields)
            delivered_order.append(field_text)
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        old_0 = [{"userId": "u0", "amount": 1000}]
        doc_1 = {
            "_id": "fid_seq",
            "companyName": "順序新創",
            "invest": [{"userId": "u0", "amount": 1000}, {"userId": "u1", "amount": 2000}],
        }
        doc_2 = {
            "_id": "fid_seq",
            "companyName": "順序新創",
            "invest": [
                {"userId": "u0", "amount": 1000},
                {"userId": "u1", "amount": 2000},
                {"userId": "u2", "amount": 3000},
            ],
        }

        with patch("bot._resolve_foundation_user_names", side_effect=_slow_for_u1):
            t1 = asyncio.create_task(bot_inst._on_realtime_foundation_changed(doc_1, old_0))
            await first_entered.wait()
            # 第二筆在第一筆阻塞期間進入，不得搶先送出
            t2 = asyncio.create_task(bot_inst._on_realtime_foundation_changed(doc_2, doc_1["invest"]))
            await asyncio.sleep(0.05)
            self.assertEqual(delivered_order, [])
            release_first.set()
            await asyncio.gather(t1, t2)

        self.assertEqual(len(delivered_order), 2)
        self.assertIn("一號玩家", delivered_order[0])
        self.assertIn("+$2,000", delivered_order[0])
        self.assertIn("二號玩家", delivered_order[1])
        self.assertIn("+$3,000", delivered_order[1])

    async def test_foundation_duplicate_user_invest_records_counted_uniquely(self) -> None:
        """P2 回歸：若 invest 陣列含同一玩家多筆紀錄，人數與門檻進度須以唯一 userId 計算並與異動比對一致。"""
        from unittest.mock import AsyncMock

        dup_invest = [
            {"userId": "u1", "amount": 1000},
            {"userId": "u1", "amount": 2000},
            {"userId": "u2", "amount": 1500},
            {"userId": "u2", "amount": 500},
            {"userId": "u3", "amount": 3000},
            {"userId": "u3", "amount": 1000},
        ]
        ranked, investor_count, total_invest = bot_mod.summarize_foundation_investors(dup_invest)
        self.assertEqual(investor_count, 3)
        self.assertEqual(total_invest, 9000)
        self.assertEqual(ranked, [("u3", 4000), ("u1", 3000), ("u2", 2000)])

        foundation = {
            "_id": "fid_dup",
            "companyName": "重複紀錄新創",
            "founder": "u1",
            "invest": dup_invest,
        }
        # 1. 即時投資異動 Embed：共 6 筆紀錄但僅 3 位唯一投資人，應顯示「還差 2 位達標」而非已達門檻
        changes = bot_mod.diff_foundation_investments(dup_invest[:-1], dup_invest)
        alert_emb = bot_mod.build_foundation_invest_alert_embed(
            foundation, changes, {"u1": "玩家一", "u2": "玩家二", "u3": "玩家三"}
        )
        alert_fields = " ".join(str(f["value"] if isinstance(f, dict) else f.value) for f in alert_emb.fields)
        self.assertIn("`3` / `5` 人", alert_fields)
        self.assertIn("還差 `2` 位達標", alert_fields)
        self.assertIn("$9,000", alert_fields)

        # 2. 預覽 Embed
        prev_emb = bot_mod.build_foundation_preview_embed(foundation, "玩家一")
        prev_fields = " ".join(str(f["value"] if isinstance(f, dict) else f.value) for f in prev_emb.fields)
        self.assertIn("`3` 人（還差 `2` 位達標）", prev_fields)

        # 3. 詳情 Embed 與清單 Embed
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1800000000)
        self.store.upsert_user("u1", "玩家一")
        self.store.upsert_user("u2", "玩家二")
        self.store.upsert_user("u3", "玩家三")
        orig_found_bot = bot_mod._foundations_mod.bot
        bot_mod._foundations_mod.bot = bot_inst
        try:
            detail_emb = await bot_mod.build_foundation_detail_embed(foundation)
            list_emb = await bot_mod._build_foundations_list_embed([foundation], {"u1": "玩家一"})
        finally:
            bot_mod._foundations_mod.bot = orig_found_bot

        detail_fields = " ".join(f"{f['name'] if isinstance(f, dict) else f.name} {f['value'] if isinstance(f, dict) else f.value}" for f in detail_emb.fields)
        self.assertIn("`3` 人｜還差 `2` 位達標", detail_fields)
        self.assertIn("前 3 名", detail_fields)
        self.assertIn("$4,000", detail_fields)
        self.assertIn("`3` 人（還差 `2` 位達標）", list_emb.description)

        # 4. FoundationBrowserView 下拉選單、foundation_autocomplete 與 open_foundation_invest_setup 亦須計算唯一人數
        browser_view = bot_mod.FoundationBrowserView([foundation], {"u1": "玩家一"})
        browser_select = next(c for c in browser_view.children if isinstance(c, bot_mod.discord.ui.Select))
        self.assertIn("3 人（還差 2 位達標）", browser_select.options[0].description)

        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst.realtime = types.SimpleNamespace(docs={"foundations": {"fid_dup": foundation}})
        dummy_inter = types.SimpleNamespace(
            guild_id=1,
            channel_id=8701,
            user=types.SimpleNamespace(id=741),
            response=types.SimpleNamespace(
                send_message=AsyncMock(),
                defer=AsyncMock(),
            ),
            followup=types.SimpleNamespace(send=AsyncMock()),
        )
        orig_found_bot = bot_mod._foundations_mod.bot
        bot_mod._foundations_mod.bot = bot_inst
        try:
            choices = await bot_mod.foundation_autocomplete(dummy_inter, "")
            self.assertEqual(len(choices), 1)
            self.assertIn("3人・還差 2 位達標", choices[0].name)

            await bot_mod.open_foundation_invest_setup(
                dummy_inter,
                fid="fid_dup",
                cname="重複紀錄新創",
                foundation=foundation,
            )
        finally:
            bot_mod._foundations_mod.bot = orig_found_bot

        sent_embed = dummy_inter.response.send_message.await_args.kwargs["embed"]
        setup_fields = " ".join(str(f["value"] if isinstance(f, dict) else f.value) for f in sent_embed.fields)
        self.assertIn("`3` 人（還差 `2` 位達標）", setup_fields)


    async def test_foundation_delayed_settlement_reschedules_and_completes_auto_follow(self) -> None:
        """P2 回歸：新創到期後若 4 次檢查仍在盤面，須保留追蹤並自動排程後續覆查，待真正上市後完成自動轉追蹤與清理。"""
        from unittest.mock import AsyncMock, patch

        self.store.upsert_foundation_invest_alert(8601, 731, "fid_delay", "延遲結算新創", ["price", "vip"])

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst._foundation_end_tasks = {}
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst.is_closed = lambda: False
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst._upsert_company_in_catalog = lambda company: None
        bot_inst._refresh_company_catalog_once = AsyncMock()
        removed_tracked: list[str] = []
        bot_inst._remove_tracked_foundation = lambda fid: removed_tracked.append(fid)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id, "recipients": list(recipient_user_ids or [])})
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        # 攔截 _reschedule_foundation_end_check 以便驗證排程參數並手動推進下一輪
        rescheduled_infos: list[dict] = []

        def _capture_reschedule(fid: str, next_info: dict):
            rescheduled_infos.append({"fid": fid, "info": dict(next_info)})
            return None

        bot_inst._reschedule_foundation_end_check = _capture_reschedule  # type: ignore[method-assign]

        # 第 0 輪：4 次檢查新創都還在盤面（still_in_foundation=True）
        async def _not_listed_yet(fid: str, use_cache: bool = False):
            return None

        async def _still_listed(keyword: str = "", offset: int = 0, use_cache: bool = False):
            return [{"_id": "fid_delay", "companyName": "延遲結算新創"}]

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_not_listed_yet,
            get_foundation_list=_still_listed,
        )
        with patch("bot.asyncio.sleep", new=AsyncMock()):
            await bot_inst._wait_and_check_foundation_result(
                "fid_delay",
                {"companyName": "延遲結算新創", "founder": "u1", "end_ts": 1, "picture": ""},
            )

        # 不得清除追蹤或 tracked foundation，且必須排程第 1 輪覆查
        self.assertEqual(len(self.store.list_foundation_invest_alerts_by_foundation("fid_delay")), 1)
        self.assertNotIn("fid_delay", removed_tracked)
        self.assertEqual(delivered, [])
        self.assertEqual(len(rescheduled_infos), 1)
        next_info = rescheduled_infos[0]["info"]
        self.assertEqual(next_info["retry_round"], 1)
        self.assertGreater(next_info["next_check_ts"], 1)

        # 第 1 輪覆查：官方已完成結算上市 -> 自動轉追蹤、清理投資追蹤並移除 tracked foundation
        async def _now_listed(fid: str, use_cache: bool = False):
            return {"_id": fid, "companyName": "延遲結算新創", "lastPrice": 512, "listPrice": 512}

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_now_listed,
            get_foundation_list=_still_listed,
        )
        with patch("bot.asyncio.sleep", new=AsyncMock()):
            await bot_inst._wait_and_check_foundation_result("fid_delay", {**next_info, "next_check_ts": 1})

        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_delay"), [])
        self.assertEqual([a.user_id for a in self.store.list_channel_price_alerts(8601)], [731])
        self.assertEqual([(v.user_id, v.company_id) for v in self.store.list_channel_vip_alerts(8601)], [(731, "fid_delay")])
        self.assertIn("fid_delay", removed_tracked)
        self.assertEqual(delivered[-1]["event_key"], "foundation_autofollow:fid_delay:success")


    async def test_foundation_invest_unsubscribe_caps_at_25_options(self) -> None:
        """P2/P3 回歸：超過 25 筆新創投資追蹤時，UnsubscribeView 每頁上限 25 筆並提供分頁切換，可取消第 2 頁項目。"""
        from unittest.mock import AsyncMock

        for i in range(30):
            self.store.upsert_foundation_invest_alert(8801, 751, f"fid_{i:02d}", f"新創_{i:02d}", ["price"])

        opts = bot_mod.build_unsubscribe_options(self.store, 8801, 751, category="foundation_invest")
        self.assertEqual(len(opts), 30)

        view = bot_mod.UnsubscribeView(8801, 751, opts, category="foundation_invest")
        sel0 = next(c for c in view.children if isinstance(c, bot_mod.discord.ui.Select))
        self.assertEqual(len(sel0.options), 25)
        self.assertEqual(sel0.max_values, 25)
        self.assertEqual(view.total_pages, 2)
        self.assertEqual(view.page, 0)

        # 點擊下一頁按鈕 -> 顯示第 2 頁剩餘 5 筆（fid_25 ~ fid_29）
        next_btn = next(c for c in view.children if isinstance(c, bot_mod.discord.ui.Button) and "下一頁" in str(c.label))
        edited_views: list = []

        async def _fake_edit_page(*, view=None, **kwargs):
            edited_views.append(view)

        inter_page = types.SimpleNamespace(
            user=types.SimpleNamespace(id=751, mention="<@751>"),
            response=types.SimpleNamespace(edit_message=_fake_edit_page, send_message=AsyncMock()),
        )
        await next_btn.callback(inter_page)
        self.assertEqual(len(edited_views), 1)
        view_p1 = edited_views[0]
        self.assertEqual(view_p1.page, 1)
        sel1 = next(c for c in view_p1.children if isinstance(c, bot_mod.discord.ui.Select))
        self.assertEqual([o.value for o in sel1.options], [f"finvest:fid_{i:02d}" for i in range(25, 30)])

        # 在第 2 頁勾選 fid_29 取消追蹤
        import acgnbot.subscriptions_view as sv_mod

        orig_bot = sv_mod.bot
        fake_bot = types.SimpleNamespace(
            store=self.store,
            _run_db=AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw)),
            sync_realtime_watchers=AsyncMock(),
        )
        sv_mod.bot = fake_bot  # type: ignore[assignment]
        try:
            inter_sel = types.SimpleNamespace(
                user=types.SimpleNamespace(id=751, mention="<@751>"),
                guild=None,
                data={"values": ["finvest:fid_29"]},
                response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
                edit_original_response=AsyncMock(),
            )
            await sel1.callback(inter_sel)
        finally:
            sv_mod.bot = orig_bot

        remaining_fids = {s.foundation_id for s in self.store.list_channel_foundation_invest_alerts(8801, user_id=751)}
        self.assertEqual(len(remaining_fids), 29)
        self.assertNotIn("fid_29", remaining_fids)

    async def test_foundation_preview_and_setup_reject_settled_foundation(self) -> None:
        """P2 回歸：已結算／下架的新創若使用者點擊舊預覽按鈕或舊設定確認按鈕，不得寫入孤兒追蹤紀錄。"""
        from unittest.mock import AsyncMock

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst.realtime = types.SimpleNamespace(docs={"foundations": {}})

        async def _empty_foundations(keyword: str = "", offset: int = 0, use_cache: bool = False):
            return []

        bot_inst.api = types.SimpleNamespace(get_foundation_list=_empty_foundations)
        bot_inst.schedule_foundation_end_check_async = AsyncMock()

        orig_found_bot = bot_mod._foundations_mod.bot
        bot_mod._foundations_mod.bot = bot_inst
        try:
            # 1. 點擊已結算新創的預覽「追蹤此新創投資」按鈕
            preview_view = bot_mod.FoundationPreviewActionView(
                foundation_id="fid_gone",
                company_name="已結算新創",
                foundation={"_id": "fid_gone", "companyName": "已結算新創", "invest": []},
            )
            inter_preview = types.SimpleNamespace(
                guild_id=1,
                channel_id=8901,
                user=types.SimpleNamespace(id=761),
                response=types.SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
                followup=types.SimpleNamespace(send=AsyncMock()),
            )
            await preview_view._on_track(inter_preview)
            inter_preview.followup.send.assert_awaited_once()
            self.assertIn("已結算或下架", inter_preview.followup.send.await_args.args[0])
            self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_gone"), [])

            # 2. 在設定面板開啟期間新創剛好結算，按下「確認訂閱」時必須重新驗證並拒絕寫入
            setup_view = bot_mod.FoundationInvestSetupView(
                channel_id=8901,
                owner_id=761,
                foundation_id="fid_gone",
                company_name="已結算新創",
                foundation={"_id": "fid_gone", "companyName": "已結算新創", "invest": []},
                current_auto_follow=("price",),
                is_existing=False,
            )
            inter_confirm = types.SimpleNamespace(
                guild_id=1,
                channel_id=8901,
                user=types.SimpleNamespace(id=761),
                response=types.SimpleNamespace(
                    send_message=AsyncMock(),
                    edit_message=AsyncMock(),
                    defer=AsyncMock(),
                ),
                edit_original_response=AsyncMock(),
            )
            await setup_view._on_confirm(inter_confirm)
            inter_confirm.edit_original_response.assert_awaited_once()
            self.assertIn("已結算或下架", inter_confirm.edit_original_response.await_args.kwargs["content"])
            self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_gone"), [])
            bot_inst.schedule_foundation_end_check_async.assert_not_awaited()
        finally:
            bot_mod._foundations_mod.bot = orig_found_bot


    async def test_foundation_settlement_high_retry_and_over_24h_retention(self) -> None:
        """P2 回歸：超過 12 輪仍未結算須維持低頻（每小時）持續覆查不停止，且超過 24 小時仍有投資追蹤者不得被啟動清理刪除。"""
        from unittest.mock import AsyncMock, patch

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst._foundation_end_tasks = {}
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst.is_closed = lambda: False

        # 1. 第 12 輪仍為 unknown 時，不得停止排程，須改以 3600 秒低頻繼續排程第 13 輪
        rescheduled: list[dict] = []

        def _capture_reschedule(fid: str, next_info: dict):
            rescheduled.append({"fid": fid, "info": dict(next_info)})
            return None

        bot_inst._reschedule_foundation_end_check = _capture_reschedule  # type: ignore[method-assign]

        async def _always_err(*args, **kwargs):
            raise RuntimeError("extended upstream outage")

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_always_err,
            get_foundation_list=_always_err,
        )
        self.store.upsert_foundation_invest_alert(8951, 771, "fid_long", "長延遲新創", ["price"])
        before_ts = int(bot_mod.time.time())
        with patch("bot.asyncio.sleep", new=AsyncMock()):
            await bot_inst._wait_and_check_foundation_result(
                "fid_long",
                {"companyName": "長延遲新創", "founder": "u1", "end_ts": 1, "retry_round": 12, "next_check_ts": 1},
            )

        self.assertEqual(len(rescheduled), 1)
        self.assertEqual(rescheduled[0]["info"]["retry_round"], 13)
        self.assertGreaterEqual(rescheduled[0]["info"]["next_check_ts"], before_ts + 3590)
        self.assertEqual(len(self.store.list_foundation_invest_alerts_by_foundation("fid_long")), 1)

        # 2. 超過 24 小時（90000 秒）之 tracked_foundations：有投資追蹤者保留，無投資追蹤者正常清理
        now_ts = 2_000_000.0
        old_end = int(now_ts) - 90000
        bot_inst._save_tracked_foundations(
            {
                "fid_long": {"_id": "fid_long", "companyName": "長延遲新創", "end_ts": old_end},
                "fid_orphan_old": {"_id": "fid_orphan_old", "companyName": "過期無追蹤", "end_ts": old_end},
            }
        )
        active = bot_inst._prune_expired_tracked_foundations(now_ts)
        active_ids = {str(item.get("_id") or "") for item in active}
        self.assertIn("fid_long", active_ids)
        self.assertNotIn("fid_orphan_old", active_ids)
        persisted_after = bot_inst._load_tracked_foundations()
        self.assertIn("fid_long", persisted_after)
        self.assertNotIn("fid_orphan_old", persisted_after)


    async def test_ddp_foundation_reconnect_replays_missed_invest_changes(self) -> None:
        """P2-1 回歸：DDP 斷線期間的新投資與加碼，於重連重新訂閱 foundations ready 後必須比對快照並補發通知。"""
        from unittest.mock import AsyncMock

        self.store.upsert_user("u1", "玩家一")
        self.store.upsert_user("u2", "玩家二")
        self.store.upsert_foundation_invest_alert(8961, 781, "fid_reconn", "重連新創", ["price"])

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._in_flight_events = set()
        bot_inst._foundation_end_tasks = {}
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1800000000)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id, "embed": embed, "recipients": list(recipient_user_ids or [])})
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]
        orig_found_bot = bot_mod._foundations_mod.bot
        bot_mod._foundations_mod.bot = bot_inst
        try:
            watcher = bot_mod.DDPRealtimeWatcher(
                on_foundation_changed=bot_inst._on_realtime_foundation_changed
            )
            # 1. 初次連線：added -> ready（冷啟動不應補發任何通知）
            watcher._id_to_key["sub_f1"] = "foundations"
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_reconn",
                    "fields": {
                        "companyName": "重連新創",
                        "invest": [{"userId": "u1", "amount": 4096}],
                    },
                }
            )
            await watcher._handle_message({"msg": "ready", "subs": ["sub_f1"]})
            self.assertTrue(watcher._callback_queue.empty())

            # 2. 模擬斷線後重連（呼叫 _resubscribe_all 保存舊快照並清空 ready）
            watcher._desired_subs["foundations"] = ("foundationPlan", [])
            watcher._send_sub_if_desired = AsyncMock(return_value=False)
            await watcher._resubscribe_all()
            self.assertIn("fid_reconn", watcher._foundation_prev_invest)

            # 3. 重連後伺服器重播 added（含斷線期間 u1 加碼 +1024 與 u2 新投資 +2048）並發送 ready
            watcher._id_to_key["sub_f2"] = "foundations"
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_reconn",
                    "fields": {
                        "companyName": "重連新創",
                        "invest": [
                            {"userId": "u1", "amount": 5120},
                            {"userId": "u2", "amount": 2048},
                        ],
                    },
                }
            )
            await watcher._handle_message({"msg": "ready", "subs": ["sub_f2"]})

            coro = watcher._callback_queue.get_nowait()
            await coro
        finally:
            bot_mod._foundations_mod.bot = orig_found_bot

        self.assertEqual(len(delivered), 1)
        fields_txt = " ".join(
            str(f["value"] if isinstance(f, dict) else f.value) for f in delivered[0]["embed"].fields
        )
        self.assertIn("+$2,048", fields_txt)
        self.assertIn("+$1,024", fields_txt)
        self.assertEqual(delivered[0]["recipients"], [781])

    async def test_foundation_confirm_and_settlement_serialized_by_shared_lock(self) -> None:
        """P2-2 回歸：設定確認與結算共用同一新創 ID 鎖，無論誰先取得鎖都不會留下孤兒訂閱或遺漏轉換。"""
        from unittest.mock import AsyncMock

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst._settled_foundation_ids = set()
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1800000000)
        bot_inst.api = types.SimpleNamespace(get_foundation_list=AsyncMock(return_value=[]))

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id, "recipients": list(recipient_user_ids or [])})
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        # 情境 A：結算先取得鎖並完成（此時 realtime.docs 仍暫留舊快照），並行確認必須在取得鎖後偵測已結算並拒絕寫入
        fdoc_race = {"_id": "fid_race_a", "companyName": "競態新創A", "invest": []}
        bot_inst.realtime = types.SimpleNamespace(docs={"foundations": {"fid_race_a": fdoc_race}})
        self.store.upsert_foundation_invest_alert(8971, 791, "fid_race_a", "競態新創A", ["price"])

        orig_found_bot = bot_mod._foundations_mod.bot
        bot_mod._foundations_mod.bot = bot_inst
        try:
            setup_view_a = bot_mod.FoundationInvestSetupView(
                channel_id=8971,
                owner_id=792,
                foundation_id="fid_race_a",
                company_name="競態新創A",
                foundation=fdoc_race,
                current_auto_follow=("price",),
                is_existing=False,
            )
            inter_a = types.SimpleNamespace(
                guild_id=1,
                channel_id=8971,
                user=types.SimpleNamespace(id=792),
                response=types.SimpleNamespace(
                    send_message=AsyncMock(),
                    edit_message=AsyncMock(),
                    defer=AsyncMock(),
                ),
                edit_original_response=AsyncMock(),
            )
            # 先執行結算，同時發起確認
            t_settle = asyncio.create_task(
                bot_inst._handle_foundation_invest_settlement(
                    "fid_race_a",
                    cname="競態新創A",
                    outcome="success",
                    company={"_id": "fid_race_a", "companyName": "競態新創A", "lastPrice": 100, "listPrice": 100},
                )
            )
            t_confirm = asyncio.create_task(setup_view_a._on_confirm(inter_a))
            await asyncio.gather(t_settle, t_confirm)

            # 792 不得被寫成孤兒新創追蹤，且必須收到已結算提示
            self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_race_a"), [])
            msg_a = (
                inter_a.edit_original_response.await_args.kwargs.get("content", "")
                if inter_a.edit_original_response.await_count
                else inter_a.response.edit_message.await_args.kwargs.get("content", "")
            )
            self.assertIn("已結算或下架", msg_a)

            # 情境 B：確認先取得鎖完成訂閱，緊接著結算必須轉換該新訂閱並清理
            fdoc_b = {"_id": "fid_race_b", "companyName": "競態新創B", "invest": []}
            bot_inst.realtime.docs["foundations"]["fid_race_b"] = fdoc_b
            setup_view_b = bot_mod.FoundationInvestSetupView(
                channel_id=8972,
                owner_id=793,
                foundation_id="fid_race_b",
                company_name="競態新創B",
                foundation=fdoc_b,
                current_auto_follow=("price",),
                is_existing=False,
            )
            inter_b = types.SimpleNamespace(
                guild_id=1,
                channel_id=8972,
                user=types.SimpleNamespace(id=793),
                response=types.SimpleNamespace(
                    send_message=AsyncMock(),
                    edit_message=AsyncMock(),
                    defer=AsyncMock(),
                ),
                edit_original_response=AsyncMock(),
            )
            t_confirm_b = asyncio.create_task(setup_view_b._on_confirm(inter_b))
            t_settle_b = asyncio.create_task(
                bot_inst._handle_foundation_invest_settlement(
                    "fid_race_b",
                    cname="競態新創B",
                    outcome="success",
                    company={"_id": "fid_race_b", "companyName": "競態新創B", "lastPrice": 200, "listPrice": 200},
                )
            )
            await asyncio.gather(t_confirm_b, t_settle_b)

            self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_race_b"), [])
            self.assertEqual([a.user_id for a in self.store.list_channel_price_alerts(8972)], [793])
        finally:
            bot_mod._foundations_mod.bot = orig_found_bot

    async def test_foundation_auto_follow_initializes_order_baseline_and_log_watermarks(self) -> None:
        """P2-3 回歸：上市自動轉追蹤 order/trade 必須建立既有掛單基準並推進 log 水位，避免重播訂閱前舊紀錄。"""
        from unittest.mock import AsyncMock

        self.store.upsert_foundation_invest_alert(8981, 801, "fid_wm", "水位新創", ["order", "trade"])

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst._settled_foundation_ids = set()
        bot_inst.sync_realtime_watchers = AsyncMock()

        # 預先寫入較舊的非零水位（模擬該公司曾有舊紀錄）
        bot_inst._record_log_watermark("fid_wm", "order", created_ms=1000)
        bot_inst._record_log_watermark("fid_wm", "trade", created_ms=1000)

        async def _fake_orders(cid: str, otype: str, offset: int = 0, use_cache: bool = False):
            if otype == "buy":
                return [{"_id": "ord_old_buy"}]
            return [{"_id": "ord_old_sell"}]

        bot_inst.api = types.SimpleNamespace(get_company_orders=_fake_orders)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id})
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        before_ms = int(bot_mod.time.time() * 1000) - 10
        await bot_inst._handle_foundation_invest_settlement(
            "fid_wm",
            cname="水位新創",
            outcome="success",
            company={"_id": "fid_wm", "companyName": "水位新創", "lastPrice": 300, "listPrice": 300},
        )

        # 1. 驗證 order 訂閱已納入既有掛單基準
        order_subs = self.store.list_channel_order_alerts(8981)
        self.assertEqual(len(order_subs), 1)
        self.assertEqual(set(order_subs[0].seen_order_ids), {"ord_old_buy", "ord_old_sell"})

        # 2. 驗證 order 與 trade 水位均已推進至訂閱建立時間之後
        wm = bot_inst._load_log_watermarks().get("fid_wm") or {}
        self.assertGreaterEqual(int(wm.get("last_order_ms") or 0), before_ms)
        self.assertGreaterEqual(int(wm.get("last_trade_ms") or 0), before_ms)

        # 3. 模擬下一次 DDP log ready 重播訂閱前的舊掛單與舊成交紀錄 -> 不應觸發任何舊通知
        bot_inst._on_realtime_order_added = AsyncMock()
        bot_inst._on_realtime_trade_added = AsyncMock()
        pre_sub_ms = before_ms - 5000
        await bot_inst._on_realtime_log_ready(
            "fid_wm",
            [
                {
                    "_id": "log_old_ord",
                    "companyId": "fid_wm",
                    "logType": "購買下單",
                    "userId": ["u1"],
                    "data": {"price": 300, "amount": 5},
                    "createdAt": {"$date": pre_sub_ms},
                },
                {
                    "_id": "log_old_trd",
                    "companyId": "fid_wm",
                    "logType": "交易紀錄",
                    "userId": ["u1", "u2"],
                    "data": {"price": 300, "amount": 5},
                    "createdAt": {"$date": pre_sub_ms},
                },
            ],
        )
        bot_inst._on_realtime_order_added.assert_not_awaited()
        bot_inst._on_realtime_trade_added.assert_not_awaited()



    async def test_wait_and_check_foundation_finally_preserves_newer_task(self):
        from unittest.mock import AsyncMock

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.company_catalog = {}
        bot_inst._foundation_end_tasks = {}
        bot_inst._settled_foundation_ids = set()
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.is_closed = lambda: False

        newer_task = object()

        async def _fake_get_company(_fid, use_cache=False):
            # 模擬結算檢查期間已有新覆查任務取代 _foundation_end_tasks[fid]
            bot_inst._foundation_end_tasks["fid_race_task"] = newer_task  # type: ignore[assignment]
            return {"_id": "fid_race_task", "companyName": "新任務測試"}

        bot_inst.api = types.SimpleNamespace(
            get_company_detail=_fake_get_company,
            get_foundation_list=AsyncMock(return_value=[]),
        )
        bot_inst._handle_foundation_invest_settlement = AsyncMock()
        bot_inst._remove_tracked_foundation = lambda _fid: None
        bot_inst._deliver_to_channel = AsyncMock(return_value=(True, "delivered"))

        await bot_inst._wait_and_check_foundation_result(
            "fid_race_task",
            {"company_name": "新任務測試", "end_ts": 1, "created_ts": 1},
        )
        self.assertIs(bot_inst._foundation_end_tasks.get("fid_race_task"), newer_task)

    async def test_settlement_auto_follow_embed_truncates_by_line_not_mid_mention(self):
        from unittest.mock import AsyncMock

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst._advance_log_watermarks_to_now = lambda *_a, **_kw: None
        bot_inst.api = types.SimpleNamespace(get_company_orders=AsyncMock(return_value=[]))

        for i in range(40):
            self.store.upsert_foundation_invest_alert(
                channel_id=9101,
                user_id=100000000000000000 + i,
                foundation_id="fid_many",
                company_name="多人新創",
                auto_follow_types=("price", "order", "trade", "vip"),
            )

        captured_embeds: list = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            captured_embeds.append(embed)
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        await bot_inst._handle_foundation_invest_settlement(
            "fid_many",
            cname="多人新創",
            outcome="success",
            company={"_id": "fid_many", "companyName": "多人新創", "lastPrice": 100, "listPrice": 100},
        )
        self.assertEqual(len(captured_embeds), 1)
        f0 = captured_embeds[0].fields[0]
        val = f0["value"] if isinstance(f0, dict) else f0.value
        self.assertLessEqual(len(val), 1024)
        self.assertIn("…其餘尚有", val)
        for line in val.splitlines():
            if "<@" in line:
                self.assertIn(">", line.split("<@", 1)[1])

    def test_subscriptions_embed_escapes_foundation_company_name_markdown(self):
        from acgnbot.subscriptions_view import build_subscriptions_embed

        self.store.upsert_foundation_invest_alert(
            channel_id=9102,
            user_id=777,
            foundation_id="fid_md",
            company_name="[點擊](https://example.com)",
            auto_follow_types=("price",),
        )
        embed = build_subscriptions_embed(self.store, 9102)
        fi_field = next(
            f for f in embed.fields
            if "新創投資追蹤" in (f["name"] if isinstance(f, dict) else f.name)
        )
        val = fi_field["value"] if isinstance(fi_field, dict) else fi_field.value
        self.assertIn(r"\[點擊\](https://example.com)", val)


    async def test_settlement_db_query_failure_preserves_schedule_and_recovers(self):
        """P2 回歸：結算處理查詢訂閱發生 SQLite 例外時，不得刪除排程或污染 _settled_foundation_ids，重試後須正常完成。"""
        from unittest.mock import AsyncMock

        self.store.upsert_foundation_invest_alert(9201, 801, "fid_dbfail", "故障新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.company_catalog = {}
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_end_tasks = {}
        bot_inst._settled_foundation_ids = set()
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst.is_closed = lambda: False
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst._refresh_company_catalog_once = AsyncMock()
        bot_inst._deliver_to_channel = AsyncMock(return_value=(True, "delivered"))

        fail_once = {"flag": True}

        async def _flaky_run_db(fn, *a, **kw):
            if fn == self.store.list_foundation_invest_alerts_by_foundation and fail_once["flag"]:
                fail_once["flag"] = False
                raise RuntimeError("sqlite database is locked")
            return fn(*a, **kw)

        bot_inst._run_db = _flaky_run_db  # type: ignore[method-assign]

        removed: list[str] = []
        rescheduled: list[tuple[str, dict]] = []
        bot_inst._remove_tracked_foundation = lambda fid: removed.append(fid) or True
        bot_inst._reschedule_foundation_end_check = lambda fid, info: rescheduled.append((fid, info))
        bot_inst.api = types.SimpleNamespace(
            get_company_detail=AsyncMock(return_value={"_id": "fid_dbfail", "companyName": "故障新創", "lastPrice": 200, "listPrice": 200}),
            get_foundation_list=AsyncMock(return_value=[]),
        )

        # 第 1 次執行：查詢投資追蹤時失敗 -> 不可刪排程、不可標記已結算、必須重新排程
        await bot_inst._wait_and_check_foundation_result(
            "fid_dbfail",
            {"companyName": "故障新創", "end_ts": 1, "created_ts": 1},
        )
        self.assertEqual(removed, [])
        self.assertEqual(len(rescheduled), 1)
        self.assertNotIn("fid_dbfail", bot_inst._settled_foundation_ids)
        self.assertEqual(len(self.store.list_foundation_invest_alerts_by_foundation("fid_dbfail")), 1)

        # 第 2 次重試（DB 恢復）：應完成轉追蹤、清理原訂閱、標記已結算並移除追蹤排程
        next_info = {**rescheduled[0][1], "next_check_ts": 1}
        await bot_inst._wait_and_check_foundation_result("fid_dbfail", next_info)
        self.assertEqual(removed, ["fid_dbfail"])
        self.assertIn("fid_dbfail", bot_inst._settled_foundation_ids)
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_dbfail"), [])
        self.assertEqual([a.user_id for a in self.store.list_channel_price_alerts(9201)], [801])

    async def test_settlement_mid_conversion_db_failure_reschedules_and_recovers(self):
        """P2 回歸：自動轉追蹤寫入中途失敗時，保留原訂閱與排程以便重試補齊，且不污染 _settled_foundation_ids。"""
        from unittest.mock import AsyncMock

        self.store.upsert_foundation_invest_alert(9202, 811, "fid_midfail", "中途失敗新創", ("price",))
        self.store.upsert_foundation_invest_alert(9202, 812, "fid_midfail", "中途失敗新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.company_catalog = {}
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_end_tasks = {}
        bot_inst._settled_foundation_ids = set()
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst.is_closed = lambda: False
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst._refresh_company_catalog_once = AsyncMock()
        bot_inst._deliver_to_channel = AsyncMock(return_value=(True, "delivered"))

        upsert_calls = {"count": 0}

        async def _mid_fail_run_db(fn, *a, **kw):
            if fn == self.store.upsert_price_alert:
                upsert_calls["count"] += 1
                if upsert_calls["count"] == 2:
                    raise RuntimeError("sqlite busy on 2nd subscriber")
            return fn(*a, **kw)

        bot_inst._run_db = _mid_fail_run_db  # type: ignore[method-assign]

        removed: list[str] = []
        rescheduled: list[tuple[str, dict]] = []
        bot_inst._remove_tracked_foundation = lambda fid: removed.append(fid) or True
        bot_inst._reschedule_foundation_end_check = lambda fid, info: rescheduled.append((fid, info))
        bot_inst.api = types.SimpleNamespace(
            get_company_detail=AsyncMock(return_value={"_id": "fid_midfail", "companyName": "中途失敗新創", "lastPrice": 150, "listPrice": 150}),
            get_foundation_list=AsyncMock(return_value=[]),
        )

        # 第 1 次執行：第 2 位訂閱者寫入失敗 -> 保留原追蹤與排程
        await bot_inst._wait_and_check_foundation_result(
            "fid_midfail",
            {"companyName": "中途失敗新創", "end_ts": 1, "created_ts": 1},
        )
        self.assertEqual(removed, [])
        self.assertEqual(len(rescheduled), 1)
        self.assertNotIn("fid_midfail", bot_inst._settled_foundation_ids)
        self.assertEqual(len(self.store.list_foundation_invest_alerts_by_foundation("fid_midfail")), 2)

        # 第 2 次重試：兩位訂閱者皆完成冪等轉追蹤並清理原紀錄
        next_info = {**rescheduled[0][1], "next_check_ts": 1}
        await bot_inst._wait_and_check_foundation_result("fid_midfail", next_info)
        self.assertEqual(removed, ["fid_midfail"])
        self.assertIn("fid_midfail", bot_inst._settled_foundation_ids)
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_midfail"), [])
        self.assertEqual(sorted(a.user_id for a in self.store.list_channel_price_alerts(9202)), [811, 812])

    def test_startup_prune_fail_closed_when_invest_query_fails(self):
        """P2 回歸：啟動清理時若查詢投資追蹤發生 SQLite 失敗，採 fail-closed 保留所有超過 24 小時的追蹤紀錄。"""
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.store = self.store

        old_end_ts = 1_700_000_000
        now_ts = old_end_ts + 86400 * 3
        bot_inst._save_tracked_foundations(
            {
                "fid_expired_keep": {
                    "id": "fid_expired_keep",
                    "companyName": "停機超過24小時新創",
                    "end_ts": old_end_ts,
                }
            }
        )

        class _BrokenStore:
            def list_all_foundation_invest_alerts(self):
                raise RuntimeError("sqlite read error")

            def get_meta(self, k):
                return self.store_ref.get_meta(k)

            def set_meta(self, k, v):
                return self.store_ref.set_meta(k, v)

        broken = _BrokenStore()
        broken.store_ref = self.store  # type: ignore[attr-defined]
        bot_inst.store = broken  # type: ignore[assignment]

        active = bot_inst._prune_expired_tracked_foundations(now_ts)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["id"], "fid_expired_keep")
        # 驗證持久化紀錄未被刪除
        self.assertIn("fid_expired_keep", bot_inst._load_tracked_foundations())

    async def test_foundation_unsub_races_with_settlement_uses_shared_lock(self):
        """P2 回歸：結算持有鎖進行自動轉追蹤期間，取消按鈕須等待同一鎖並回報已結算，不得誤報取消成功。"""
        from unittest.mock import AsyncMock
        import acgnbot.foundations as f_mod

        self.store.upsert_foundation_invest_alert(9301, 901, "fid_unsub_race", "競態取消新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._watchers_sync_dirty = False
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst._deliver_to_channel = AsyncMock(return_value=(True, "delivered"))

        entered_settle = asyncio.Event()
        release_settle = asyncio.Event()

        async def _paused_run_db(fn, *a, **kw):
            if fn == self.store.upsert_price_alert:
                entered_settle.set()
                await release_settle.wait()
            return fn(*a, **kw)

        bot_inst._run_db = _paused_run_db  # type: ignore[method-assign]

        settle_task = asyncio.create_task(
            bot_inst._handle_foundation_invest_settlement(
                "fid_unsub_race",
                cname="競態取消新創",
                outcome="success",
                company={"_id": "fid_unsub_race", "companyName": "競態取消新創", "lastPrice": 120, "listPrice": 120},
            )
        )
        await entered_settle.wait()

        orig_bot = f_mod.bot
        f_mod.bot = bot_inst  # type: ignore[assignment]
        try:
            view = f_mod.FoundationInvestSetupView(
                channel_id=9301,
                owner_id=901,
                foundation_id="fid_unsub_race",
                company_name="競態取消新創",
                is_existing=True,
            )
            edited_msgs: list[str] = []

            async def _fake_edit_orig(*, content=None, **kw):
                edited_msgs.append(str(content or ""))

            inter = types.SimpleNamespace(
                user=types.SimpleNamespace(id=901),
                response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
                edit_original_response=_fake_edit_orig,
            )
            unsub_task = asyncio.create_task(view._on_remove(inter))
            await asyncio.sleep(0.02)
            # 鎖被結算持有，取消請求應已 defer 並等待鎖釋放
            inter.response.defer.assert_awaited_once()
            self.assertFalse(unsub_task.done())

            release_settle.set()
            await asyncio.gather(settle_task, unsub_task)
        finally:
            f_mod.bot = orig_bot

        self.assertEqual(len(edited_msgs), 1)
        self.assertIn("剛剛已完成結算", edited_msgs[0])
        self.assertNotIn("已取消本頻道", edited_msgs[0])
        self.assertEqual([a.user_id for a in self.store.list_channel_price_alerts(9301)], [901])

    async def test_auto_follow_watcher_sync_failure_sets_dirty_and_retries_in_background(self):
        """P2 回歸：自動轉追蹤後 sync_realtime_watchers 失敗須設 _watchers_sync_dirty，由背景排程補同步成功後清除。"""
        from unittest.mock import AsyncMock

        self.store.upsert_foundation_invest_alert(9302, 902, "fid_dirty", "補同步新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._watchers_sync_dirty = False
        bot_inst._deliver_to_channel = AsyncMock(return_value=(True, "delivered"))

        synced_calls: list[set[str]] = []

        async def _fake_sync_subs(*, company_ids, order_watches, watch_foundations, trade_company_ids):
            synced_calls.append(set(company_ids))

        bot_inst.realtime = types.SimpleNamespace(sync_subscriptions=_fake_sync_subs)

        fail_sync_once = {"flag": True}

        async def _flaky_run_db(fn, *a, **kw):
            if fn == self.store.list_all_price_alerts and fail_sync_once["flag"]:
                fail_sync_once["flag"] = False
                raise RuntimeError("sqlite locked during watcher sync")
            return fn(*a, **kw)

        bot_inst._run_db = _flaky_run_db  # type: ignore[method-assign]

        await bot_inst._handle_foundation_invest_settlement(
            "fid_dirty",
            cname="補同步新創",
            outcome="success",
            company={"_id": "fid_dirty", "companyName": "補同步新創", "lastPrice": 250, "listPrice": 250},
        )
        # 第一次同步失敗 -> 標記 dirty，但自動轉追蹤已寫入 SQLite
        self.assertTrue(bot_inst._watchers_sync_dirty)
        self.assertEqual(synced_calls, [])
        self.assertEqual([a.company_id for a in self.store.list_channel_price_alerts(9302)], ["fid_dirty"])

        # 背景 watchdog 補同步 -> 成功並清除 dirty 旗標
        ok = await bot_inst._retry_dirty_realtime_watchers_if_needed()
        self.assertTrue(ok)
        self.assertFalse(bot_inst._watchers_sync_dirty)
        self.assertEqual(synced_calls, [{"fid_dirty"}])

    async def test_ddp_double_reconnect_before_ready_preserves_original_invest_snapshot(self):
        """P3 回歸：重連尚未收到 foundations ready 前再次斷線，須保留最早的斷線前投資快照，不得覆蓋導致漏推。"""
        from unittest.mock import AsyncMock

        captured: list[tuple[dict, list[dict]]] = []

        async def _on_changed(snap: dict, old_invest: list[dict]) -> None:
            captured.append((snap, old_invest))

        watcher = bot_mod.DDPRealtimeWatcher(on_foundation_changed=_on_changed)
        watcher._connected = True
        watcher._ws = types.SimpleNamespace(send=AsyncMock())
        watcher._desired_subs["foundations"] = ("foundationPlan", [])

        # 斷線 1 前的原始快照：只有 u1=1000
        watcher.docs["foundations"]["fid_dbl"] = {
            "_id": "fid_dbl",
            "companyName": "雙重斷線新創",
            "invest": [{"userId": "u1", "amount": 1000}],
        }

        # 重連 1：保存原始快照 [u1=1000]
        await watcher._resubscribe_all()
        sub_id_1 = watcher._active_subs["foundations"]

        # 重連 1 收到部分 added（含斷線 1 期間新增的 u2=2000），但尚未 ready 就再次斷線
        await watcher._handle_message(
            {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_dbl",
                    "fields": {
                        "companyName": "雙重斷線新創",
                        "invest": [
                            {"userId": "u1", "amount": 1000},
                            {"userId": "u2", "amount": 2000},
                        ],
                    },
                }
        )
        self.assertNotIn("foundations", watcher._ready_keys)
        self.assertTrue(bool(sub_id_1))

        # 重連 2：不得以 [u1, u2] 覆蓋 _foundation_prev_invest 中的原始 [u1]
        await watcher._resubscribe_all()
        sub_id_2 = watcher._active_subs["foundations"]

        # 重連 2 收到完整快照（含 u2 與 u3）並完成 ready
        await watcher._handle_message(
            {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_dbl",
                    "fields": {
                        "companyName": "雙重斷線新創",
                        "invest": [
                            {"userId": "u1", "amount": 1000},
                            {"userId": "u2", "amount": 2000},
                            {"userId": "u3", "amount": 3000},
                        ],
                    },
                }
        )
        await watcher._handle_message({"msg": "ready", "subs": [sub_id_2]})

        # 消化 callback 佇列並清理背景 worker
        await watcher._callback_queue.join()
        await watcher.stop()

        self.assertEqual(len(captured), 1)
        snap, old_invest = captured[0]
        self.assertEqual(old_invest, [{"userId": "u1", "amount": 1000}])
        diffs = bot_mod.diff_foundation_investments(old_invest, snap["invest"])
        self.assertEqual({d["userId"] for d in diffs}, {"u2", "u3"})

    async def test_auto_follow_preserves_existing_subscriber_catchup_watermark(self):
        """P2 回歸：已有訂閱者 A 遇 DDP 斷線時，新創結算讓新使用者 B 自動轉追蹤不得覆寫公司共用水位，重連後 A 仍收到補發、B 不收舊紀錄。"""
        from unittest.mock import AsyncMock

        now_ms = int(bot_mod.time.time() * 1000)
        t0_ms = now_ms - 60_000
        t1_ms = now_ms - 30_000

        # 既有訂閱者 A（頻道 9401）已追蹤公司 fid_shared 的掛單與成交
        self.store.upsert_order_alert(9401, 1001, "fid_shared", "共用新創", "both", [])
        self.store.upsert_trade_alert(9401, 1001, "fid_shared", "共用新創", 0)
        # 新使用者 B（頻道 9402）設定新創上市自動轉追蹤 order + trade
        self.store.upsert_foundation_invest_alert(9402, 2002, "fid_shared", "共用新創", ("order", "trade"))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._watchers_sync_dirty = False
        bot_inst._in_flight_events = set()
        bot_inst._recent_order_fingerprints = []
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst.realtime = types.SimpleNamespace(docs={"companies": {}, "orders": {}})
        bot_inst.api = types.SimpleNamespace(
            get_company_orders=AsyncMock(return_value=[]),
            get_user_info_http=AsyncMock(return_value={"name": "玩家甲"}),
            get_company_logs_page=AsyncMock(return_value=[]),
        )

        # 斷線前公司共用水位為 t0_ms
        bot_inst._record_log_watermark("fid_shared", "order", created_ms=t0_ms)
        bot_inst._record_log_watermark("fid_shared", "trade", created_ms=t0_ms)

        delivered: list[tuple[str, int, list[int]]] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append((str(event_key), int(ch_id), list(recipient_user_ids or [])))
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        # 結算觸發 B 自動轉追蹤
        await bot_inst._handle_foundation_invest_settlement(
            "fid_shared",
            cname="共用新創",
            outcome="success",
            company={"_id": "fid_shared", "companyName": "共用新創", "lastPrice": 200, "listPrice": 200},
        )

        # 公司共用水位必須維持 t0_ms，不可被 B 覆寫成 now_ms
        wm_after = bot_inst._load_log_watermarks().get("fid_shared") or {}
        self.assertEqual(int(wm_after.get("last_order_ms") or 0), t0_ms)
        self.assertEqual(int(wm_after.get("last_trade_ms") or 0), t0_ms)
        ord_rule = (wm_after.get("order_sub_starts") or {}).get("9402:2002") or {}
        trd_rule = (wm_after.get("trade_sub_starts") or {}).get("9402:2002") or {}
        self.assertGreater(int(ord_rule.get("buy") or 0), t1_ms)
        self.assertGreater(int(ord_rule.get("sell") or 0), t1_ms)
        self.assertGreater(int(trd_rule.get("start_ms") or 0), t1_ms)
        self.assertIsNone(trd_rule.get("prev_min_total"))

        delivered.clear()

        # DDP 重連就緒，回播斷線期間 (t1_ms) 發生的 1 筆買單與 1 筆成交
        await bot_inst._on_realtime_log_ready(
            "fid_shared",
            [
                {
                    "_id": "log_ord_t1",
                    "companyId": "fid_shared",
                    "logType": "購買下單",
                    "userId": ["u_buyer"],
                    "data": {"price": 200, "amount": 5},
                    "createdAt": {"$date": t1_ms},
                },
                {
                    "_id": "log_trd_t1",
                    "companyId": "fid_shared",
                    "logType": "交易紀錄",
                    "userId": ["u_buyer", "u_seller"],
                    "data": {"price": 200, "amount": 5},
                    "createdAt": {"$date": t1_ms},
                },
            ],
        )

        # 驗證：既有訂閱者 A（頻道 9401）收到買單與成交補發；新訂閱者 B（頻道 9402）均不應收到
        order_chs = [ch for k, ch, _ in delivered if k.startswith("order:fid_shared:")]
        trade_chs = [ch for k, ch, _ in delivered if k.startswith("trade:fid_shared:")]
        self.assertEqual(order_chs, [9401])
        self.assertEqual(trade_chs, [9401])

    async def test_full_restart_restores_persisted_foundation_invest_snapshot_and_catches_up(self):
        """P2 回歸：Bot 完整重啟後，全新 DDP watcher 載入 SQLite 持久化投資快照，初次 ready 須補發停機期間的新增／加碼異動並更新快照。"""
        from unittest.mock import AsyncMock

        self.store.upsert_foundation_invest_alert(9403, 3003, "fid_restart", "重啟新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1_900_000_000)

        # 模擬停機前已持久化基準快照（僅 u1=1000）
        bot_inst._update_foundation_invest_snapshot("fid_restart", [{"userId": "u1", "amount": 1000}])

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id, "embed": embed})
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        # 建立全新 DDPRealtimeWatcher（模擬完整行程重啟，docs["foundations"] 初始為空）
        watcher = bot_mod.DDPRealtimeWatcher(on_foundation_changed=bot_inst._on_realtime_foundation_changed)
        watcher._connected = True
        watcher._ws = types.SimpleNamespace(send=AsyncMock())
        watcher._desired_subs["foundations"] = ("foundationPlan", [])

        # 啟動階段還原持久化快照並注入全新 watcher
        persisted = bot_inst._restore_foundation_invest_snapshots_for_realtime()
        watcher.seed_foundation_invest_snapshots(persisted)

        import acgnbot.foundations as f_mod

        orig_resolve = f_mod._resolve_foundation_user_names
        orig_bot_resolve = bot_mod._resolve_foundation_user_names
        async def _fake_names(uids):
            return {u: f"玩家_{u}" for u in uids}
        f_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        bot_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        try:
            await watcher._resubscribe_all()
            sub_id = watcher._active_subs["foundations"]

            # 停機期間 u1 加碼至 2500 且新增投資人 u2=500
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_restart",
                    "fields": {
                        "companyName": "重啟新創",
                        "invest": [
                            {"userId": "u1", "amount": 2500},
                            {"userId": "u2", "amount": 500},
                        ],
                    },
                }
            )
            await watcher._handle_message({"msg": "ready", "subs": [sub_id]})
            await watcher._callback_queue.join()
        finally:
            f_mod._resolve_foundation_user_names = orig_resolve  # type: ignore[assignment]
            bot_mod._resolve_foundation_user_names = orig_bot_resolve  # type: ignore[assignment]
            await watcher.stop()

        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0]["ch_id"], 9403)
        # 驗證持久化基準快照已更新為最新投資餘額
        updated_snaps = bot_inst._load_foundation_invest_snapshots()
        self.assertEqual(
            updated_snaps.get("fid_restart"),
            [{"userId": "u1", "amount": 2500}, {"userId": "u2", "amount": 500}],
        )

    async def test_auto_follow_live_delayed_events_respect_subscriber_start_watermark(self):
        """P2 回歸：非 _catchup 的延遲即時掛單／成交事件仍須套用個別訂閱起始水位，避免新轉入使用者收到訂閱前舊事件。"""
        from unittest.mock import AsyncMock

        now_ms = int(bot_mod.time.time() * 1000)
        t_old = now_ms - 15_000
        t_new = now_ms + 5_000

        # 既有訂閱者 A (ch 9405) 與新轉入訂閱者 B (ch 9406)
        self.store.upsert_order_alert(9405, 1005, "fid_live_wm", "即時水位新創", "both", [])
        self.store.upsert_trade_alert(9405, 1005, "fid_live_wm", "即時水位新創", 0)
        self.store.upsert_foundation_invest_alert(9406, 2006, "fid_live_wm", "即時水位新創", ("order", "trade"))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._watchers_sync_dirty = False
        bot_inst._in_flight_events = set()
        bot_inst._recent_order_fingerprints = []
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst.realtime = types.SimpleNamespace(docs={"companies": {}, "orders": {}})
        bot_inst.api = types.SimpleNamespace(
            get_company_orders=AsyncMock(return_value=[]),
            get_user_info_http=AsyncMock(return_value={"name": "玩家甲"}),
            get_company_logs_page=AsyncMock(return_value=[]),
        )

        delivered: list[tuple[str, int]] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append((str(event_key), int(ch_id)))
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        await bot_inst._handle_foundation_invest_settlement(
            "fid_live_wm",
            cname="即時水位新創",
            outcome="success",
            company={"_id": "fid_live_wm", "companyName": "即時水位新創", "lastPrice": 150, "listPrice": 150},
        )
        delivered.clear()

        # 1) 非 _catchup 的延遲即時掛單與成交（建立時間早於 B 轉入時間）
        await bot_inst._on_realtime_order_added(
            {
                "_id": "ord_delayed_1",
                "_source": "orders",
                "companyId": "fid_live_wm",
                "orderType": "購入",
                "userId": "u_buyer",
                "unitPrice": 150,
                "amount": 4,
                "done": 0,
                "createdAt": {"$date": t_old},
            }
        )
        await bot_inst._on_realtime_trade_added(
            {
                "_id": "trd_delayed_1",
                "companyId": "fid_live_wm",
                "logType": "交易紀錄",
                "userId": ["u_buyer", "u_seller"],
                "data": {"price": 150, "amount": 4},
                "createdAt": {"$date": t_old},
            }
        )

        self.assertEqual([ch for k, ch in delivered if k == "order:fid_live_wm:ord_delayed_1"], [9405])
        self.assertEqual([ch for k, ch in delivered if k == "trade:fid_live_wm:trd_delayed_1"], [9405])

        # 2) 轉入後的新即時掛單與成交：A 與 B 皆應收到
        delivered.clear()
        await bot_inst._on_realtime_order_added(
            {
                "_id": "ord_fresh_1",
                "_source": "orders",
                "companyId": "fid_live_wm",
                "orderType": "賣出",
                "userId": "u_seller",
                "unitPrice": 160,
                "amount": 3,
                "done": 0,
                "createdAt": {"$date": t_new},
            }
        )
        await bot_inst._on_realtime_trade_added(
            {
                "_id": "trd_fresh_1",
                "companyId": "fid_live_wm",
                "logType": "交易紀錄",
                "userId": ["u_buyer", "u_seller"],
                "data": {"price": 160, "amount": 3},
                "createdAt": {"$date": t_new},
            }
        )

        self.assertEqual(sorted(ch for k, ch in delivered if k == "order:fid_live_wm:ord_fresh_1"), [9405, 9406])
        self.assertEqual(sorted(ch for k, ch in delivered if k == "trade:fid_live_wm:trd_fresh_1"), [9405, 9406])

    async def test_auto_follow_scope_expansion_protects_existing_subscriber_history(self):
        """P2 回歸：既有訂閱者範圍擴大（buy->both、min_total 100萬->0）時，舊事件仍保留原範圍通知但阻擋擴大後的歷史事件。"""
        from unittest.mock import AsyncMock

        now_ms = int(bot_mod.time.time() * 1000)
        t_pre = now_ms - 20_000
        t_post = now_ms + 5_000

        # 既有訂閱者 A (ch 9411, user 1111)：原只追買單、成交門檻 1,000,000
        self.store.upsert_order_alert(9411, 1111, "fid_expand", "擴權新創", "buy", [])
        self.store.upsert_trade_alert(9411, 1111, "fid_expand", "擴權新創", 1_000_000)
        self.store.upsert_foundation_invest_alert(9411, 1111, "fid_expand", "擴權新創", ("order", "trade"))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._watchers_sync_dirty = False
        bot_inst._in_flight_events = set()
        bot_inst._recent_order_fingerprints = []
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst.realtime = types.SimpleNamespace(docs={"companies": {}, "orders": {}})
        bot_inst.api = types.SimpleNamespace(
            get_company_orders=AsyncMock(return_value=[]),
            get_user_info_http=AsyncMock(return_value={"name": "玩家乙"}),
            get_company_logs_page=AsyncMock(return_value=[]),
        )

        delivered: list[str] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append(str(event_key))
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        await bot_inst._handle_foundation_invest_settlement(
            "fid_expand",
            cname="擴權新創",
            outcome="success",
            company={"_id": "fid_expand", "companyName": "擴權新創", "lastPrice": 200, "listPrice": 200},
        )
        delivered.clear()

        wm = bot_inst._load_log_watermarks().get("fid_expand") or {}
        ord_rule = (wm.get("order_sub_starts") or {}).get("9411:1111") or {}
        trd_rule = (wm.get("trade_sub_starts") or {}).get("9411:1111") or {}
        self.assertNotIn("buy", ord_rule)
        self.assertGreater(int(ord_rule.get("sell") or 0), t_pre)
        self.assertGreater(int(trd_rule.get("start_ms") or 0), t_pre)
        self.assertEqual(trd_rule.get("prev_min_total"), 1_000_000)

        # 擴大範圍前的事件：舊買單與 >=100萬 成交應照常通知；舊賣單與 <100萬 成交應被阻擋
        await bot_inst._on_realtime_order_added(
            {
                "_id": "ord_pre_buy",
                "_source": "log",
                "_catchup": True,
                "companyId": "fid_expand",
                "orderType": "購入",
                "userId": "u1",
                "unitPrice": 200,
                "amount": 5,
                "done": 0,
                "createdAt": {"$date": t_pre},
            }
        )
        await bot_inst._on_realtime_order_added(
            {
                "_id": "ord_pre_sell",
                "_source": "log",
                "_catchup": True,
                "companyId": "fid_expand",
                "orderType": "賣出",
                "userId": "u2",
                "unitPrice": 200,
                "amount": 5,
                "done": 0,
                "createdAt": {"$date": t_pre},
            }
        )
        await bot_inst._on_realtime_trade_added(
            {
                "_id": "trd_pre_big",
                "_catchup": True,
                "companyId": "fid_expand",
                "logType": "交易紀錄",
                "userId": ["u1", "u2"],
                "data": {"price": 200_000, "amount": 6},  # 1,200,000 >= 1,000,000
                "createdAt": {"$date": t_pre},
            }
        )
        await bot_inst._on_realtime_trade_added(
            {
                "_id": "trd_pre_small",
                "_catchup": True,
                "companyId": "fid_expand",
                "logType": "交易紀錄",
                "userId": ["u1", "u2"],
                "data": {"price": 20_000, "amount": 5},  # 100,000 < 1,000,000
                "createdAt": {"$date": t_pre},
            }
        )

        self.assertIn("order:fid_expand:ord_pre_buy", delivered)
        self.assertNotIn("order:fid_expand:ord_pre_sell", delivered)
        self.assertIn("trade:fid_expand:trd_pre_big", delivered)
        self.assertNotIn("trade:fid_expand:trd_pre_small", delivered)

        # 擴大範圍後的新事件：新賣單與小額成交皆應正常通知
        await bot_inst._on_realtime_order_added(
            {
                "_id": "ord_post_sell",
                "_source": "orders",
                "companyId": "fid_expand",
                "orderType": "賣出",
                "userId": "u2",
                "unitPrice": 210,
                "amount": 2,
                "done": 0,
                "createdAt": {"$date": t_post},
            }
        )
        await bot_inst._on_realtime_trade_added(
            {
                "_id": "trd_post_small",
                "companyId": "fid_expand",
                "logType": "交易紀錄",
                "userId": ["u1", "u2"],
                "data": {"price": 200, "amount": 2},
                "createdAt": {"$date": t_post},
            }
        )
        self.assertIn("order:fid_expand:ord_post_sell", delivered)
        self.assertIn("trade:fid_expand:trd_post_small", delivered)

    async def test_runtime_foundation_invest_confirm_seeds_unready_watcher_and_catches_up(self):
        """P2 回歸：DDP 斷線／尚未就緒期間執行期新增新創投資追蹤，確認時應同步預載基準快照至 live watcher，重連後補發斷線異動。"""
        from unittest.mock import AsyncMock
        import acgnbot.foundations as f_mod

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1_900_000_000)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id, "embed": embed})
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        # live watcher 處於斷線／尚未 ready 狀態
        watcher = bot_mod.DDPRealtimeWatcher(on_foundation_changed=bot_inst._on_realtime_foundation_changed)
        watcher._connected = False
        watcher._desired_subs["foundations"] = ("foundationPlan", [])
        bot_inst.realtime = watcher

        fdoc_initial = {
            "_id": "fid_rt_disc",
            "companyName": "斷線新增新創",
            "invest": [{"userId": "u1", "amount": 1000}],
        }

        view = f_mod.FoundationInvestSetupView(
            channel_id=9404,
            owner_id=4004,
            foundation_id="fid_rt_disc",
            company_name="斷線新增新創",
            foundation=fdoc_initial,
            current_auto_follow=("price",),
            is_existing=False,
        )

        fake_interaction = types.SimpleNamespace(
            user=types.SimpleNamespace(id=4004),
            response=types.SimpleNamespace(
                defer=AsyncMock(),
                edit_message=AsyncMock(),
                send_message=AsyncMock(),
            ),
            edit_original_response=AsyncMock(),
        )

        orig_bot = f_mod.bot
        orig_cached = f_mod._get_cached_active_foundation
        orig_resolve = f_mod._resolve_active_foundation
        orig_names = f_mod._resolve_foundation_user_names
        orig_bot_names = bot_mod._resolve_foundation_user_names

        async def _fake_names(uids):
            return {u: f"玩家_{u}" for u in uids}

        f_mod.bot = bot_inst  # type: ignore[assignment]
        f_mod._get_cached_active_foundation = lambda _fid: None  # type: ignore[assignment]
        f_mod._resolve_active_foundation = AsyncMock(return_value=fdoc_initial)  # type: ignore[assignment]
        f_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        bot_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        try:
            await view._on_confirm(fake_interaction)

            # 驗證執行期確認已立刻寫入 SQLite 與 live watcher 的 _foundation_prev_invest
            self.assertEqual(
                watcher._foundation_prev_invest.get("fid_rt_disc"),
                [{"userId": "u1", "amount": 1000}],
            )

            # 模擬 DDP 重連並收到斷線期間的新增／加碼異動
            watcher._connected = True
            watcher._ws = types.SimpleNamespace(send=AsyncMock())
            await watcher._resubscribe_all()
            sub_id = watcher._active_subs["foundations"]
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_rt_disc",
                    "fields": {
                        "companyName": "斷線新增新創",
                        "invest": [
                            {"userId": "u1", "amount": 2500},
                            {"userId": "u2", "amount": 500},
                        ],
                    },
                }
            )
            await watcher._handle_message({"msg": "ready", "subs": [sub_id]})
            await watcher._callback_queue.join()

            # 驗證 foundations 已就緒且文件在記憶體中時，only_if_unready=True 不會污染 _foundation_prev_invest
            watcher.seed_foundation_invest_snapshots(
                {"fid_rt_disc": [{"userId": "u1", "amount": 1000}]},
                only_if_unready=True,
            )
            self.assertNotIn("fid_rt_disc", watcher._foundation_prev_invest)
        finally:
            f_mod.bot = orig_bot  # type: ignore[assignment]
            f_mod._get_cached_active_foundation = orig_cached  # type: ignore[assignment]
            f_mod._resolve_active_foundation = orig_resolve  # type: ignore[assignment]
            f_mod._resolve_foundation_user_names = orig_names  # type: ignore[assignment]
            bot_mod._resolve_foundation_user_names = orig_bot_names  # type: ignore[assignment]
            await watcher.stop()

        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0]["ch_id"], 9404)

    async def test_reconnect_sync_new_subscriber_skips_pre_subscription_invest_changes(self):
        """P2 回歸：DDP 重連同步（已保存舊快照、尚未 READY）期間新加入的訂閱者不得收到訂閱前異動，既有訂閱者仍完整補發。"""
        from unittest.mock import AsyncMock
        import acgnbot.foundations as f_mod

        # 既有訂閱者 A (ch 9501, user 101)
        self.store.upsert_foundation_invest_alert(9501, 101, "fid_rsync", "重連競態新創", ("price",))
        self.store.upsert_foundation_invest_alert(9503, 103, "fid_rsync_mid", "重連續投新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1_900_000_000)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append(
                {
                    "event_key": event_key,
                    "ch_id": ch_id,
                    "uids": list(recipient_user_ids or []),
                    "desc": str(getattr(embed, "description", "") or ""),
                    "fields": [(f["name"] if isinstance(f, dict) else f.name, f["value"] if isinstance(f, dict) else f.value) for f in getattr(embed, "fields", [])],
                }
            )
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        watcher = bot_mod.DDPRealtimeWatcher(on_foundation_changed=bot_inst._on_realtime_foundation_changed)
        watcher._connected = True
        watcher._ws = types.SimpleNamespace(send=AsyncMock())
        watcher._desired_subs["foundations"] = ("foundationPlan", [])
        # 斷線前 docs["foundations"] 已有舊快照 (u1=1000)
        watcher.docs["foundations"]["fid_rsync"] = {
            "_id": "fid_rsync",
            "companyName": "重連競態新創",
            "invest": [{"userId": "u1", "amount": 1000}],
        }
        watcher.docs["foundations"]["fid_rsync_mid"] = {
            "_id": "fid_rsync_mid",
            "companyName": "重連續投新創",
            "invest": [{"userId": "u1", "amount": 1000}],
        }
        bot_inst.realtime = watcher

        # 觸發重連：_resubscribe_all() 將舊快照移入 _foundation_prev_invest 並清空 docs["foundations"]，此時尚未收到 ready
        await watcher._resubscribe_all()
        sub_id = watcher._active_subs["foundations"]
        self.assertIn("fid_rsync", watcher._foundation_prev_invest)
        self.assertNotIn("foundations", watcher._ready_keys)

        fdoc_b_confirm = {
            "_id": "fid_rsync",
            "companyName": "重連競態新創",
            "invest": [{"userId": "u1", "amount": 1000}, {"userId": "u2", "amount": 2000}],
        }
        fdoc_mid_confirm = {
            "_id": "fid_rsync_mid",
            "companyName": "重連續投新創",
            "invest": [{"userId": "u1", "amount": 1000}, {"userId": "u2", "amount": 2000}],
        }

        orig_bot = f_mod.bot
        orig_cached = f_mod._get_cached_active_foundation
        orig_resolve = f_mod._resolve_active_foundation
        orig_names = f_mod._resolve_foundation_user_names
        orig_bot_names = bot_mod._resolve_foundation_user_names

        async def _fake_names(uids):
            return {u: f"玩家_{u}" for u in uids}

        async def _fake_resolve(fid):
            return fdoc_b_confirm if fid == "fid_rsync" else fdoc_mid_confirm

        f_mod.bot = bot_inst  # type: ignore[assignment]
        f_mod._get_cached_active_foundation = lambda _fid: None  # type: ignore[assignment]
        f_mod._resolve_active_foundation = _fake_resolve  # type: ignore[assignment]
        f_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        bot_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        try:
            # 在尚未 READY 期間，新使用者 B (ch 9502) 與 D (ch 9504) 透過互動面板確認新訂閱
            view_b = f_mod.FoundationInvestSetupView(
                channel_id=9502,
                owner_id=202,
                foundation_id="fid_rsync",
                company_name="重連競態新創",
                foundation=fdoc_b_confirm,
                current_auto_follow=("price",),
                is_existing=False,
            )
            view_d = f_mod.FoundationInvestSetupView(
                channel_id=9504,
                owner_id=204,
                foundation_id="fid_rsync_mid",
                company_name="重連續投新創",
                foundation=fdoc_mid_confirm,
                current_auto_follow=("price",),
                is_existing=False,
            )
            fake_ix_b = types.SimpleNamespace(
                user=types.SimpleNamespace(id=202),
                response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
                edit_original_response=AsyncMock(),
            )
            fake_ix_d = types.SimpleNamespace(
                user=types.SimpleNamespace(id=204),
                response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
                edit_original_response=AsyncMock(),
            )
            await view_b._on_confirm(fake_ix_b)
            await view_d._on_confirm(fake_ix_d)

            # 收到重連後的 added + ready：
            # - fid_rsync 停在 u1+u2（B 訂閱後無新投資）
            # - fid_rsync_mid 在 D 訂閱後又多了 u3=3000
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_rsync",
                    "fields": {
                        "companyName": "重連競態新創",
                        "invest": [{"userId": "u1", "amount": 1000}, {"userId": "u2", "amount": 2000}],
                    },
                }
            )
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_rsync_mid",
                    "fields": {
                        "companyName": "重連續投新創",
                        "invest": [
                            {"userId": "u1", "amount": 1000},
                            {"userId": "u2", "amount": 2000},
                            {"userId": "u3", "amount": 3000},
                        ],
                    },
                }
            )
            await watcher._handle_message({"msg": "ready", "subs": [sub_id]})
            await watcher._callback_queue.join()

            # 驗證 fid_rsync：僅既有訂閱者 A (9501) 收到 u2 補發；新訂閱者 B (9502) 不得收到
            rsync_chs = [d["ch_id"] for d in delivered if d["ch_id"] in (9501, 9502)]
            self.assertEqual(rsync_chs, [9501])

            # 驗證 fid_rsync_mid：A (9503) 收到 u2+u3；D (9504) 僅收到訂閱後的 u3（不含 u2）
            d_9503 = [d for d in delivered if d["ch_id"] == 9503]
            d_9504 = [d for d in delivered if d["ch_id"] == 9504]
            self.assertEqual(len(d_9503), 1)
            self.assertEqual(len(d_9504), 1)
            txt_9503 = d_9503[0]["desc"] + " ".join(v for _, v in d_9503[0]["fields"])
            txt_9504 = d_9504[0]["desc"] + " ".join(v for _, v in d_9504[0]["fields"])
            self.assertIn("玩家_u2", txt_9503)
            self.assertIn("玩家_u3", txt_9503)
            self.assertNotIn("玩家_u2", txt_9504)
            self.assertIn("玩家_u3", txt_9504)

            # 後續即時新投資 u4=4000 進來時，A (9501) 與 B (9502) 皆應正常收到
            delivered.clear()
            await watcher._handle_message(
                {
                    "msg": "changed",
                    "collection": "foundations",
                    "id": "fid_rsync",
                    "fields": {
                        "invest": [
                            {"userId": "u1", "amount": 1000},
                            {"userId": "u2", "amount": 2000},
                            {"userId": "u4", "amount": 4000},
                        ],
                    },
                }
            )
            await watcher._callback_queue.join()
            self.assertEqual(sorted(d["ch_id"] for d in delivered), [9501, 9502])
        finally:
            f_mod.bot = orig_bot  # type: ignore[assignment]
            f_mod._get_cached_active_foundation = orig_cached  # type: ignore[assignment]
            f_mod._resolve_active_foundation = orig_resolve  # type: ignore[assignment]
            f_mod._resolve_foundation_user_names = orig_names  # type: ignore[assignment]
            bot_mod._resolve_foundation_user_names = orig_bot_names  # type: ignore[assignment]
            await watcher.stop()

    async def test_foundation_invest_snapshot_write_failure_retries_and_persists(self):
        """P2 回歸：新創投資基準快照寫入 SQLite 暫時失敗時，應標記 dirty 並由背景重試成功落盤。"""
        from unittest.mock import AsyncMock
        import sqlite3

        self.store.upsert_foundation_invest_alert(9506, 506, "fid_wfail", "寫入重試新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))

        orig_set_meta = self.store.set_meta
        fail_writes = {"locked": True}

        def _flaky_set_meta(key: str, value: str) -> None:
            if fail_writes["locked"] and key in ("foundation_invest_snapshots", "foundation_invest_sub_baselines"):
                raise sqlite3.OperationalError("database is locked")
            orig_set_meta(key, value)

        self.store.set_meta = _flaky_set_meta  # type: ignore[method-assign]
        try:
            ok1 = bot_inst._update_foundation_invest_snapshot("fid_wfail", [{"userId": "u1", "amount": 1000}])
            self.assertFalse(ok1)
            self.assertTrue(bot_inst._foundation_snapshots_dirty)
            self.assertEqual(
                bot_inst._foundation_snapshots_pending_upserts.get("fid_wfail"),
                [{"userId": "u1", "amount": 1000}],
            )
            # 鎖定尚未解除時重試應保持 dirty
            self.assertFalse(await bot_inst._retry_foundation_invest_snapshots_if_needed())
            self.assertTrue(bot_inst._foundation_snapshots_dirty)

            # SQLite 恢復後背景補寫應成功並清除 dirty
            fail_writes["locked"] = False
            self.assertTrue(await bot_inst._retry_foundation_invest_snapshots_if_needed())
            self.assertFalse(bot_inst._foundation_snapshots_dirty)
            self.assertEqual(bot_inst._foundation_snapshots_pending_upserts, {})

            # 驗證磁碟已實際落盤，可供後續完整重啟還原
            restored = bot_inst._restore_foundation_invest_snapshots_for_realtime()
            self.assertEqual(restored.get("fid_wfail"), [{"userId": "u1", "amount": 1000}])
        finally:
            self.store.set_meta = orig_set_meta  # type: ignore[method-assign]

    async def test_foundation_invest_snapshot_startup_restore_failure_retries_and_catches_up_after_ready(self):
        """P2 回歸：啟動讀取持久化投資快照因 SQLite 暫時鎖定失敗，即使 DDP foundations 已先 ready，恢復後仍應補載並補發停機期間異動。"""
        from unittest.mock import AsyncMock
        import sqlite3
        import acgnbot.foundations as f_mod

        self.store.upsert_foundation_invest_alert(9507, 507, "fid_rfail", "重試補載新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1_900_000_000)

        # 停機前已持久化基準快照 (u1=1000)
        self.assertTrue(bot_inst._update_foundation_invest_snapshot("fid_rfail", [{"userId": "u1", "amount": 1000}]))

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "ch_id": ch_id})
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        watcher = bot_mod.DDPRealtimeWatcher(on_foundation_changed=bot_inst._on_realtime_foundation_changed)
        watcher._connected = True
        watcher._ws = types.SimpleNamespace(send=AsyncMock())
        watcher._desired_subs["foundations"] = ("foundationPlan", [])
        bot_inst.realtime = watcher

        # 模擬啟動時 SQLite 鎖定導致首次還原失敗 -> 標記 restore-pending
        bot_inst._foundation_snapshots_restore_pending = True

        orig_get_meta = self.store.get_meta
        fail_reads = {"locked": True}

        def _flaky_get_meta(key: str):
            if fail_reads["locked"] and key == "foundation_invest_snapshots":
                raise sqlite3.OperationalError("database is locked")
            return orig_get_meta(key)

        self.store.get_meta = _flaky_get_meta  # type: ignore[method-assign]

        orig_names = f_mod._resolve_foundation_user_names
        orig_bot_names = bot_mod._resolve_foundation_user_names

        async def _fake_names(uids):
            return {u: f"玩家_{u}" for u in uids}

        f_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        bot_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        try:
            # DDP 在 SQLite 恢復前就先完成 added + ready（停機期間 u1 加碼至 2500 且新增 u2=500）
            await watcher._resubscribe_all()
            sub_id = watcher._active_subs["foundations"]
            await watcher._handle_message(
                {
                    "msg": "added",
                    "collection": "foundations",
                    "id": "fid_rfail",
                    "fields": {
                        "companyName": "重試補載新創",
                        "invest": [{"userId": "u1", "amount": 2500}, {"userId": "u2", "amount": 500}],
                    },
                }
            )
            await watcher._handle_message({"msg": "ready", "subs": [sub_id]})
            await watcher._callback_queue.join()
            self.assertIn("foundations", watcher._ready_keys)
            self.assertEqual(delivered, [])

            # SQLite 仍鎖定時重試必須維持 restore-pending
            self.assertFalse(await bot_inst._retry_foundation_invest_snapshots_if_needed())
            self.assertTrue(bot_inst._foundation_snapshots_restore_pending)

            # SQLite 恢復後背景重試應補載快照、比對已 ready 的記憶體文件並補發停機期間異動
            fail_reads["locked"] = False
            self.assertTrue(await bot_inst._retry_foundation_invest_snapshots_if_needed())
            self.assertFalse(bot_inst._foundation_snapshots_restore_pending)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["ch_id"], 9507)

            # 確認磁碟快照已更新為最新狀態
            self.assertEqual(
                bot_inst._load_foundation_invest_snapshots().get("fid_rfail"),
                [{"userId": "u1", "amount": 2500}, {"userId": "u2", "amount": 500}],
            )
        finally:
            self.store.get_meta = orig_get_meta  # type: ignore[method-assign]
            f_mod._resolve_foundation_user_names = orig_names  # type: ignore[assignment]
            bot_mod._resolve_foundation_user_names = orig_bot_names  # type: ignore[assignment]
            await watcher.stop()

    async def test_restore_and_concurrent_confirm_preserve_new_subscriber_baseline(self):
        """P2 回歸：背景快照還原與新訂閱確認並行執行時，受 _meta_json_lock 協調不得誤刪剛建立的個別投資基準。"""
        from unittest.mock import AsyncMock
        import acgnbot.foundations as f_mod

        # 既有訂閱者 A (ch 9601, user 601) 與舊快照
        self.store.upsert_foundation_invest_alert(9601, 601, "fid_race_rst", "並行還原新創", ("price",))

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        # 使用真實 asyncio.to_thread 讓還原與確認在背景執行緒真並行競爭 _meta_json_lock
        bot_inst._run_db = lambda fn, *a, **kw: asyncio.to_thread(fn, *a, **kw)
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1_900_000_000)

        self.assertTrue(bot_inst._update_foundation_invest_snapshot("fid_race_rst", [{"userId": "u1", "amount": 1000}]))

        # 在 list_all_foundation_invest_alerts 中加入短暫延遲，確保還原與新訂閱確認確實重疊執行
        orig_list_all = self.store.list_all_foundation_invest_alerts
        entered_restore = threading.Event()

        def _slow_list_all():
            entered_restore.set()
            bot_mod.time.sleep(0.05)
            return orig_list_all()

        self.store.list_all_foundation_invest_alerts = _slow_list_all  # type: ignore[method-assign]

        fdoc_b = {
            "_id": "fid_race_rst",
            "companyName": "並行還原新創",
            "invest": [{"userId": "u1", "amount": 1000}, {"userId": "u2", "amount": 2000}],
        }
        view_b = f_mod.FoundationInvestSetupView(
            channel_id=9602,
            owner_id=602,
            foundation_id="fid_race_rst",
            company_name="並行還原新創",
            foundation=fdoc_b,
            current_auto_follow=("price",),
            is_existing=False,
        )
        fake_ix_b = types.SimpleNamespace(
            user=types.SimpleNamespace(id=602),
            response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

        orig_bot = f_mod.bot
        orig_cached = f_mod._get_cached_active_foundation
        orig_resolve = f_mod._resolve_active_foundation
        f_mod.bot = bot_inst  # type: ignore[assignment]
        f_mod._get_cached_active_foundation = lambda _fid: None  # type: ignore[assignment]
        f_mod._resolve_active_foundation = AsyncMock(return_value=fdoc_b)  # type: ignore[assignment]
        try:
            t_restore = asyncio.create_task(bot_inst._run_db(bot_inst._restore_foundation_invest_snapshots_for_realtime))
            await asyncio.to_thread(entered_restore.wait, 1.0)
            t_confirm = asyncio.create_task(view_b._on_confirm(fake_ix_b))
            await asyncio.gather(t_restore, t_confirm)

            # 無論先後順序，B (9602:602) 的個別基準必須同時保留於記憶體與 SQLite
            mem_base = bot_inst._get_foundation_invest_sub_baselines("fid_race_rst").get("9602:602")
            db_base = bot_inst._load_foundation_invest_sub_baselines_from_db().get("fid_race_rst", {}).get("9602:602")
            expected = [{"userId": "u1", "amount": 1000}, {"userId": "u2", "amount": 2000}]
            self.assertEqual(mem_base, expected)
            self.assertEqual(db_base, expected)

            # 再跑一次還原亦不得清除 B 的基準
            bot_inst._restore_foundation_invest_snapshots_for_realtime()
            self.assertEqual(
                bot_inst._get_foundation_invest_sub_baselines("fid_race_rst").get("9602:602"),
                expected,
            )
        finally:
            self.store.list_all_foundation_invest_alerts = orig_list_all  # type: ignore[method-assign]
            f_mod.bot = orig_bot  # type: ignore[assignment]
            f_mod._get_cached_active_foundation = orig_cached  # type: ignore[assignment]
            f_mod._resolve_active_foundation = orig_resolve  # type: ignore[assignment]

    async def test_foundation_invest_confirm_rolls_back_atomically_on_baseline_write_failure(self):
        """P2 回歸：新訂閱寫入個別起始基準失敗時，SQLite 交易必須整體回滾，不可殘留無基準的訂閱亦不得回報成功。"""
        from unittest.mock import AsyncMock
        import acgnbot.foundations as f_mod

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1_900_000_000)

        # 建立 SQLite trigger 模擬寫入 foundation_invest_sub_baselines 時失敗，驗證同一交易自動回滾
        with self.store._connect() as conn:
            conn.execute(
                """
                CREATE TRIGGER trg_fail_sub_baseline_ins
                BEFORE INSERT ON bot_meta
                WHEN NEW.key = 'foundation_invest_sub_baselines'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated baseline write failure');
                END;
                """
            )
            conn.execute(
                """
                CREATE TRIGGER trg_fail_sub_baseline_upd
                BEFORE UPDATE ON bot_meta
                WHEN NEW.key = 'foundation_invest_sub_baselines'
                BEGIN
                    SELECT RAISE(ABORT, 'simulated baseline write failure');
                END;
                """
            )

        fdoc = {
            "_id": "fid_atomic_fail",
            "companyName": "原子回滾新創",
            "invest": [{"userId": "u1", "amount": 1000}],
        }
        view = f_mod.FoundationInvestSetupView(
            channel_id=9605,
            owner_id=605,
            foundation_id="fid_atomic_fail",
            company_name="原子回滾新創",
            foundation=fdoc,
            current_auto_follow=("price",),
            is_existing=False,
        )
        fake_ix = types.SimpleNamespace(
            user=types.SimpleNamespace(id=605),
            response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

        orig_bot = f_mod.bot
        orig_cached = f_mod._get_cached_active_foundation
        orig_resolve = f_mod._resolve_active_foundation
        f_mod.bot = bot_inst  # type: ignore[assignment]
        f_mod._get_cached_active_foundation = lambda _fid: None  # type: ignore[assignment]
        f_mod._resolve_active_foundation = AsyncMock(return_value=fdoc)  # type: ignore[assignment]
        try:
            await view._on_confirm(fake_ix)
        finally:
            f_mod.bot = orig_bot  # type: ignore[assignment]
            f_mod._get_cached_active_foundation = orig_cached  # type: ignore[assignment]
            f_mod._resolve_active_foundation = orig_resolve  # type: ignore[assignment]
            with self.store._connect() as conn:
                conn.execute("DROP TRIGGER IF EXISTS trg_fail_sub_baseline_ins")
                conn.execute("DROP TRIGGER IF EXISTS trg_fail_sub_baseline_upd")

        # 1) 不得回報訂閱成功，應回覆失敗訊息
        fake_ix.edit_original_response.assert_awaited_once()
        err_content = str(fake_ix.edit_original_response.await_args.kwargs.get("content") or "")
        self.assertIn("儲存新創投資追蹤失敗", err_content)
        self.assertNotIn("已訂閱", err_content)

        # 2) SQLite foundation_invest_alerts 與記憶體基準均不得殘留半成品紀錄
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_atomic_fail"), [])
        self.assertEqual(bot_inst._get_foundation_invest_sub_baselines("fid_atomic_fail"), {})

    async def test_stale_setup_panel_confirm_does_not_overwrite_existing_subscriber_baseline(self):
        """P2 回歸：同時開啟兩個尚未訂閱的設定面板，第一個確認後發生新投資，第二個舊面板再確認時不得覆寫既有起始基準。"""
        from unittest.mock import AsyncMock
        import acgnbot.foundations as f_mod

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._meta_json_lock = threading.Lock()
        bot_inst.is_blacklisted = lambda _uid: False
        bot_inst._foundation_invest_lock_stripes = [asyncio.Lock() for _ in range(4)]
        bot_inst._settled_foundation_ids = set()
        bot_inst._in_flight_events = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst._run_db = AsyncMock(side_effect=lambda fn, *a, **kw: fn(*a, **kw))
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1_900_000_000)

        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            fields = [
                (
                    f["name"] if isinstance(f, dict) else f.name,
                    f["value"] if isinstance(f, dict) else f.value,
                )
                for f in getattr(embed, "fields", [])
            ]
            delivered.append(
                {
                    "event_key": event_key,
                    "ch_id": ch_id,
                    "desc": str(getattr(embed, "description", "") or ""),
                    "fields": fields,
                }
            )
            return types.SimpleNamespace(id=1), "ok"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        fdoc_t1 = {
            "_id": "fid_stale_panel",
            "companyName": "舊面板測試新創",
            "invest": [{"userId": "u1", "amount": 1000}],
        }
        fdoc_t2 = {
            "_id": "fid_stale_panel",
            "companyName": "舊面板測試新創",
            "invest": [{"userId": "u1", "amount": 1000}, {"userId": "u2", "amount": 2000}],
        }

        # 兩個面板同時在「尚未訂閱」狀態下建立（is_existing 皆為 False）
        panel_1 = f_mod.FoundationInvestSetupView(
            channel_id=9701,
            owner_id=701,
            foundation_id="fid_stale_panel",
            company_name="舊面板測試新創",
            foundation=fdoc_t1,
            current_auto_follow=("price",),
            is_existing=False,
        )
        panel_2 = f_mod.FoundationInvestSetupView(
            channel_id=9701,
            owner_id=701,
            foundation_id="fid_stale_panel",
            company_name="舊面板測試新創",
            foundation=fdoc_t1,
            current_auto_follow=("price", "trade"),
            is_existing=False,
        )

        ix_1 = types.SimpleNamespace(
            user=types.SimpleNamespace(id=701),
            response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
            edit_original_response=AsyncMock(),
        )
        ix_2 = types.SimpleNamespace(
            user=types.SimpleNamespace(id=701),
            response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock(), send_message=AsyncMock()),
            edit_original_response=AsyncMock(),
        )

        orig_bot = f_mod.bot
        orig_cached = f_mod._get_cached_active_foundation
        orig_resolve = f_mod._resolve_active_foundation
        orig_names = f_mod._resolve_foundation_user_names
        orig_bot_names = bot_mod._resolve_foundation_user_names

        async def _fake_names(uids):
            return {u: f"玩家_{u}" for u in uids}

        current_fdoc = {"doc": fdoc_t1}
        f_mod.bot = bot_inst  # type: ignore[assignment]
        f_mod._get_cached_active_foundation = lambda _fid: None  # type: ignore[assignment]
        f_mod._resolve_active_foundation = AsyncMock(side_effect=lambda _fid: current_fdoc["doc"])  # type: ignore[assignment]
        f_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        bot_mod._resolve_foundation_user_names = _fake_names  # type: ignore[assignment]
        try:
            # 1) 第一個面板確認成功，建立訂閱與起始基準 (u1=1000)
            await panel_1._on_confirm(ix_1)
            expected_base = [{"userId": "u1", "amount": 1000}]
            self.assertEqual(
                bot_inst._get_foundation_invest_sub_baselines("fid_stale_panel").get("9701:701"),
                expected_base,
            )

            # 2) 在 DDP 回呼尚未執行前發生新投資 u2=2000，此時使用者再按第二個舊面板確認
            current_fdoc["doc"] = fdoc_t2
            await panel_2._on_confirm(ix_2)

            # 驗證第二個舊面板確認後，仍保留最初建立的基準 (u1=1000)，且 auto_follow 已更新為最新選項
            self.assertEqual(
                bot_inst._get_foundation_invest_sub_baselines("fid_stale_panel").get("9701:701"),
                expected_base,
            )
            self.assertEqual(
                bot_inst._load_foundation_invest_sub_baselines_from_db().get("fid_stale_panel", {}).get("9701:701"),
                expected_base,
            )
            sub_after = self.store.get_foundation_invest_alert(9701, 701, "fid_stale_panel")
            self.assertIsNotNone(sub_after)
            self.assertEqual(sub_after.auto_follow_types, ("price", "trade"))
            # 驗證資料庫層直接呼叫也不得無條件覆寫既有訂閱基準
            created_again = self.store.upsert_foundation_invest_alert(
                9701,
                701,
                "fid_stale_panel",
                "舊面板測試新創",
                ("price", "trade"),
                initial_sub_baseline=fdoc_t2["invest"],
            )
            self.assertFalse(created_again)
            self.assertEqual(
                bot_inst._load_foundation_invest_sub_baselines_from_db().get("fid_stale_panel", {}).get("9701:701"),
                expected_base,
            )

            # 3) 隨後 DDP 異動回呼執行（old_invest=[] -> fdoc_t2）：應正常通知 u2=2000，不得跳過
            await bot_inst._on_realtime_foundation_changed(fdoc_t2, [])
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["ch_id"], 9701)
            txt = delivered[0]["desc"] + " ".join(v for _, v in delivered[0]["fields"])
            self.assertIn("玩家_u2", txt)
            self.assertNotIn("玩家_u1", txt)
        finally:
            f_mod.bot = orig_bot  # type: ignore[assignment]
            f_mod._get_cached_active_foundation = orig_cached  # type: ignore[assignment]
            f_mod._resolve_active_foundation = orig_resolve  # type: ignore[assignment]
            f_mod._resolve_foundation_user_names = orig_names  # type: ignore[assignment]
            bot_mod._resolve_foundation_user_names = orig_bot_names  # type: ignore[assignment]

    async def test_new_round_notifies_cleared_subscribers_per_channel_and_retries_pending(self):
        """換季時即使未開啟系統監控頻道，也應按頻道彙整通知非黑名單受影響訂閱者，並支援暫時失敗後 pending 重試。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        self.store.set_meta("current_round_id", "round_old")
        self.store.add_blacklisted_user(999, reason="blocked")

        # 頻道 8101：u1（定時 + 股價）、u2（指定價位）、999（黑名單，不應出現在通知中）
        self.store.upsert_scheduled_sub(8101, 101, "c1", "測試公司A", 60)
        self.store.upsert_price_alert(8101, 101, "c1", "測試公司A", 100, 100)
        self.store.add_target_price_alert(8101, 102, "c1", "測試公司A", "last", "above", 100)
        self.store.upsert_trade_alert(8101, 999, "c1", "測試公司A")

        # 頻道 8102：u3（新創投資追蹤），首次模擬暫時失敗進入 pending，後續重試應成功送出
        self.store.upsert_foundation_invest_alert(8102, 103, "f1", "測試新創A", ("price",))

        # 頻道 8103：僅有保留項目（新創開辦與市場事件），不應收到訂閱解除通知
        self.store.upsert_foundation_alert(8103, 104)
        self.store.upsert_market_event_alert(8103, 104, "high_price")

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = {999}
        bot_inst.api = SimpleNamespace(
            _cache={},
            get_current_round=AsyncMock(
                return_value={
                    "_id": "round_new",
                    "beginDate": {"$date": 1700000000000},
                    "endDate": {"$date": 1707776000000},
                }
            ),
        )
        bot_inst._check_and_run_museum_refresh = AsyncMock()
        bot_inst.sync_realtime_watchers = AsyncMock()
        bot_inst._send_system_status_notice = AsyncMock()

        sent_calls: list[dict] = []
        fail_first_8102 = {"done": False}

        async def fake_send(
            channel_id,
            *,
            content=None,
            embed=None,
            allowed_mentions=None,
            recipient_user_ids=None,
            content_without_mentions=None,
        ):
            if channel_id == 8102 and not fail_first_8102["done"]:
                fail_first_8102["done"] = True
                return (None, "transient")
            sent_calls.append(
                {
                    "channel_id": channel_id,
                    "content": content or "",
                    "title": embed.title if embed else "",
                    "desc": embed.description if embed else "",
                    "fields": [(f["name"], f["value"]) if isinstance(f, dict) else (f.name, f.value) for f in (embed.fields if embed else [])],
                    "recipient_user_ids": list(recipient_user_ids or []),
                }
            )
            return (SimpleNamespace(id=5000 + len(sent_calls)), "ok")

        bot_inst._send_channel_notification = fake_send  # type: ignore[method-assign]

        # 系統監控頻道刻意維持關閉（預設未設定）
        self.assertIsNone(bot_inst.get_system_notify_config())

        await bot_inst._sync_round_state_once()

        # 系統公告略過，但頻道 8101 應立即送達、8102 應寫入 pending、8103 不應被通知
        bot_inst._send_system_status_notice.assert_not_awaited()
        self.assertEqual(len(sent_calls), 1)
        first = sent_calls[0]
        self.assertEqual(first["channel_id"], 8101)
        self.assertEqual(first["recipient_user_ids"], [101, 102])
        self.assertIn("<@101>", first["content"])
        self.assertIn("<@102>", first["content"])
        self.assertNotIn("<@999>", first["content"])
        field_text = " ".join(v for _, v in first["fields"])
        self.assertIn("定時推播訂閱：`1` 筆", field_text)
        self.assertIn("股價變動通知：`1` 筆", field_text)
        self.assertIn("指定價位通知：`1` 筆", field_text)
        self.assertNotIn("即時成交追蹤", field_text)
        self.assertIn("/sub_foundation", field_text)

        # 檢查 8102 已落地為 pending 且帶有 skip_subscription_recheck=True
        with self.store._connect() as conn:
            conn.execute(
                "UPDATE notification_deliveries SET next_retry_at = 0 WHERE event_key = ?",
                ("new_round_unsub:round_new",),
            )
        pending = self.store.list_due_pending_deliveries()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["event_key"], "new_round_unsub:round_new")
        self.assertEqual(pending[0]["channel_id"], 8102)
        payload = json.loads(pending[0]["payload_json"])
        self.assertTrue(payload.get("skip_subscription_recheck"))
        self.assertEqual(payload.get("recipient_user_ids"), [103])

        # 執行 pending 重試：即使訂閱表已被清空，因 skip_subscription_recheck=True 仍應補發成功
        await bot_inst._retry_pending_deliveries()
        self.assertEqual(len(sent_calls), 2)
        second = sent_calls[1]
        self.assertEqual(second["channel_id"], 8102)
        self.assertEqual(second["recipient_user_ids"], [103])
        self.assertIn("<@103>", second["content"])
        self.assertEqual(self.store.list_due_pending_deliveries(), [])

    async def test_new_round_unsub_outbox_recovers_after_watcher_sync_failure(self):
        """P2 回歸：cleanup_for_new_round 提交並更新 current_round_id 後若 sync_realtime_watchers 拋錯，下一輪同賽季排程仍須從持久化 outbox 補發通知。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        self.store.set_meta("current_round_id", "round_old")
        self.store.upsert_scheduled_sub(8201, 201, "c1", "測試公司A", 60)
        self.store.upsert_price_alert(8202, 202, "c2", "測試公司B", 100, 100)

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst.api = SimpleNamespace(
            _cache={},
            get_current_round=AsyncMock(
                return_value={
                    "_id": "round_new",
                    "beginDate": {"$date": 1700000000000},
                    "endDate": {"$date": 1707776000000},
                }
            ),
        )
        bot_inst._check_and_run_museum_refresh = AsyncMock()
        bot_inst._send_system_status_notice = AsyncMock()
        bot_inst.sync_realtime_watchers = AsyncMock(side_effect=RuntimeError("ddp watcher sync failed"))

        sent_calls: list[dict] = []

        async def fake_send(
            channel_id,
            *,
            content=None,
            embed=None,
            allowed_mentions=None,
            recipient_user_ids=None,
            content_without_mentions=None,
        ):
            sent_calls.append(
                {
                    "channel_id": channel_id,
                    "content": content or "",
                    "recipient_user_ids": list(recipient_user_ids or []),
                }
            )
            return (SimpleNamespace(id=6000 + len(sent_calls)), "ok")

        bot_inst._send_channel_notification = fake_send  # type: ignore[method-assign]

        # 第一次執行：清理與 current_round_id 已寫入，但在 sync_realtime_watchers 處失敗中止
        with self.assertRaises(RuntimeError):
            await bot_inst._sync_round_state_once()

        self.assertEqual(self.store.get_meta("current_round_id"), "round_new")
        self.assertEqual(sent_calls, [])
        self.assertIsNotNone(self.store.get_pending_new_round_unsub_notice())

        # 第二次執行（模擬 5 分鐘後重試或程序重啟）：即使 new_round_id == saved_round_id，也應從持久化 outbox 補發完畢
        bot_inst.sync_realtime_watchers = AsyncMock()
        await bot_inst._sync_round_state_once()

        self.assertEqual(len(sent_calls), 2)
        self.assertEqual([c["channel_id"] for c in sent_calls], [8201, 8202])
        self.assertIn("<@201>", sent_calls[0]["content"])
        self.assertIn("<@202>", sent_calls[1]["content"])
        self.assertIsNone(self.store.get_pending_new_round_unsub_notice())

    async def test_new_round_unsub_notice_batches_large_mention_lists_without_truncation(self):
        """P3 回歸：單一頻道大量受影響使用者（超過 2000 字元與單批上限）時，應自動分批發送且每位使用者提及皆完整無截斷。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        self.store.set_meta("current_round_id", "round_old")
        # 130 位 18 位數 Discord Snowflake ID，單批完整提及字串 > 2800 字元
        user_ids = [100_000_000_000_000_000 + i for i in range(130)]
        for uid in user_ids:
            self.store.upsert_scheduled_sub(8301, uid, "c1", "熱門公司", 60)

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst.api = SimpleNamespace(
            _cache={},
            get_current_round=AsyncMock(
                return_value={
                    "_id": "round_big",
                    "beginDate": {"$date": 1700000000000},
                    "endDate": {"$date": 1707776000000},
                }
            ),
        )
        bot_inst._check_and_run_museum_refresh = AsyncMock()
        bot_inst._send_system_status_notice = AsyncMock()
        bot_inst.sync_realtime_watchers = AsyncMock()

        sent_batches: list[dict] = []

        async def fake_send(
            channel_id,
            *,
            content=None,
            embed=None,
            allowed_mentions=None,
            recipient_user_ids=None,
            content_without_mentions=None,
        ):
            sent_batches.append(
                {
                    "channel_id": channel_id,
                    "content": content or "",
                    "title": embed.title if embed else "",
                    "recipient_user_ids": list(recipient_user_ids or []),
                }
            )
            return (SimpleNamespace(id=7000 + len(sent_batches)), "ok")

        bot_inst._send_channel_notification = fake_send  # type: ignore[method-assign]

        await bot_inst._sync_round_state_once()

        self.assertGreaterEqual(len(sent_batches), 2)
        covered_uids: set[int] = set()
        for b_idx, batch in enumerate(sent_batches, start=1):
            self.assertEqual(batch["channel_id"], 8301)
            self.assertLessEqual(len(batch["content"]), 2000)
            self.assertIn(f"第 {b_idx}/{len(sent_batches)} 批", batch["title"])
            self.assertLessEqual(len(batch["recipient_user_ids"]), 80)
            for uid in batch["recipient_user_ids"]:
                self.assertIn(f"<@{uid}>", batch["content"])
                covered_uids.add(uid)

        self.assertEqual(covered_uids, set(user_ids))
        self.assertIsNone(self.store.get_pending_new_round_unsub_notice())

    async def test_new_round_unsub_multi_round_outbox_survives_next_round_and_flushes_both(self):
        """P2 回歸：舊賽季 outbox 尚有未處理頻道時若已進入下一賽季，兩季 outbox 須同時保留並在恢復後依序全數送達。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        self.store.set_meta("current_round_id", "round_0")
        self.store.upsert_scheduled_sub(8401, 401, "c1", "第一季公司", 60)

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._check_and_run_museum_refresh = AsyncMock()
        bot_inst._send_system_status_notice = AsyncMock()
        bot_inst.sync_realtime_watchers = AsyncMock()

        current_round_box = {
            "doc": {
                "_id": "round_1",
                "beginDate": {"$date": 1700000000000},
                "endDate": {"$date": 1707776000000},
            }
        }
        bot_inst.api = SimpleNamespace(
            _cache={},
            get_current_round=AsyncMock(side_effect=lambda use_cache=False: current_round_box["doc"]),
        )

        # 模擬送達通道暫時拋錯，使 round_1 的頻道 8401 保留於 outbox
        sent_calls: list[dict] = []
        fail_deliver = {"active": True}

        async def fake_send(
            channel_id,
            *,
            content=None,
            embed=None,
            allowed_mentions=None,
            recipient_user_ids=None,
            content_without_mentions=None,
        ):
            if fail_deliver["active"]:
                raise RuntimeError("temporary delivery outage")
            sent_calls.append(
                {
                    "channel_id": channel_id,
                    "content": content or "",
                    "desc": embed.description if embed else "",
                    "recipient_user_ids": list(recipient_user_ids or []),
                }
            )
            return (SimpleNamespace(id=8000 + len(sent_calls)), "ok")

        bot_inst._send_channel_notification = fake_send  # type: ignore[method-assign]

        # 1) 切換至 round_1：8401 發送拋錯，outbox 保留 round_1
        await bot_inst._sync_round_state_once()
        self.assertEqual([x["new_round_id"] for x in self.store.list_pending_new_round_unsub_notices()], ["round_1"])

        # 2) round_1 尚未送出前，新賽季 round_2 開始且有新訂閱者（8402）
        self.store.upsert_price_alert(8402, 402, "c2", "第二季公司", 100, 100)
        current_round_box["doc"] = {
            "_id": "round_2",
            "beginDate": {"$date": 1707776000000},
            "endDate": {"$date": 1715552000000},
        }
        await bot_inst._sync_round_state_once()

        # 兩季 outbox 必須同時保留，不得互相覆蓋
        pending_after_r2 = self.store.list_pending_new_round_unsub_notices()
        self.assertEqual([x["new_round_id"] for x in pending_after_r2], ["round_1", "round_2"])
        self.assertEqual(sent_calls, [])

        # 3) 恢復正常後再次執行排程：應依序補發 round_1 (8401) 與 round_2 (8402)，並清空 outbox
        fail_deliver["active"] = False
        await bot_inst._sync_round_state_once()

        self.assertEqual(len(sent_calls), 2)
        self.assertEqual(sent_calls[0]["channel_id"], 8401)
        self.assertIn("round_1", sent_calls[0]["desc"])
        self.assertIn("<@401>", sent_calls[0]["content"])
        self.assertEqual(sent_calls[1]["channel_id"], 8402)
        self.assertIn("round_2", sent_calls[1]["desc"])
        self.assertIn("<@402>", sent_calls[1]["content"])
        self.assertEqual(self.store.list_pending_new_round_unsub_notices(), [])

    async def test_new_round_unsub_outbox_survives_transient_past_6h_dead_letter_window(self):
        """P2 回歸：換季通知遇到 transient 失敗後，即使超過 6 小時使一般 pending 轉為 dead_letter，outbox 仍保留並由排程補發成功。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        self.store.set_meta("current_round_id", "round_old")
        self.store.upsert_scheduled_sub(8501, 501, "c1", "長斷線測試公司", 60)

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst.api = SimpleNamespace(
            _cache={},
            get_current_round=AsyncMock(
                return_value={
                    "_id": "round_outage",
                    "beginDate": {"$date": 1700000000000},
                    "endDate": {"$date": 1707776000000},
                }
            ),
        )
        bot_inst._check_and_run_museum_refresh = AsyncMock()
        bot_inst._send_system_status_notice = AsyncMock()
        bot_inst.sync_realtime_watchers = AsyncMock()

        transient_fail = {"active": True}
        sent_calls: list[dict] = []

        async def fake_send(
            channel_id,
            *,
            content=None,
            embed=None,
            allowed_mentions=None,
            recipient_user_ids=None,
            content_without_mentions=None,
        ):
            if transient_fail["active"]:
                return (None, "transient")
            sent_calls.append(
                {
                    "channel_id": channel_id,
                    "content": content or "",
                    "recipient_user_ids": list(recipient_user_ids or []),
                }
            )
            return (SimpleNamespace(id=9000 + len(sent_calls)), "ok")

        bot_inst._send_channel_notification = fake_send  # type: ignore[method-assign]

        # 1) 換季首次發送遭遇 transient：outbox 必須保留，且排程下次喚醒應縮短至 300 秒重試
        await bot_inst._sync_round_state_once()
        self.assertEqual(sent_calls, [])
        self.assertEqual(
            [x["new_round_id"] for x in self.store.list_pending_new_round_unsub_notices()],
            ["round_outage"],
        )
        wake_ts, wake_label = bot_inst._compute_next_round_wake(1707776000, now_ts=1700000100.0)
        self.assertEqual(wake_ts, 1700000400.0)
        self.assertIn("補發", wake_label)

        # 2) 模擬持續故障超過 6 小時：一般 notification_deliveries pending 逾期轉 dead_letter
        with self.store._connect() as conn:
            conn.execute(
                "UPDATE notification_deliveries SET updated_at = 1 WHERE event_key = ?",
                ("new_round_unsub:round_outage",),
            )
        expired_cnt = self.store.expire_stale_pending_deliveries(max_age_sec=6 * 3600)
        self.assertEqual(expired_cnt, 1)

        # 3) 8 小時後 Discord 恢復正常，排程再次執行 _sync_round_state_once()：應從持久化 outbox 補發成功並清除 outbox
        transient_fail["active"] = False
        await bot_inst._sync_round_state_once()
        self.assertEqual(len(sent_calls), 1)
        self.assertEqual(sent_calls[0]["channel_id"], 8501)
        self.assertIn("<@501>", sent_calls[0]["content"])
        self.assertEqual(self.store.list_pending_new_round_unsub_notices(), [])

    async def test_new_round_unsub_notifies_legacy_channel_wide_user_zero_subscriptions(self):
        """P3 回歸：僅有舊式全頻道訂閱（user_id=0）的頻道應發送無 @提及 的頻道公告，混合頻道亦須計入舊式訂閱筆數。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        self.store.set_meta("current_round_id", "round_old")
        # 8601：僅有舊式 user_id=0 訂閱
        self.store.upsert_scheduled_sub(8601, 0, "c1", "舊式公司A", 60)
        self.store.upsert_price_alert(8601, 0, "c1", "舊式公司A", 100, 100)
        # 8602：舊式 user_id=0 與新式 user_id=602 混合
        self.store.upsert_price_alert(8602, 0, "c2", "混合公司B", 100, 100)
        self.store.upsert_price_alert(8602, 602, "c2", "混合公司B", 100, 100)

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst.api = SimpleNamespace(
            _cache={},
            get_current_round=AsyncMock(
                return_value={
                    "_id": "round_legacy",
                    "beginDate": {"$date": 1700000000000},
                    "endDate": {"$date": 1707776000000},
                }
            ),
        )
        bot_inst._check_and_run_museum_refresh = AsyncMock()
        bot_inst._send_system_status_notice = AsyncMock()
        bot_inst.sync_realtime_watchers = AsyncMock()

        sent_calls: list[dict] = []

        async def fake_send(
            channel_id,
            *,
            content=None,
            embed=None,
            allowed_mentions=None,
            recipient_user_ids=None,
            content_without_mentions=None,
        ):
            sent_calls.append(
                {
                    "channel_id": channel_id,
                    "content": content or "",
                    "desc": embed.description if embed else "",
                    "fields": [
                        (f["name"], f["value"]) if isinstance(f, dict) else (f.name, f.value)
                        for f in (embed.fields if embed else [])
                    ],
                    "recipient_user_ids": recipient_user_ids,
                }
            )
            return (SimpleNamespace(id=9500 + len(sent_calls)), "ok")

        bot_inst._send_channel_notification = fake_send  # type: ignore[method-assign]

        await bot_inst._sync_round_state_once()

        self.assertEqual(len(sent_calls), 2)
        ch_legacy = sent_calls[0]
        self.assertEqual(ch_legacy["channel_id"], 8601)
        self.assertIsNone(ch_legacy["recipient_user_ids"])
        self.assertNotIn("<@", ch_legacy["content"])
        self.assertIn("`2` 筆舊賽季訂閱", ch_legacy["desc"])
        legacy_fields = " ".join(v for _, v in ch_legacy["fields"])
        self.assertIn("定時推播訂閱：`1` 筆", legacy_fields)
        self.assertIn("股價變動通知：`1` 筆", legacy_fields)

        ch_mixed = sent_calls[1]
        self.assertEqual(ch_mixed["channel_id"], 8602)
        self.assertEqual(ch_mixed["recipient_user_ids"], [602])
        self.assertIn("<@602>", ch_mixed["content"])
        self.assertIn("`2` 筆舊賽季訂閱", ch_mixed["desc"])
        mixed_fields = " ".join(v for _, v in ch_mixed["fields"])
        self.assertIn("股價變動通知：`2` 筆", mixed_fields)
        self.assertEqual(self.store.list_pending_new_round_unsub_notices(), [])

    async def test_check_museum_sites_update_etag_and_parse(self):
        """ACGNStockClient.check_museum_sites_update 應支援 ETag 304、解析 sites.ts 並過濾 disabled 賽季。"""
        from unittest.mock import AsyncMock

        sample_sites_ts = """
export const siteList = {
  round35: {
    title: '第 35 賽季',
    year: 2026,
  },
  round36: {
    title: '第 36 賽季',
    year: 2026,
  },
  round37: {
    title: '第 37 賽季',
    year: 2026,
    disabled: true,
  },
};
"""

        class _FakeResp:
            def __init__(self, status: int, headers: dict[str, str], body: str = ""):
                self.status = status
                self.headers = headers
                self._body = body

            async def text(self) -> str:
                return self._body

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

        seen_headers: list[dict[str, str]] = []
        responses = [
            _FakeResp(200, {"ETag": '"etag-v1"'}, sample_sites_ts),
            _FakeResp(304, {"ETag": '"etag-v1"'}),
        ]

        class _FakeSession:
            def get(self, url, *, headers=None, allow_redirects=False):
                seen_headers.append(dict(headers or {}))
                return responses.pop(0)

        client = bot_mod.ACGNStockClient()
        client._get_http = AsyncMock(return_value=_FakeSession())  # type: ignore[method-assign]
        client._set_museum_cached = AsyncMock()  # type: ignore[method-assign]

        res1 = await client.check_museum_sites_update()
        self.assertEqual(res1["status"], "ok")
        self.assertEqual(res1["etag"], '"etag-v1"')
        self.assertEqual([r["round"] for r in res1["rounds"]], ["round36", "round35"])
        self.assertEqual(seen_headers[0], {})
        # P2-1：尚未通過站點資料驗證前，不可直接寫入正式 museum:rounds 快取
        client._set_museum_cached.assert_not_awaited()

        res2 = await client.check_museum_sites_update(etag='"etag-v1"')
        self.assertEqual(res2["status"], "not_modified")
        self.assertEqual(res2["etag"], '"etag-v1"')
        self.assertIsNone(res2["rounds"])
        self.assertEqual(seen_headers[1], {"If-None-Match": '"etag-v1"'})

    async def test_museum_sites_auto_refresh_baseline_pending_and_announce(self):
        """博物館自動更新應以 sites.ts 偵測新賽季：首次靜默建基線、部署延遲重試 600 秒、就緒後更新並公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        # 預先寫入舊版 30 天計時器，確認會自動清除
        self.store.set_meta("museum_refresh_due_ts", "1700009999")
        self.store.set_meta("system_status_notify", '{"channel_id": 9101, "user_id": 701}')

        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]

        sent_payloads: list[dict] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append({"content": content or "", "embeds": kwargs.get("embeds") or []})
                return SimpleNamespace(id=5555)

        fake_ch = _FakeChannel()
        bot_inst.get_channel = lambda cid: fake_ch if cid == 9101 else None  # type: ignore[method-assign]

        check_mock = AsyncMock(
            side_effect=[
                # 1) 首次啟動：建立基線（round36），不發公告
                {"status": "ok", "etag": '"etag-36"', "rounds": [r36]},
                # 2) 304 Not Modified：略過更新
                {"status": "not_modified", "etag": '"etag-36"', "rounds": None},
                # 3) sites.ts 新增 round37，但站點尚未部署（companies 拋錯）
                {"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]},
                # 4) 10 分鐘後重試：站點資料已就緒
                {"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]},
            ]
        )
        companies_mock = AsyncMock(
            side_effect=[
                [{"_id": "c36", "companyName": "第36期冠軍", "totalValue": 888888, "lastPrice": 900}],
                RuntimeError("HTTP 404"),
                [
                    {
                        "_id": "c1",
                        "companyName": "測試冠軍公司",
                        "totalValue": 999999,
                        "lastPrice": 1200,
                        "chairman": "u1",
                        "manager": "u2",
                    }
                ],
            ]
        )
        users_mock = AsyncMock(
            side_effect=[
                {},
                {"u1": "董事長甲", "u2": "經理乙"},
            ]
        )

        bot_inst.api = SimpleNamespace(
            check_museum_sites_update=check_mock,
            get_museum_round_companies=companies_mock,
            get_museum_round_users=users_mock,
        )

        # 1) 首次建基線：應靜默記錄 ETag 與賽季清單、清除舊 museum_refresh_due_ts、不發公告
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round36"])
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-36"')
        self.assertEqual(self.store.get_meta("museum_refresh_due_ts"), "")
        self.assertEqual(sent_payloads, [])

        # 2) HTTP 304：不應額外抓取公司資料、不應發公告
        changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed2)
        self.assertEqual(companies_mock.await_count, 1)
        self.assertEqual(sent_payloads, [])

        # 3) 發現 round37 但站點尚未部署：設 pending、不推進 ETag、排程 600 秒重試
        changed3 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed3)
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-36"')
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round36"])
        wake_ts, wake_label = bot_inst._compute_next_round_wake(1800000000, now_ts=1700000000.0)
        self.assertEqual(wake_ts, 1700000600.0)
        self.assertIn("重試", wake_label)

        # 4) 站點部署完成後重試：更新快取、推進 ETag、清除 pending、發送系統頻道公告
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]) as embeds_mock,
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed4 = await bot_inst._check_and_run_museum_refresh(force=True)
        embeds_mock.assert_called_once()
        self.assertTrue(changed4)
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-37"')
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0]["content"])
        self.assertIn("<@701>", sent_payloads[0]["content"])
        # 重試時應以空 ETag 重新讀取 sites.ts
        self.assertEqual(check_mock.await_args_list[3].kwargs.get("etag"), "")
        self.assertEqual(self.store.get_meta("museum_pending_announce_json"), "")

    async def test_museum_sites_pending_round_survives_restart_and_cache_preload(self):
        """P2-1 回歸：新賽季尚未部署時若 Bot 重啟且快取已含該賽季，仍須依 pending 繼續驗證並完成公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9102, "user_id": 702}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}

        # 模擬第一輪：原本已知 round36，偵測到 round37 但公司資料尚未部署
        bot1 = bot_mod.ACGNStockBot(store=self.store)
        bot1.store = self.store
        bot1.museum_rounds = [r36]
        bot1.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot1.api = SimpleNamespace(
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=RuntimeError("HTTP 404")),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )
        changed1 = await bot1._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        bot1.api._set_museum_cached.assert_not_awaited()

        # 模擬 Bot 重啟，且即使快取已意外預載了 round37（最壞情境），仍不可誤判為無新增賽季而清除 pending
        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5566)

        bot2 = bot_mod.ACGNStockBot(store=self.store)
        bot2.store = self.store
        bot2.museum_rounds = [r37, r36]
        bot2._save_json_meta("cache_museum_rounds", [r37, r36])
        bot2.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot2.get_channel = lambda cid: _FakeChannel() if cid == 9102 else None  # type: ignore[method-assign]
        bot2.api = SimpleNamespace(
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]}),
            get_museum_round_companies=AsyncMock(
                side_effect=[
                    RuntimeError("still deploying"),
                    [{"_id": "c1", "companyName": "新賽季冠軍", "totalValue": 500000, "lastPrice": 500}],
                ]
            ),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 重啟後第 1 次重試：站點仍未就緒 -> 必須維持 pending，不可清除
        changed2 = await bot2._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed2)
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(sent_payloads, [])

        # 重啟後第 2 次重試：站點已就緒 -> 完成快取同步、清除 pending 並發送公告
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed3 = await bot2._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed3)
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_pending_announce_json"), "")
        self.assertEqual(bot2.api._set_museum_cached.await_count, 2)
        self.assertEqual(
            [r["round"] for r in bot2.api._set_museum_cached.await_args_list[0].args[1]],
            ["round36"],
        )
        self.assertEqual(
            [r["round"] for r in bot2.api._set_museum_cached.await_args_list[1].args[1]],
            ["round37", "round36"],
        )
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])

    async def test_museum_sites_announcement_outbox_retries_after_discord_failure(self):
        """P2-2 回歸：新賽季資料就緒但 Discord 公告發送失敗時，應持久化 outbox 並於後續 304 檢查仍成功補發。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9103, "user_id": 703}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}

        fail_send = {"active": True}
        sent_payloads: list[str] = []

        class _FlakyChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                if fail_send["active"]:
                    raise RuntimeError("discord 503 temporary outage")
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5577)

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = [r36]
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FlakyChannel() if cid == 9103 else None  # type: ignore[method-assign]

        check_mock = AsyncMock(
            side_effect=[
                {"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]},
                {"status": "not_modified", "etag": '"etag-37"', "rounds": None},
            ]
        )
        bot_inst.api = SimpleNamespace(
            check_museum_sites_update=check_mock,
            get_museum_round_companies=AsyncMock(
                return_value=[{"_id": "c1", "companyName": "測試公司", "totalValue": 123456, "lastPrice": 100}]
            ),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 首次更新：資料就緒並推進 ETag，但 channel.send() 失敗 -> outbox 須保留且排程 600 秒補發
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed1)
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-37"')
        self.assertIn("round37", self.store.get_meta("museum_pending_announce_json") or "")
        self.assertEqual(sent_payloads, [])
        wake_ts, wake_label = bot_inst._compute_next_round_wake(1800000000, now_ts=1700000000.0)
        self.assertEqual(wake_ts, 1700000600.0)
        self.assertIn("公告補發", wake_label)

        # 2) Discord 恢復後重試：即使 sites.ts 已是 304，仍應先從 outbox 補發成功並清除 outbox
        fail_send["active"] = False
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(self.store.get_meta("museum_pending_announce_json"), "")
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])
        self.assertIn("<@703>", sent_payloads[0])

    async def test_museum_sites_multi_round_partial_deploy_verifies_and_announces_all(self):
        """P2-3 回歸：同時新增 round37 與 round38，若 round38 先就緒而 round37 延遲部署，兩期皆須各自驗證與公告且不遺漏。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9104, "user_id": 704}')
        self.store.set_meta("museum_sites_etag", '"etag-36"')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5580 + len(sent_payloads))

        r37_ready = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("round37 still deploying")
            return [{"_id": f"c_{round_key}", "companyName": f"{round_key}冠軍", "totalValue": 300000, "lastPrice": 300}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = [r36]
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9104 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-38"', "rounds": [r38, r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 第 1 輪：round38 已就緒但 round37 尚未部署 -> 應只提交與公告 round38，保留 round37 為 pending 且不推進 ETag
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed1)
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-36"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round38", sent_payloads[0])

        # 第 2 輪：round37 部署完成後重試 -> 應驗證並補齊 round37、發送 round37 公告、推進 ETag 並清除 pending
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-38"')
        self.assertEqual(self.store.get_meta("museum_pending_announce_json"), "")
        self.assertEqual(len(sent_payloads), 2)
        self.assertIn("round37", sent_payloads[1])

    async def test_museum_preload_does_not_overwrite_verified_baseline_before_etag_check(self):
        """P2-4 回歸：重啟時 _preload_museum_rounds() 若先取得含新賽季清單，不得覆寫已驗證基準，後續 ETag 檢查仍須驗證並公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9105, "user_id": 705}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}

        # 模擬升級前／停機前 SQLite 僅有舊版展示快取 round36（甚至尚未寫入 museum_verified_rounds_json）
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r36], ensure_ascii=False))
        self.store.set_meta("museum_sites_etag", '"etag-36"')

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5590)

        r37_ready = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("round37 not deployed yet")
            return [{"_id": "c37", "companyName": "新賽季冠軍", "totalValue": 777777, "lastPrice": 700}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9105 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r37, r36]),
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 啟動預載搶先在 Discord Ready / ETag 檢查之前執行並取得含 round37 的最新清單
        await bot_inst._preload_museum_rounds()
        # 已驗證基準凍結為 round36，展示快取亦不得提前暴露尚未驗證的 round37
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round36"])
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36"})

        # 2) Discord Ready 後首次 ETag 檢查：round37 尚未部署 -> 不可靜默略過，須建立 pending 且維持舊基準與舊 ETag
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-36"')
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36"})
        self.assertEqual(sent_payloads, [])

        # 3) round37 部署完成後重試：更新已驗證基準、推進 ETag、清除 pending 並發送系統公告
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-37"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])

    async def test_museum_sites_initial_baseline_excludes_undeployed_latest_round(self):
        """P3 回歸：全新空資料庫首次建基準時若最新賽季尚未部署（HTTP 404），應排除該期並設 pending，待就緒後驗證並公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9106, "user_id": 706}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5599)

        r37_ready = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("HTTP 404")
            return [{"_id": "c37", "companyName": "新賽季首冠", "totalValue": 654321, "lastPrice": 600}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9106 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 全新空資料庫首次檢查：round37 回傳 404 -> 僅以 round36 建基線、設 round37 為 pending、不推進 ETag、不發公告
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 2) round37 部署完成後重試 -> 驗證通過、更新已驗證基準與快取、推進 ETag、清除 pending 並發送公告
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-37"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])

    async def test_museum_legacy_overdue_refresh_cache_reverified_on_upgrade(self):
        """P2-1 升級回歸：舊版排程已到期且 cache_museum_rounds 已含未部署 round37，升級後須重驗並補發公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9107, "user_id": 707}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}

        # 模擬舊版到期更新寫入 cache_museum_rounds 後抓公司資料失敗，留下到期 museum_refresh_due_ts
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r37, r36], ensure_ascii=False))
        self.store.set_meta("museum_refresh_due_ts", "1700000000")

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5601)

        r37_ready = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("HTTP 404")
            return [{"_id": "c37", "companyName": "升級補驗冠軍", "totalValue": 555555, "lastPrice": 500}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9107 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r37, r36]),
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 升級後啟動預載：因舊排程已到期，僅將 round36 凍結為已驗證基準，並把 round37 轉為 pending
        await bot_inst._preload_museum_rounds()
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")

        # 2) 首次檢查：清除舊 museum_refresh_due_ts，但 round37 仍未部署 -> 維持 pending、不推進 ETag
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(self.store.get_meta("museum_refresh_due_ts"), "")
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 3) round37 部署完成後重試 -> 驗證通過、納入已驗證基準、推進 ETag 並補發公告
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-37"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])

    async def test_museum_legacy_future_due_preloaded_undeployed_round_reverified_on_upgrade(self):
        """升級回歸：舊版排程尚未到期但 cache_museum_rounds 已預載未部署 round37，升級後須保留 pending 並於部署完成後更新公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9109, "user_id": 709}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}

        # 模擬舊版啟動預載寫入 cache_museum_rounds，且 30 天更新排程仍在未來
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r37, r36], ensure_ascii=False))
        self.store.set_meta("museum_refresh_due_ts", str(int(bot_mod.time.time()) + 86400 * 15))

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5603)

        r37_ready = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("HTTP 404")
            return [{"_id": "c37", "companyName": "未來排程補驗冠軍", "totalValue": 666666, "lastPrice": 600}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9109 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r37, r36]),
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 升級後啟動預載：即使舊排程仍在未來，仍須實測最新快取賽季 round37；404 時僅凍結 round36 並將 round37 設為 pending
        await bot_inst._preload_museum_rounds()
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")

        # 2) 首次檢查：清除舊 museum_refresh_due_ts，round37 仍 404 -> 維持 pending、不納入基準、不推進 ETag、不發公告
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(self.store.get_meta("museum_refresh_due_ts"), "")
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 3) round37 部署完成後重試 -> 驗證通過、更新已驗證基準與快取、推進 ETag、清除 pending 並發送公告
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-37"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])

    async def test_museum_legacy_multi_round_cache_verifies_each_round_on_upgrade(self):
        """升級回歸：舊版快取同時包含 round38/round37/round36，若 round38 已就緒但 round37 404，不得誤標 round37 為已驗證。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9110, "user_id": 710}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}

        # 模擬舊版預載寫入多期 cache_museum_rounds，且舊排程仍在未來
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r38, r37, r36], ensure_ascii=False))
        self.store.set_meta("museum_refresh_due_ts", str(int(bot_mod.time.time()) + 86400 * 15))

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5604)

        r37_ready = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("HTTP 404")
            return [{"_id": f"c_{round_key}", "companyName": f"{round_key}冠軍", "totalValue": 500000, "lastPrice": 500}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9110 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r38, r37, r36]),
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-38"', "rounds": [r38, r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 升級預載：round38 與 round36 通過驗證，round37 404 -> 僅凍結 round38/round36，並把 round37 設為 pending
        await bot_inst._preload_museum_rounds()
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round38"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")

        # 2) 首次檢查：清除舊 museum_refresh_due_ts，round37 仍未部署 -> 維持 pending、不推進 ETag、不發公告
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(self.store.get_meta("museum_refresh_due_ts"), "")
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round38"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 3) round37 部署完成後重試 -> 補齊 round37 基準與快取、推進 ETag、清除 pending 並發送公告
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37", "round38"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-38"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])

    async def test_museum_legacy_all_rounds_fail_migration_preserves_empty_baseline_and_rechecks_all(self):
        """升級回歸：舊版多期快取在遷移時若全部賽季皆無法取得公司資料，應持久化空基準 [] 且服務恢復後須重驗全部期別。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9111, "user_id": 711}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}

        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r38, r37, r36], ensure_ascii=False))
        self.store.set_meta("museum_refresh_due_ts", str(int(bot_mod.time.time()) + 86400 * 15))

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5605 + len(sent_payloads))

        service_up = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if not service_up["active"]:
                raise RuntimeError("HTTP 503 upstream outage")
            return [{"_id": f"c_{round_key}", "companyName": f"{round_key}冠軍", "totalValue": 500000, "lastPrice": 500}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9111 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r38, r37, r36]),
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-38"', "rounds": [r38, r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 升級預載時服務全數故障 -> 必須持久化空基準 []（不可視為 None），且設第一期為 pending
        await bot_inst._preload_museum_rounds()
        self.assertEqual(self.store.get_meta("museum_verified_rounds_json"), "[]")
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), set())
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round38")

        # 2) 首次檢查時服務仍故障 -> 不得回退把展示快取 round37/round36 當作已驗證基準
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), set())
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round38")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 3) 服務恢復後重試 -> 必須重新驗證全部三期並靜默補齊基準、推進 ETag、清除 pending，不可重複公告歷史賽季
        service_up["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37", "round38"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_silent_baseline_rounds_json"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-38"')
        self.assertEqual(sent_payloads, [])

    async def test_museum_fresh_db_preload_race_during_etag_fetch_still_verifies_every_round(self):
        """競態回歸：全新空資料庫啟動時若預載在 ETag HTTP 等待期間搶先寫入展示快取，仍須逐期驗證公司資料不可跳過。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9112, "user_id": 712}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5610 + len(sent_payloads))

        r37_ready = {"active": False}
        etag_http_started = asyncio.Event()
        resume_etag_http = asyncio.Event()
        first_call = {"pending": True}

        async def fake_check_sites(etag: str = ""):
            if first_call["pending"]:
                first_call["pending"] = False
                etag_http_started.set()
                await resume_etag_http.wait()
            return {"status": "ok", "etag": '"etag-38"', "rounds": [r38, r37, r36]}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("HTTP 404")
            return [{"_id": f"c_{round_key}", "companyName": f"{round_key}冠軍", "totalValue": 450000, "lastPrice": 450}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9112 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r38, r37, r36]),
            check_museum_sites_update=AsyncMock(side_effect=fake_check_sites),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 啟動 ETag 檢查並暫停於 HTTP 回應前（此時空資料庫遷移已完成）
        refresh_task = asyncio.create_task(bot_inst._check_and_run_museum_refresh(force=True))
        await etag_http_started.wait()

        # 2) 在 ETag HTTP 尚未回傳前，預載搶先完成並寫入完整展示快取（SQLite + 記憶體）
        await bot_inst._preload_museum_rounds()
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round37", "round36"])
        self.assertIsNone(bot_inst._load_verified_museum_round_keys())

        # 3) 恢復 ETag HTTP 回應：不得採信展示快取，必須逐期驗證並排除未就緒的 round37
        resume_etag_http.set()
        changed1 = await refresh_task
        self.assertFalse(changed1)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round38"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 4) round37 部署完成後重試 -> 補齊 round37 基準、推進 ETag、清除 pending 並發送公告
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37", "round38"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-38"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])

    async def test_museum_fresh_db_all_rounds_fail_recovers_silently_and_announces_only_new_round(self):
        """P2-1 回歸：全新空資料庫首次建基準遇上游全面故障時，恢復後舊期別須靜默補齊，僅真正新增期別發公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9113, "user_id": 713}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}
        r39 = {"round": "round39", "num": 39, "year": 2026, "title": "第 39 賽季"}

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5620 + len(sent_payloads))

        service_up = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if not service_up["active"]:
                raise RuntimeError("HTTP 503 outage")
            return [{"_id": f"c_{round_key}", "companyName": f"{round_key}冠軍", "totalValue": 500000, "lastPrice": 500}]

        check_mock = AsyncMock(
            side_effect=[
                {"status": "ok", "etag": '"etag-38"', "rounds": [r38, r37, r36]},
                {"status": "ok", "etag": '"etag-39"', "rounds": [r39, r38, r37, r36]},
            ]
        )

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9113 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            check_museum_sites_update=check_mock,
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 全新空資料庫首次檢查遇全面故障 -> 保存空基準 [] 與靜默補齊清單，不推進 ETag、不發公告
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(self.store.get_meta("museum_verified_rounds_json"), "[]")
        self.assertEqual(bot_inst._load_silent_museum_baseline_keys(), {"round36", "round37", "round38"})
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round38")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 2) 服務恢復且 sites.ts 新增 round39 -> round36/37/38 靜默補齊，僅 round39 發公告
        service_up["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37", "round38", "round39"})
        self.assertEqual(self.store.get_meta("museum_silent_baseline_rounds_json"), "")
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-39"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round39", sent_payloads[0])

    async def test_museum_preload_finishing_after_etag_check_does_not_reintroduce_unverified_round(self):
        """反向競態回歸：ETag 檢查先排除未部署 round37 後，較晚完成的預載不得讓 round37 殘留於 Bot、SQLite 或 DDP 記憶體／磁碟快取。"""
        import asyncio
        import tempfile
        from pathlib import Path
        from unittest.mock import AsyncMock

        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}

        preload_fetch_started = asyncio.Event()
        resume_preload_fetch = asyncio.Event()

        with tempfile.TemporaryDirectory() as tmpdir:
            real_api = bot_mod.ACGNStockClient(museum_cache_dir=Path(tmpdir))

            async def fake_get_rounds(use_cache: bool = True):
                preload_fetch_started.set()
                await resume_preload_fetch.wait()
                # 模擬真實 get_museum_rounds() 在回傳前先將完整 sites.ts 清單寫入 DDP 記憶體與磁碟快取
                await real_api._set_museum_cached("museum:rounds", [r38, r37, r36], ttl=21600.0)
                return [r38, r37, r36]

            async def fake_companies(round_key: str, use_cache: bool = True):
                if round_key == "round37":
                    raise RuntimeError("HTTP 404")
                return [{"_id": f"c_{round_key}", "companyName": f"{round_key}冠軍", "totalValue": 400000, "lastPrice": 400}]

            real_api.get_museum_rounds = AsyncMock(side_effect=fake_get_rounds)  # type: ignore[method-assign]
            real_api.check_museum_sites_update = AsyncMock(  # type: ignore[method-assign]
                return_value={"status": "ok", "etag": '"etag-38"', "rounds": [r38, r37, r36]}
            )
            real_api.get_museum_round_companies = AsyncMock(side_effect=fake_companies)  # type: ignore[method-assign]
            real_api.get_museum_round_users = AsyncMock(return_value={})  # type: ignore[method-assign]

            bot_inst = bot_mod.ACGNStockBot(store=self.store)
            bot_inst.store = self.store
            bot_inst.museum_rounds = []
            bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
            bot_inst.api = real_api

            # 1) 啟動預載並暫停於 get_museum_rounds() 等待回應
            preload_task = asyncio.create_task(bot_inst._preload_museum_rounds())
            await preload_fetch_started.wait()

            # 2) ETag 檢查搶先完成：驗證 round38/round36 並排除未部署的 round37
            changed = await bot_inst._check_and_run_museum_refresh(force=True)
            self.assertFalse(changed)
            self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round38"})
            self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round36"])
            self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")

            # 3) 較晚完成的預載恢復寫入：必須依已驗證基準過濾並同步覆寫 DDP 內部記憶體與磁碟快取
            resume_preload_fetch.set()
            await preload_task
            self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round36"])
            persisted_display = bot_inst._load_json_meta("cache_museum_rounds")
            self.assertEqual([r["round"] for r in persisted_display], ["round38", "round36"])

            mem_cached = real_api._get_cached("museum:rounds")
            self.assertIsNotNone(mem_cached)
            self.assertEqual([r["round"] for r in mem_cached], ["round38", "round36"])

            # 清空記憶體快取後從磁碟快取重讀，亦僅保留已驗證賽季
            real_api._cache.clear()
            disk_cached = await real_api._get_museum_cached("museum:rounds", ttl=21600.0, disk_max_age=86400.0)
            self.assertIsNotNone(disk_cached)
            self.assertEqual([r["round"] for r in disk_cached], ["round38", "round36"])

    async def test_museum_outbox_and_verified_baseline_commit_atomic_and_crash_safe(self):
        """崩潰一致性回歸：outbox 與已驗證基準須單一交易原子提交，且即使重啟遇殘留 outbox 亦不可重複公告。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9114, "user_id": 714}')
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}
        r39 = {"round": "round39", "num": 39, "year": 2026, "title": "第 39 賽季"}
        self.store.set_meta("museum_verified_rounds_json", bot_mod.json.dumps(["round38"]))
        self.store.set_meta("museum_sites_etag", '"etag-38"')

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5630 + len(sent_payloads))

        bot1 = bot_mod.ACGNStockBot(store=self.store)
        bot1.store = self.store
        bot1.museum_rounds = [r38]
        bot1.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot1.get_channel = lambda cid: _FakeChannel() if cid == 9114 else None  # type: ignore[method-assign]
        bot1.api = SimpleNamespace(
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-39"', "rounds": [r39, r38]}),
            get_museum_round_companies=AsyncMock(
                return_value=[{"_id": "c39", "companyName": "第39期冠軍", "totalValue": 900000, "lastPrice": 900}]
            ),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 模擬原子提交失敗（磁碟／交易中斷）-> outbox、基準與 ETag 皆不得部分寫入
        with patch.object(self.store, "set_meta_many", side_effect=RuntimeError("simulated sqlite crash")):
            with self.assertRaises(RuntimeError):
                await bot1._check_and_run_museum_refresh(force=True)
        self.assertEqual(self.store.get_meta("museum_pending_announce_json") or "", "")
        self.assertEqual(bot1._load_verified_museum_round_keys(), {"round38"})
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-38"')
        self.assertEqual(sent_payloads, [])

        # 2) 模擬既有殘留狀態（outbox 已含 round39，但基準僅有 round38、ETag 仍為 etag-38）並重啟
        self.store.set_meta("museum_pending_announce_json", bot_mod.json.dumps([r39], ensure_ascii=False))
        bot2 = bot_mod.ACGNStockBot(store=self.store)
        bot2.store = self.store
        bot2.museum_rounds = [r38]
        bot2.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot2.get_channel = lambda cid: _FakeChannel() if cid == 9114 else None  # type: ignore[method-assign]
        bot2.api = SimpleNamespace(
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-39"', "rounds": [r39, r38]}),
            get_museum_round_companies=AsyncMock(
                return_value=[{"_id": "c39", "companyName": "第39期冠軍", "totalValue": 900000, "lastPrice": 900}]
            ),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 重啟後第 1 次檢查：補發 outbox 並原子補齊 round39 至已驗證基準
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            flushed = await bot2._check_and_run_museum_refresh(force=True)
        self.assertTrue(flushed)
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round39", sent_payloads[0])
        self.assertEqual(self.store.get_meta("museum_pending_announce_json"), "")
        self.assertEqual(bot2._load_verified_museum_round_keys(), {"round38", "round39"})

        # 後續再檢查相同 sites.ts -> round39 已在基準內，僅靜默同步 ETag，絕不重複公告
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed_again = await bot2._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed_again)
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-39"')
        self.assertEqual(len(sent_payloads), 1)

    async def test_museum_initial_baseline_silent_marker_atomic_and_crash_safe(self):
        """首次基準建立回歸：空基準 [] 與靜默補齊標記須單一交易原子提交，交易中斷重啟後不得重複公告歷史賽季。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9115, "user_id": 715}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}
        all_rounds = [r38, r37, r36]

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5700 + len(sent_payloads))

        def _make_bot(companies_fn):
            b = bot_mod.ACGNStockBot(store=self.store)
            b.store = self.store
            b.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
            b.get_channel = lambda cid: _FakeChannel() if cid == 9115 else None  # type: ignore[method-assign]
            b.api = SimpleNamespace(
                check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-38"', "rounds": all_rounds}),
                get_museum_round_companies=AsyncMock(side_effect=companies_fn),
                get_museum_round_users=AsyncMock(return_value={}),
                _set_museum_cached=AsyncMock(),
            )
            return b

        # 1) 首次同步遇上游全面 503，且在提交階段中斷 -> 不得留下孤立的空基準 []
        bot1 = _make_bot(lambda rkey, use_cache=False: (_ for _ in ()).throw(RuntimeError("HTTP 503")))
        with patch.object(self.store, "set_meta_many", side_effect=RuntimeError("simulated crash before commit")):
            with self.assertRaises(RuntimeError):
                await bot1._check_and_run_museum_refresh(force=True)
        self.assertIsNone(self.store.get_meta("museum_verified_rounds_json"))
        self.assertIsNone(self.store.get_meta("museum_silent_baseline_rounds_json"))
        self.assertIsNone(self.store.get_meta("museum_pending_round_key"))

        # 2) 重啟後仍遇 503 -> 單一 set_meta_many 原子寫入空基準 []、靜默標記、pending 與展示快取
        bot2 = _make_bot(lambda rkey, use_cache=False: (_ for _ in ()).throw(RuntimeError("HTTP 503")))
        recorded_batches: list[dict[str, str]] = []
        orig_set_meta_many = self.store.set_meta_many

        def _spy_set_meta_many(items: dict[str, str]) -> None:
            recorded_batches.append(dict(items))
            orig_set_meta_many(items)

        with patch.object(self.store, "set_meta_many", side_effect=_spy_set_meta_many):
            changed = await bot2._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed)
        self.assertEqual(len(recorded_batches), 1)
        batch = recorded_batches[0]
        self.assertEqual(batch.get("museum_verified_rounds_json"), "[]")
        self.assertEqual(
            bot_mod.json.loads(batch.get("museum_silent_baseline_rounds_json") or "[]"),
            ["round36", "round37", "round38"],
        )
        self.assertEqual(batch.get("museum_pending_round_key"), "round38")
        self.assertEqual(batch.get("cache_museum_rounds"), "[]")
        self.assertIn("museum_last_sites_check_ts", batch)

        # 3) 上游恢復後重啟補齊 -> 三期歷史賽季全數靜默補齊，絕不重複公告
        bot3 = _make_bot(
            lambda rkey, use_cache=False: [{"_id": f"c_{rkey}", "companyName": f"{rkey}冠軍", "totalValue": 500000, "lastPrice": 500}]
        )
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed_recovered = await bot3._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed_recovered)
        self.assertEqual(sent_payloads, [])
        self.assertEqual(bot3._load_verified_museum_round_keys(), {"round36", "round37", "round38"})
        self.assertEqual(self.store.get_meta("museum_silent_baseline_rounds_json"), "")

    async def test_museum_legacy_migration_silent_marker_atomic_and_crash_safe(self):
        """舊版遷移回歸：全面故障時空基準 [] 與靜默補齊標記須單一交易原子提交，中斷重啟後不重複公告歷史賽季。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9116, "user_id": 716}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}
        all_rounds = [r38, r37, r36]
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps(all_rounds, ensure_ascii=False))

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5750 + len(sent_payloads))

        def _make_bot(companies_fn):
            b = bot_mod.ACGNStockBot(store=self.store)
            b.store = self.store
            b.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
            b.get_channel = lambda cid: _FakeChannel() if cid == 9116 else None  # type: ignore[method-assign]
            b.api = SimpleNamespace(
                check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-38"', "rounds": all_rounds}),
                get_museum_round_companies=AsyncMock(side_effect=companies_fn),
                get_museum_round_users=AsyncMock(return_value={}),
                _set_museum_cached=AsyncMock(),
            )
            return b

        # 1) 舊版遷移遇全面 503 且交易中斷 -> 不得留下孤立的空基準 []
        bot1 = _make_bot(lambda rkey, use_cache=False: (_ for _ in ()).throw(RuntimeError("HTTP 503")))
        with patch.object(self.store, "set_meta_many", side_effect=RuntimeError("simulated crash during migration")):
            with self.assertRaises(RuntimeError):
                await bot1._migrate_legacy_museum_baseline()
        self.assertIsNone(self.store.get_meta("museum_verified_rounds_json"))
        self.assertIsNone(self.store.get_meta("museum_silent_baseline_rounds_json"))
        self.assertIsNone(self.store.get_meta("museum_pending_round_key"))

        # 2) 重啟再次執行遷移（仍遇 503）-> 單一 set_meta_many 原子寫入全部遷移狀態
        bot2 = _make_bot(lambda rkey, use_cache=False: (_ for _ in ()).throw(RuntimeError("HTTP 503")))
        recorded_batches: list[dict[str, str]] = []
        orig_set_meta_many = self.store.set_meta_many

        def _spy_set_meta_many(items: dict[str, str]) -> None:
            recorded_batches.append(dict(items))
            orig_set_meta_many(items)

        with patch.object(self.store, "set_meta_many", side_effect=_spy_set_meta_many):
            await bot2._migrate_legacy_museum_baseline()
        self.assertEqual(len(recorded_batches), 1)
        batch = recorded_batches[0]
        self.assertEqual(batch.get("museum_verified_rounds_json"), "[]")
        self.assertEqual(
            bot_mod.json.loads(batch.get("museum_silent_baseline_rounds_json") or "[]"),
            ["round36", "round37", "round38"],
        )
        self.assertEqual(batch.get("museum_pending_round_key"), "round38")
        self.assertEqual(batch.get("cache_museum_rounds"), "[]")

        # 3) 上游恢復後進行檢查 -> 三期歷史賽季靜默補齊，絕不重複公告
        bot3 = _make_bot(
            lambda rkey, use_cache=False: [{"_id": f"c_{rkey}", "companyName": f"{rkey}冠軍", "totalValue": 500000, "lastPrice": 500}]
        )
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed_recovered = await bot3._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed_recovered)
        self.assertEqual(sent_payloads, [])
        self.assertEqual(bot3._load_verified_museum_round_keys(), {"round36", "round37", "round38"})
        self.assertEqual(self.store.get_meta("museum_silent_baseline_rounds_json"), "")

    async def test_museum_expired_ddp_caches_do_not_expose_unverified_rounds_to_ui(self):
        """快取過期回歸：空基準 [] 且 DDP 記憶體／磁碟快取皆過期時，autocomplete 與博物館指令絕不可重新載入未驗證賽季。"""
        import os
        import tempfile
        import time
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch
        import acgnbot.museum as museum_mod

        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}
        raw_rounds = [r38, r37, r36]

        with tempfile.TemporaryDirectory() as tmpdir:
            real_api = bot_mod.ACGNStockClient(museum_cache_dir=Path(tmpdir))

            async def _fetch_unfiltered(use_cache: bool = True):
                await real_api._set_museum_cached("museum:rounds", raw_rounds, ttl=21600.0)
                return list(raw_rounds)

            real_api.get_museum_rounds = AsyncMock(side_effect=_fetch_unfiltered)  # type: ignore[method-assign]
            real_api.check_museum_sites_update = AsyncMock(  # type: ignore[method-assign]
                return_value={"status": "ok", "etag": '"etag-38"', "rounds": raw_rounds}
            )
            real_api.get_museum_round_companies = AsyncMock(side_effect=RuntimeError("HTTP 503"))  # type: ignore[method-assign]
            real_api.get_museum_round_users = AsyncMock(return_value={})  # type: ignore[method-assign]

            bot_inst = bot_mod.ACGNStockBot(store=self.store)
            bot_inst.store = self.store
            bot_inst.museum_rounds = []
            bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
            bot_inst.api = real_api

            # 1) 尚未初始化基準（verified_baseline is None），即使預載曾放入未驗證清單也不可暴露給 UI
            bot_inst.museum_rounds = list(raw_rounds)
            bot_inst._museum_rounds_from_preload = True
            self.assertEqual(await bot_inst.get_verified_museum_rounds(), [])

            # 2) 首次基準同步全部 503 -> 建立空基準 [] 與 pending
            changed = await bot_inst._check_and_run_museum_refresh(force=True)
            self.assertFalse(changed)
            self.assertEqual(bot_inst._load_verified_museum_round_keys(), set())
            self.assertEqual(bot_inst.museum_rounds, [])

            # 3) 模擬 DDP 記憶體快取（>6h）與磁碟快取（>24h）雙雙過期
            real_api._cache.clear()
            disk_path = real_api._museum_disk_path("museum:rounds")
            if disk_path and disk_path.exists():
                expired_ts = time.time() - 90000.0
                os.utime(disk_path, (expired_ts, expired_ts))

            followup_msgs: list[str] = []

            class _FakeResponse:
                async def defer(self, **kwargs):
                    return None

            class _FakeFollowup:
                async def send(self, content=None, **kwargs):
                    followup_msgs.append(str(content or ""))

            fake_interaction = SimpleNamespace(
                user=SimpleNamespace(id=777),
                command=SimpleNamespace(name="museum_top3"),
                namespace=SimpleNamespace(round=None),
                response=_FakeResponse(),
                followup=_FakeFollowup(),
            )

            # 4) 執行 autocomplete 與 /museum_top3 -> 不得呼叫 get_museum_rounds()，且回傳空清單／安全提示
            with (
                patch.object(bot_mod, "bot", bot_inst),
                patch.object(museum_mod, "bot", bot_inst),
            ):
                round_choices = await museum_mod.museum_round_autocomplete(fake_interaction, "")
                player_choices = await museum_mod.museum_player_autocomplete(fake_interaction, "")
                cmd_fn = getattr(bot_mod.cmd_museum_top3, "callback", bot_mod.cmd_museum_top3)
                await cmd_fn(fake_interaction, None)

            self.assertEqual(round_choices, [])
            self.assertEqual(player_choices, [])
            self.assertEqual(followup_msgs, ["無法取得歷史博物館賽季清單。"])
            self.assertEqual(bot_inst.museum_rounds, [])
            real_api.get_museum_rounds.assert_not_awaited()

            # 5) 若後續已驗證 round36 但 SQLite 展示快取與 DDP 記憶體／磁碟快取皆遺失或過期，重抓後必須過濾並覆寫 DDP 快取
            self.store.set_meta("museum_verified_rounds_json", bot_mod.json.dumps(["round36"]))
            self.store.set_meta("cache_museum_rounds", "[]")
            bot_inst.museum_rounds = []
            real_api._cache.clear()
            safe_rounds = await bot_inst.get_verified_museum_rounds()
            self.assertEqual([r["round"] for r in safe_rounds], ["round36"])
            self.assertEqual([r["round"] for r in (real_api._get_cached("museum:rounds") or [])], ["round36"])
            real_api._cache.clear()
            disk_after = await real_api._get_museum_cached("museum:rounds", ttl=21600.0, disk_max_age=86400.0)
            self.assertEqual([r["round"] for r in (disk_after or [])], ["round36"])

    async def test_museum_getter_does_not_expose_legacy_cache_before_migration(self):
        """P2-1 回歸：舊版資料庫已有非空 cache_museum_rounds 且未建立基準時，即使 _museum_rounds_from_preload=False 也不可暴露未驗證賽季。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r37, r36], ensure_ascii=False))

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = [r37, r36]
        bot_inst._museum_rounds_from_preload = False
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r37, r36]),
            _set_museum_cached=AsyncMock(),
        )

        # 尚未建立 museum_verified_rounds_json -> 不可走記憶體快速路徑暴露舊快取
        self.assertEqual(await bot_inst.get_verified_museum_rounds(), [])
        bot_inst.api.get_museum_rounds.assert_not_awaited()

        # 若基準僅含 round36 而記憶體殘留 [r37, r36] -> 亦不可走快速路徑，須回傳過濾後的 [r36]
        self.store.set_meta("museum_verified_rounds_json", bot_mod.json.dumps(["round36"]))
        filtered = await bot_inst.get_verified_museum_rounds()
        self.assertEqual([r["round"] for r in filtered], ["round36"])
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round36"])

    async def test_museum_getter_concurrent_with_etag_update_does_not_overwrite_newer_round(self):
        """P2-2 競態回歸：Getter 取得舊基準後暫停，ETag 檢查提交 round37，恢復 Getter 不得用舊快照覆蓋 round37。"""
        import asyncio
        import tempfile
        from pathlib import Path
        from unittest.mock import AsyncMock

        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        self.store.set_meta("museum_verified_rounds_json", bot_mod.json.dumps(["round36"]))
        self.store.set_meta("cache_museum_rounds", "[]")
        self.store.set_meta("museum_sites_etag", '"etag-36"')

        getter_fetch_started = asyncio.Event()
        resume_getter_fetch = asyncio.Event()

        with tempfile.TemporaryDirectory() as tmpdir:
            real_api = bot_mod.ACGNStockClient(museum_cache_dir=Path(tmpdir))

            async def _stale_get_rounds(use_cache: bool = True):
                getter_fetch_started.set()
                await resume_getter_fetch.wait()
                # 模擬 Getter 拿到較舊快照（僅含 round36）並寫入 DDP 快取
                await real_api._set_museum_cached("museum:rounds", [r36], ttl=21600.0)
                return [r36]

            real_api.get_museum_rounds = AsyncMock(side_effect=_stale_get_rounds)  # type: ignore[method-assign]
            real_api.check_museum_sites_update = AsyncMock(  # type: ignore[method-assign]
                return_value={"status": "ok", "etag": '"etag-37"', "rounds": [r37, r36]}
            )
            real_api.get_museum_round_companies = AsyncMock(  # type: ignore[method-assign]
                return_value=[{"_id": "c37", "companyName": "第37期冠軍", "totalValue": 700000, "lastPrice": 700}]
            )
            real_api.get_museum_round_users = AsyncMock(return_value={})  # type: ignore[method-assign]

            bot_inst = bot_mod.ACGNStockBot(store=self.store)
            bot_inst.store = self.store
            bot_inst.museum_rounds = []
            bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
            bot_inst.api = real_api

            # 1) 啟動 Getter（讀到舊基準 {round36} 且因展示快取為空進入 get_museum_rounds 並暫停）
            getter_task = asyncio.create_task(bot_inst.get_verified_museum_rounds())
            await getter_fetch_started.wait()

            # 2) ETag 檢查搶先驗證並提交 round37
            changed = await bot_inst._check_and_run_museum_refresh(force=True)
            self.assertTrue(changed)
            self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37"})

            # 3) 恢復 Getter -> 必須保留最新 SQLite 狀態，不可用舊快照 [r36] 覆蓋 round37
            resume_getter_fetch.set()
            result_rounds = await getter_task
            self.assertEqual([r["round"] for r in result_rounds], ["round37", "round36"])
            self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round37", "round36"])
            self.assertEqual([r["round"] for r in bot_inst._load_json_meta("cache_museum_rounds")], ["round37", "round36"])
            self.assertEqual([r["round"] for r in (real_api._get_cached("museum:rounds") or [])], ["round37", "round36"])
            real_api._cache.clear()
            disk_rounds = await real_api._get_museum_cached("museum:rounds", ttl=21600.0, disk_max_age=86400.0)
            self.assertEqual([r["round"] for r in (disk_rounds or [])], ["round37", "round36"])

    async def test_museum_company_autocomplete_blocks_legacy_cache_before_migration(self):
        """P2 回歸：舊版非空 SQLite 快取且尚未建立已驗證基準時，公司 autocomplete（指定賽季與跨賽季）必須返回空清單。"""
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from acgnbot import museum as museum_mod

        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r37, r36], ensure_ascii=False))

        with tempfile.TemporaryDirectory() as tmpdir:
            real_api = bot_mod.ACGNStockClient(museum_cache_dir=Path(tmpdir))
            await real_api._set_museum_cached(
                "museum:companies:round37",
                [{"_id": "c37", "companyName": "Alpha37", "lastPrice": 100}],
                ttl=21600.0,
            )
            await real_api._set_museum_cached(
                "museum:companies:round36",
                [{"_id": "c36", "companyName": "Beta36", "lastPrice": 200}],
                ttl=21600.0,
            )
            real_api.get_museum_round_companies = AsyncMock(  # type: ignore[method-assign]
                return_value=[{"_id": "c37", "companyName": "Alpha37", "lastPrice": 100}]
            )

            bot_inst = bot_mod.ACGNStockBot(store=self.store)
            bot_inst.store = self.store
            bot_inst.museum_rounds = [r37, r36]
            bot_inst._museum_rounds_from_preload = False
            bot_inst.api = real_api

            with patch.object(museum_mod, "bot", bot_inst):
                inter_specific = SimpleNamespace(
                    user=SimpleNamespace(id=1001),
                    namespace=SimpleNamespace(round="round37"),
                )
                inter_all = SimpleNamespace(
                    user=SimpleNamespace(id=1001),
                    namespace=SimpleNamespace(round="all"),
                )
                self.assertEqual(await museum_mod.museum_company_autocomplete(inter_specific, ""), [])
                self.assertEqual(await museum_mod.museum_company_autocomplete(inter_all, ""), [])
                real_api.get_museum_round_companies.assert_not_awaited()

    async def test_museum_company_autocomplete_filters_unverified_round_specific_and_cross_round(self):
        """P2 回歸：基準僅含 round36 但舊快取另有 round37 時，指定賽季與跨賽季公司 autocomplete 都不得暴露 round37。"""
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        from acgnbot import museum as museum_mod

        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        self.store.set_meta("museum_verified_rounds_json", bot_mod.json.dumps(["round36"]))
        self.store.set_meta("cache_museum_rounds", bot_mod.json.dumps([r37, r36], ensure_ascii=False))

        with tempfile.TemporaryDirectory() as tmpdir:
            real_api = bot_mod.ACGNStockClient(museum_cache_dir=Path(tmpdir))
            c37_list = [{"_id": "c37", "companyName": "Alpha37", "lastPrice": 100, "totalValue": 500000}]
            c36_list = [{"_id": "c36", "companyName": "Beta36", "lastPrice": 200, "totalValue": 400000}]
            await real_api._set_museum_cached("museum:companies:round37", c37_list, ttl=21600.0)
            await real_api._set_museum_cached("museum:companies:round36", c36_list, ttl=21600.0)

            async def _get_cos(rkey: str, use_cache: bool = True):
                return c37_list if rkey == "round37" else c36_list

            real_api.get_museum_round_companies = AsyncMock(side_effect=_get_cos)  # type: ignore[method-assign]

            bot_inst = bot_mod.ACGNStockBot(store=self.store)
            bot_inst.store = self.store
            bot_inst.museum_rounds = [r37, r36]
            bot_inst._museum_rounds_from_preload = False
            bot_inst.api = real_api

            with patch.object(museum_mod, "bot", bot_inst):
                # 指定未驗證的 round37 -> 不得回傳 round37 公司
                inter_r37 = SimpleNamespace(
                    user=SimpleNamespace(id=1002),
                    namespace=SimpleNamespace(round="round37"),
                )
                choices_r37 = await museum_mod.museum_company_autocomplete(inter_r37, "Alpha")
                self.assertEqual(choices_r37, [])

                # 跨賽季搜尋 -> 只能回傳 round36 的 Beta36，不可出現 round37 的 Alpha37
                inter_all = SimpleNamespace(
                    user=SimpleNamespace(id=1002),
                    namespace=SimpleNamespace(round="all"),
                )
                choices_all = await museum_mod.museum_company_autocomplete(inter_all, "")
                self.assertTrue(choices_all)
                self.assertTrue(all("round37" not in c.value and "Alpha37" not in c.name for c in choices_all))
                self.assertTrue(any("Beta36" in c.name for c in choices_all))

                # 指定已驗證的 round36 -> 正常回傳 Beta36
                inter_r36 = SimpleNamespace(
                    user=SimpleNamespace(id=1002),
                    namespace=SimpleNamespace(round="round36"),
                )
                choices_r36 = await museum_mod.museum_company_autocomplete(inter_r36, "Beta")
                self.assertEqual([c.value for c in choices_r36], ["c36"])

    async def test_museum_getter_empty_baseline_rechecks_under_lock_without_wiping_new_round(self):
        """P3 競態回歸：Getter 在鎖外讀到空基準後，鎖內重新核對基準；若 ETag 已提交新賽季，不得清空記憶體清單。"""
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        self.store.set_meta("museum_verified_rounds_json", "[]")
        self.store.set_meta("cache_museum_rounds", "[]")

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst._museum_rounds_from_preload = False
        bot_inst.api = SimpleNamespace(
            get_museum_rounds=AsyncMock(return_value=[r37]),
            _set_museum_cached=AsyncMock(),
        )

        # 模擬 ETag 更新持有快取鎖；Getter 先於鎖外讀到空基準，並阻塞於鎖外
        lock = bot_inst._get_museum_cache_lock()
        await lock.acquire()
        try:
            getter_task = asyncio.create_task(bot_inst.get_verified_museum_rounds())
            await asyncio.sleep(0.05)
            # 持有鎖期間完成 round37 提交
            self.store.set_meta_many(
                {
                    "museum_verified_rounds_json": bot_mod.json.dumps(["round37"]),
                    "cache_museum_rounds": bot_mod.json.dumps([r37], ensure_ascii=False),
                }
            )
            bot_inst.museum_rounds = [r37]
            bot_inst._museum_rounds_from_preload = False
        finally:
            lock.release()

        result = await getter_task
        self.assertEqual([r["round"] for r in result], ["round37"])
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round37"])
        bot_inst.api.get_museum_rounds.assert_not_awaited()

    async def test_museum_sites_initial_baseline_verifies_each_round_individually(self):
        """P2-2 首次基準回歸：空資料庫首次同步時若 round38/round36 已部署而 round37 未就緒，不得將 round37 標記為已驗證。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        self.store.set_meta("system_status_notify", '{"channel_id": 9108, "user_id": 708}')
        r36 = {"round": "round36", "num": 36, "year": 2026, "title": "第 36 賽季"}
        r37 = {"round": "round37", "num": 37, "year": 2026, "title": "第 37 賽季"}
        r38 = {"round": "round38", "num": 38, "year": 2026, "title": "第 38 賽季"}

        sent_payloads: list[str] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            async def _get_channel(self):
                return self

            async def send(self, content=None, **kwargs):
                sent_payloads.append(content or "")
                return SimpleNamespace(id=5602)

        r37_ready = {"active": False}

        async def fake_companies(round_key: str, use_cache: bool = True):
            if round_key == "round37" and not r37_ready["active"]:
                raise RuntimeError("HTTP 404")
            return [{"_id": f"c_{round_key}", "companyName": f"{round_key}公司", "totalValue": 400000, "lastPrice": 400}]

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.museum_rounds = []
        bot_inst.start_museum_prefetch = lambda initial_delay=5.0: None  # type: ignore[method-assign]
        bot_inst.get_channel = lambda cid: _FakeChannel() if cid == 9108 else None  # type: ignore[method-assign]
        bot_inst.api = SimpleNamespace(
            check_museum_sites_update=AsyncMock(return_value={"status": "ok", "etag": '"etag-38"', "rounds": [r38, r37, r36]}),
            get_museum_round_companies=AsyncMock(side_effect=fake_companies),
            get_museum_round_users=AsyncMock(return_value={}),
            _set_museum_cached=AsyncMock(),
        )

        # 1) 空資料庫首次同步：round38 與 round36 就緒、round37 404 -> 只將 round36/round38 納入基準，round37 設 pending 且不推進 ETag
        changed1 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertFalse(changed1)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round38"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "round37")
        self.assertEqual(self.store.get_meta("museum_sites_etag") or "", "")
        self.assertEqual(sent_payloads, [])

        # 2) round37 部署完成後重試 -> 補齊 round37 基準與快取、推進 ETag、清除 pending 並發送公告
        r37_ready["active"] = True
        with (
            patch.object(bot_mod, "build_museum_top3_embeds", return_value=[]),
            patch.object(bot_mod, "MuseumTop3View", return_value=None),
        ):
            changed2 = await bot_inst._check_and_run_museum_refresh(force=True)
        self.assertTrue(changed2)
        self.assertEqual(bot_inst._load_verified_museum_round_keys(), {"round36", "round37", "round38"})
        self.assertEqual([r["round"] for r in bot_inst.museum_rounds], ["round38", "round37", "round36"])
        self.assertEqual(self.store.get_meta("museum_pending_round_key"), "")
        self.assertEqual(self.store.get_meta("museum_sites_etag"), '"etag-38"')
        self.assertEqual(len(sent_payloads), 1)
        self.assertIn("round37", sent_payloads[0])


class TestZombieSubscriptionCleanup(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, "zombie.db")
        self.store = SubscriptionStore(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _make_bot(self) -> bot_mod.ACGNStockBot:
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._watchers_sync_dirty = False
        bot_inst.blacklisted_user_ids = set()
        bot_inst._user_delivery_locks = {}
        bot_inst._user_delivery_lock_guard = threading.Lock()
        bot_inst._delivery_lock_stripes = [asyncio.Lock() for _ in range(16)]
        bot_inst._in_flight_events = set()
        return bot_inst

    async def test_guild_channel_and_thread_delete_events_clean_subs_and_sync_watchers(self) -> None:
        bot_inst = self._make_bot()
        sync_calls = 0

        async def fake_sync() -> None:
            nonlocal sync_calls
            sync_calls += 1

        bot_inst.sync_realtime_watchers = fake_sync  # type: ignore[method-assign]

        self.store.upsert_price_alert(5001, 101, "c1", "公司A", 100, 100)
        self.store.upsert_trade_alert(5002, 101, "c1", "公司A", 10)
        self.store.upsert_order_alert(5003, 101, "c1", "公司A", "both")
        self.store.upsert_scheduled_sub(5004, 101, "c1", "公司A", 60)
        self.store.upsert_price_alert(5999, 101, "c1", "公司A", 100, 100)

        # on_guild_remove cleans channels + threads
        guild = types.SimpleNamespace(
            id=888,
            channels=[types.SimpleNamespace(id=5001)],
            threads=[types.SimpleNamespace(id=5002)],
        )
        await bot_inst.on_guild_remove(guild)
        self.assertEqual(self.store.list_channel_price_alerts(5001), [])
        self.assertEqual(self.store.list_channel_trade_alerts(5002), [])
        self.assertEqual(sync_calls, 1)

        # on_guild_channel_delete cleans channel + child threads
        ch = types.SimpleNamespace(id=5003, threads=[types.SimpleNamespace(id=5004)])
        await bot_inst.on_guild_channel_delete(ch)
        self.assertEqual(self.store.list_channel_order_alerts(5003), [])
        self.assertEqual(self.store.list_channel_scheduled_subs(5004), [])
        self.assertEqual(sync_calls, 2)

        # on_raw_thread_delete cleans uncached thread
        self.store.upsert_price_alert(5005, 101, "c1", "公司A", 100, 100)
        await bot_inst.on_raw_thread_delete(types.SimpleNamespace(thread_id=5005))
        self.assertEqual(self.store.list_channel_price_alerts(5005), [])
        self.assertEqual(sync_calls, 3)

        # Unrelated channel preserved
        self.assertEqual(len(self.store.list_channel_price_alerts(5999)), 1)

    async def test_404_unknown_channel_cleans_subs_while_403_forbidden_preserves_subs(self) -> None:
        bot_inst = self._make_bot()
        sync_calls = 0

        async def fake_sync() -> None:
            nonlocal sync_calls
            sync_calls += 1

        bot_inst.sync_realtime_watchers = fake_sync  # type: ignore[method-assign]

        self.store.upsert_price_alert(6001, 201, "c1", "公司A", 100, 100)
        self.store.upsert_price_alert(6002, 201, "c1", "公司A", 100, 100)

        class _FakeResp:
            def __init__(self, status: int) -> None:
                self.status = status
                self.reason = "error"

        async def fake_fetch(cid: int):
            if cid == 6001:
                raise bot_mod.discord.NotFound(_FakeResp(404), {"code": 10003, "message": "Unknown Channel"})
            raise bot_mod.discord.Forbidden(_FakeResp(403), {"code": 50001, "message": "Missing Access"})

        bot_inst.get_channel = lambda _cid: None  # type: ignore[method-assign]
        bot_inst.fetch_channel = fake_fetch  # type: ignore[method-assign]

        embed = bot_mod.discord.Embed(title="test")
        _, st_404 = await bot_inst._send_channel_notification(6001, embed=embed)
        self.assertEqual(st_404, "permanent")
        self.assertEqual(self.store.list_channel_price_alerts(6001), [])
        self.assertEqual(sync_calls, 1)

        _, st_403 = await bot_inst._send_channel_notification(6002, embed=embed)
        self.assertEqual(st_403, "permanent")
        # 403 MUST NOT delete subscriptions!
        self.assertEqual(len(self.store.list_channel_price_alerts(6002)), 1)
        self.assertEqual(sync_calls, 1)



class TestCrossChannelMySubscriptions(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(os.path.join(self._tmpdir.name, "cross.db"))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    async def test_cross_channel_embed_options_and_multiselect_unsubscribe(self) -> None:
        import acgnbot.subscriptions_view as sv_mod

        uid = 55001
        self.store.upsert_price_alert(1001, uid, "c1", "公司甲", 10, 10)
        self.store.upsert_trade_alert(1002, uid, "c2", "公司乙", 500)
        self.store.upsert_vip_alert(1002, uid, "all_vip")

        ch_labels = {1001: "ServerA / #ch-1001", 1002: "ServerA / #ch-1002"}
        emb = sv_mod.build_user_cross_channel_embed(self.store, uid, channel_labels=ch_labels)
        self.assertIn("2", emb.description or "")
        self.assertIn("3", emb.description or "")
        opts = sv_mod.build_cross_channel_unsubscribe_options(self.store, uid, channel_labels=ch_labels)
        self.assertEqual(len(opts), 3)

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._watchers_sync_dirty = False
        synced = 0

        async def fake_sync() -> None:
            nonlocal synced
            synced += 1

        bot_inst.sync_realtime_watchers = fake_sync  # type: ignore[method-assign]
        orig_bot = sv_mod.bot
        sv_mod.install(bot=bot_inst)
        try:
            view = sv_mod.CrossChannelUnsubscribeView(uid, opts, channel_labels=ch_labels)
            edited: dict[str, object] = {}

            async def fake_edit(**kwargs):
                edited.update(kwargs)

            inter = types.SimpleNamespace(
                user=types.SimpleNamespace(id=uid),
                data={"values": ["price:1001:c1", "vip:1002:all_vip:"]},
                response=types.SimpleNamespace(defer=fake_edit, edit_message=fake_edit),
                edit_original_response=fake_edit,
            )
            await view._on_select(inter)
            self.assertEqual(synced, 1)
            self.assertEqual(self.store.list_channel_price_alerts(1001), [])
            self.assertEqual(self.store.list_channel_vip_alerts(1002), [])
            self.assertEqual(len(self.store.list_channel_trade_alerts(1002)), 1)
            self.assertIn("2", str(edited.get("content") or ""))
        finally:
            sv_mod.install(bot=orig_bot)



class TestPerUserSubQuota(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(os.path.join(self._tmpdir.name, "quota.db"))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    async def test_bot_quota_enforces_for_regular_user_and_exempts_owner(self) -> None:
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store

        async def fake_is_owner(uid: int, *, force_refresh: bool = False) -> bool:
            return uid == 999

        bot_inst.is_bot_owner = fake_is_owner  # type: ignore[method-assign]

        self.store.upsert_trade_alert(1001, 101, "c1", "公司A", 0)
        self.store.upsert_trade_alert(1002, 101, "c2", "公司B", 0)
        self.store.upsert_trade_alert(1001, 999, "c1", "公司A", 0)
        self.store.upsert_trade_alert(1002, 999, "c2", "公司B", 0)

        # Regular user at quota=2: new sub rejected, existing update allowed
        err_new = await bot_inst.check_sub_quota_or_error(101, "trade", channel_id=1001, existing_key="c3", quota_override=2)
        self.assertIsNotNone(err_new)
        self.assertIn("2/2", err_new or "")

        err_upd = await bot_inst.check_sub_quota_or_error(101, "trade", channel_id=1001, existing_key="c1", quota_override=2)
        self.assertIsNone(err_upd)

        # Bot owner is always exempt
        err_owner = await bot_inst.check_sub_quota_or_error(999, "trade", channel_id=1001, existing_key="c3", quota_override=2)
        self.assertIsNone(err_owner)



class TestInteractiveHelpGuide(unittest.IsolatedAsyncioTestCase):
    async def test_all_help_categories_render_and_dropdown_switches_category(self) -> None:
        from acgnbot.help_view import HELP_CATEGORY_ORDER, HelpCategoryView, build_help_embed

        for cat in HELP_CATEGORY_ORDER:
            emb = build_help_embed(cat)
            self.assertTrue(bool(emb.title))
            self.assertGreaterEqual(len(emb.fields), 1)
        # Alerts category explicitly notes season-cleared vs preserved
        alerts_emb = build_help_embed("alerts")
        field_names = " ".join((f["name"] if isinstance(f, dict) else f.name) for f in alerts_emb.fields)
        self.assertIn("換賽季自動清除", field_names)
        self.assertIn("跨賽季保留", field_names)

        view = HelpCategoryView(owner_id=42, current_category="overview")
        edited: dict[str, object] = {}

        async def fake_edit(**kwargs):
            edited.update(kwargs)

        # Other user rejected
        rejected: dict[str, object] = {}

        async def fake_send(*args, **kwargs):
            rejected["args"] = args
            rejected["kwargs"] = kwargs

        inter_other = types.SimpleNamespace(
            user=types.SimpleNamespace(id=99),
            data={"values": ["market"]},
            response=types.SimpleNamespace(send_message=fake_send, edit_message=fake_edit),
        )
        await view._on_select(inter_other)
        self.assertTrue(rejected.get("kwargs", {}).get("ephemeral"))

        # Owner switches to market
        inter_owner = types.SimpleNamespace(
            user=types.SimpleNamespace(id=42),
            data={"values": ["market"]},
            response=types.SimpleNamespace(send_message=fake_send, edit_message=fake_edit),
        )
        await view._on_select(inter_owner)
        self.assertIn("行情查詢", edited["embed"].title)

    async def test_all_help_slash_commands_exist_in_bot_tree(self) -> None:
        """回歸測試：/help 各分類中提及的每一個斜線指令，都必須真實註冊於 bot.py 的指令樹中。"""
        import ast
        import re
        from pathlib import Path
        from acgnbot.help_view import HELP_CATEGORY_ORDER, build_help_embed

        bot_src = Path("bot.py").read_text(encoding="utf-8")
        tree = ast.parse(bot_src)
        registered: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "command":
                        for kw in dec.keywords:
                            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                registered.add(kw.value.value)

        self.assertTrue(registered)
        cmd_re = re.compile(r"`/([a-z][a-z0-9_*]*)")
        missing: list[tuple[str, str]] = []
        for cat in HELP_CATEGORY_ORDER:
            emb = build_help_embed(cat)
            chunks = [emb.title or "", emb.description or ""]
            for f in emb.fields:
                chunks.append(f["name"] if isinstance(f, dict) else (f.name or ""))
                chunks.append(f["value"] if isinstance(f, dict) else (f.value or ""))
            for text in chunks:
                for token in cmd_re.findall(text):
                    if token.endswith("*"):
                        prefix = token[:-1]
                        if not any(c.startswith(prefix) for c in registered):
                            missing.append((cat, f"/{token}"))
                    elif token not in registered:
                        missing.append((cat, f"/{token}"))

        self.assertEqual(missing, [], f"/help 包含未註冊的指令: {missing}")



class TestContextMenuExtensions(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(os.path.join(self._tmpdir.name, "ctx.db"))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    async def test_extract_message_acgn_target_from_url_embed_and_catalog_text(self) -> None:
        # 1) Direct company URL in content
        msg_url = types.SimpleNamespace(
            content="快看這家 https://acgn-stock.com/company/detail/CompId12345678901 漲停了",
            embeds=[],
        )
        self.assertEqual(bot_mod._extract_message_acgn_target(msg_url, company_catalog=[]), ("company", "CompId12345678901"))

        # 2) Foundation URL inside embed
        emb = types.SimpleNamespace(
            url="https://acgn-stock.com/foundation/view/FoundId1234567890",
            title="新創通知",
            description="",
            fields=[],
        )
        msg_emb = types.SimpleNamespace(content="", embeds=[emb])
        self.assertEqual(bot_mod._extract_message_acgn_target(msg_emb, company_catalog=[]), ("foundation", "FoundId1234567890"))

        # 3) Plain company name fallback from catalog (longest match wins)
        catalog = [
            {"_id": "c_short", "companyName": "星光"},
            {"_id": "c_long", "companyName": "星光重工股份有限公司"},
        ]
        msg_txt = types.SimpleNamespace(content="剛剛星光重工股份有限公司成交一大筆", embeds=[])
        self.assertEqual(bot_mod._extract_message_acgn_target(msg_txt, company_catalog=catalog), ("company", "c_long"))

    async def test_quick_subscribe_company_view_enforces_quota_and_creates_subs(self) -> None:
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst._watchers_sync_dirty = False
        synced = 0

        async def fake_sync() -> None:
            nonlocal synced
            synced += 1

        async def fake_is_owner(uid: int, *, force_refresh: bool = False) -> bool:
            return False

        bot_inst.sync_realtime_watchers = fake_sync  # type: ignore[method-assign]
        bot_inst.is_bot_owner = fake_is_owner  # type: ignore[method-assign]

        orig_bot = bot_mod.bot
        bot_mod.bot = bot_inst
        try:
            view = bot_mod.QuickSubscribeCompanyView(
                owner_id=301,
                channel_id=7001,
                company_id="comp_q1",
                company_name="快訂公司",
                last_price=50,
                list_price=50,
            )
            sent: list[dict[str, object]] = []

            async def fake_send(*args, **kwargs):
                sent.append({"args": args, "kwargs": kwargs})

            inter = types.SimpleNamespace(
                user=types.SimpleNamespace(id=301),
                response=types.SimpleNamespace(defer=fake_send, send_message=fake_send),
                followup=types.SimpleNamespace(send=fake_send),
            )
            btn = view.btn_sub_price
            if hasattr(btn, "callback") and callable(btn.callback):
                await btn.callback(inter)
            else:
                await btn(inter, None)
            self.assertEqual(synced, 1)
            self.assertEqual(len(self.store.list_channel_price_alerts(7001, user_id=301)), 1)
            self.assertTrue(sent[-1]["kwargs"].get("ephemeral"))
        finally:
            bot_mod.bot = orig_bot


class TestBacklogP2ReviewFixes(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(os.path.join(self._tmpdir.name, "p2.db"))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    async def test_p3_on_guild_remove_cleans_archived_threads_via_persisted_channel_guild(self) -> None:
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._watchers_sync_dirty = False
        bot_inst._channel_guild_cache = {}
        sync_calls = 0

        async def fake_sync() -> None:
            nonlocal sync_calls
            sync_calls += 1

        bot_inst.sync_realtime_watchers = fake_sync  # type: ignore[method-assign]

        # 1) User interacts in an archived thread (7701) inside guild 901 -> persisted to channel_guilds
        inter = types.SimpleNamespace(channel_id=7701, guild_id=901)
        await bot_inst.on_interaction(inter)
        self.assertEqual(self.store.get_channel_ids_by_guild(901), [7701])

        # Subscribe in archived thread 7701 (guild 901), active channel 7702 (guild 901), and another guild 902 (7799)
        self.store.upsert_price_alert(7701, 101, "c1", "公司A", 100, 100)
        self.store.upsert_trade_alert(7701, 101, "c1", "公司A", 5)
        self.store.upsert_order_alert(7702, 101, "c1", "公司A", "both")
        self.store.upsert_price_alert(7799, 101, "c1", "公司A", 100, 100)
        self.store.upsert_channel_guild(7799, 902)

        # 2) Simulate guild 901 removal where Discord cache only has active channel 7702
        #    (archived thread 7701 is NOT in guild.channels or guild.threads)
        guild_901 = types.SimpleNamespace(
            id=901,
            channels=[types.SimpleNamespace(id=7702)],
            threads=[],
        )
        await bot_inst.on_guild_remove(guild_901)

        # Archived thread 7701 and active channel 7702 must both be cleaned; guild 902 (7799) untouched
        self.assertEqual(self.store.list_channel_price_alerts(7701), [])
        self.assertEqual(self.store.list_channel_trade_alerts(7701), [])
        self.assertEqual(self.store.list_channel_order_alerts(7702), [])
        self.assertEqual(self.store.get_channel_ids_by_guild(901), [])
        self.assertEqual(len(self.store.list_channel_price_alerts(7799)), 1)
        self.assertEqual(self.store.get_channel_ids_by_guild(902), [7799])
        self.assertEqual(sync_calls, 1)

    async def test_p3_on_ready_backfills_historical_archived_threads_via_fetch_channel(self) -> None:
        from unittest.mock import PropertyMock, patch

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._channel_guild_cache = {}
        bot_inst._write_health_status = lambda **kwargs: None

        # Historical archived thread 7801 already has a subscription, but no channel_guilds mapping yet
        self.store.upsert_price_alert(7801, 101, "c1", "公司A", 100, 100)
        fetched_ids: list[int] = []

        async def fake_fetch_channel(cid: int):
            fetched_ids.append(int(cid))
            if int(cid) == 7801:
                return types.SimpleNamespace(id=7801, guild=types.SimpleNamespace(id=905))
            return None

        bot_inst.get_channel = lambda cid: None
        bot_inst.fetch_channel = fake_fetch_channel
        with patch.object(
            type(bot_inst), "user", new_callable=PropertyMock, return_value="TestBot", create=True
        ), patch.object(
            type(bot_inst), "guilds", new_callable=PropertyMock, return_value=[], create=True
        ):
            await bot_inst.on_ready()

        self.assertEqual(fetched_ids, [7801])
        self.assertEqual(self.store.get_channel_ids_by_guild(905), [7801])

    async def test_p2_on_ready_backfill_cleans_404_preserves_403_and_transient(self) -> None:
        from unittest.mock import PropertyMock, patch

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._channel_guild_cache = {}
        bot_inst._write_health_status = lambda **kwargs: None
        sync_calls = 0

        async def fake_sync():
            nonlocal sync_calls
            sync_calls += 1

        bot_inst.sync_realtime_watchers = fake_sync

        # 7901 -> 404 Unknown Channel (should clean), 7902 -> 403 Forbidden (keep), 7903 -> transient (keep)
        self.store.upsert_price_alert(7901, 101, "c1", "公司A", 100, 100)
        self.store.upsert_price_alert(7902, 101, "c2", "公司B", 100, 100)
        self.store.upsert_price_alert(7903, 101, "c3", "公司C", 100, 100)

        class _FakeResp:
            def __init__(self, status: int):
                self.status = status
                self.reason = "error"

        async def fake_fetch_channel(cid: int):
            if int(cid) == 7901:
                raise bot_mod.discord.NotFound(_FakeResp(404), {"code": 10003, "message": "Unknown Channel"})
            if int(cid) == 7902:
                raise bot_mod.discord.Forbidden(_FakeResp(403), {"code": 50001, "message": "Missing Access"})
            raise RuntimeError("temporary network timeout")

        bot_inst.get_channel = lambda cid: None
        bot_inst.fetch_channel = fake_fetch_channel
        with patch.object(
            type(bot_inst), "user", new_callable=PropertyMock, return_value="TestBot", create=True
        ), patch.object(
            type(bot_inst), "guilds", new_callable=PropertyMock, return_value=[], create=True
        ):
            await bot_inst.on_ready()

        self.assertEqual(self.store.list_channel_price_alerts(7901), [])
        self.assertEqual(len(self.store.list_channel_price_alerts(7902)), 1)
        self.assertEqual(len(self.store.list_channel_price_alerts(7903)), 1)
        self.assertEqual(sync_calls, 1)

    async def test_p2_cross_channel_embed_respects_discord_6000_char_limit(self) -> None:
        from acgnbot.subscriptions_view import build_user_cross_channel_embed

        # 建立 15 個頻道、每頻道 30 筆長名稱訂閱，總量遠超單一 Embed 6,000 字上限
        for ch_idx in range(15):
            cid = 91000 + ch_idx
            for sub_idx in range(30):
                self.store.upsert_price_alert(
                    cid,
                    555,
                    f"comp_{ch_idx}_{sub_idx}",
                    f"超長測試股份有限公司名稱第{ch_idx:02d}頻道第{sub_idx:02d}號角色",
                    100 + sub_idx,
                    100 + sub_idx,
                )

        ch_labels = {91000 + i: f"測試伺服器名稱／第{i:02d}個股市通知頻道" for i in range(15)}
        embed = build_user_cross_channel_embed(self.store, 555, channel_labels=ch_labels)

        fields = getattr(embed, "fields", None) or getattr(embed, "_fields", []) or []
        footer_obj = getattr(embed, "footer", None)
        footer_text = getattr(footer_obj, "text", None) or ""
        total_chars = len(getattr(embed, "title", "") or "") + len(getattr(embed, "description", "") or "") + len(footer_text)
        for fld in fields:
            fname = fld["name"] if isinstance(fld, dict) else (getattr(fld, "name", "") or "")
            fval = fld["value"] if isinstance(fld, dict) else (getattr(fld, "value", "") or "")
            self.assertLessEqual(len(fname), 256)
            self.assertLessEqual(len(fval), 1024)
            total_chars += len(fname) + len(fval)

        self.assertLessEqual(total_chars, 6000)
        field_names = [
            (fld["name"] if isinstance(fld, dict) else (getattr(fld, "name", "") or ""))
            for fld in fields
        ]
        self.assertIn("其他頻道", field_names)

    async def test_p2_db_restore_workflow_uses_python_dotenv_for_quoted_env(self) -> None:
        import subprocess, sys

        wf_path = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "db-restore.yml"
        wf_text = wf_path.read_text(encoding="utf-8")
        self.assertIn("dotenv_values", wf_text)
        self.assertNotIn("grep -E '^DB_PATH='", wf_text)
        self.assertNotIn("grep -E '^DB_BACKUP_DIR='", wf_text)

        try:
            import dotenv  # noqa: F401
        except ImportError:
            self.skipTest("python-dotenv not installed in minimal test environment")

        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            env_file.write_text(
                'DB_PATH="/var/lib/acgn/my db/acgn_bot.db"\n'
                "DB_BACKUP_DIR='/mnt/backup/acgn'\n"
                'export GCS_BACKUP_BUCKET="gs://my-bucket/"\n',
                encoding="utf-8",
            )
            out = subprocess.check_output(
                [
                    sys.executable,
                    "-c",
                    'import sys; from dotenv import dotenv_values; vals = dotenv_values(".env"); '
                    'sys.stdout.write(chr(0).join((vals.get(k) or "") for k in ("DB_PATH", "DB_BACKUP_DIR", "GCS_BACKUP_BUCKET")) + chr(0))',
                ],
                cwd=td,
            )
            parts = out.decode("utf-8").split("\0")[:3]
            self.assertEqual(
                parts,
                ["/var/lib/acgn/my db/acgn_bot.db", "/mnt/backup/acgn", "gs://my-bucket/"],
            )

    async def test_p2_public_display_name_cannot_inject_markdown_links(self) -> None:
        import acgnbot.company_views as company_views
        import acgnbot.season_report as season_report
        from acgnbot.formatting import escape_markdown_link_label, format_user_display

        evil_name = r"Player](https://evil.example) [\(x)"
        # 1. format_user_display() 維持回傳原始字串，不對一般純文字重複跳脫
        raw_disp = format_user_display("u_evil", "orig@gmail.com", custom_display_names={"u_evil": evil_name})
        self.assertEqual(raw_disp, evil_name)

        # 2. escape_markdown_link_label() 完整跳脫反斜線與 []()
        escaped = escape_markdown_link_label(evil_name)
        self.assertNotIn("](https://evil.example)", escaped)
        self.assertIn(r"\]\(https://evil.example\)", escaped)
        self.assertIn(r"\\", escaped)

        # 3. company_views.resolve_company_officers() 與 build_company_profile_embed() 無法注入外部連結
        fake_bot = types.SimpleNamespace(
            fsc_member_ids=set(),
            user_roles_map={},
            bound_display_names={"u_evil": evil_name},
        )
        fake_api = types.SimpleNamespace()
        orig_cv_bot = company_views.bot
        orig_sr_bot = season_report.bot
        try:
            company_views.bot = fake_bot
            season_report.bot = fake_bot

            company = {
                "_id": "c_md",
                "companyName": "安全測試公司",
                "grade": "A",
                "chairman": "u_evil",
                "manager": "u_evil",
                "founder": "u_evil",
                "description": "",
            }
            chair_md, mgr_md = await company_views.resolve_company_officers(fake_api, self.store, company)
            for link_md in (chair_md, mgr_md):
                self.assertNotIn("](https://evil.example)", link_md)
                self.assertTrue(link_md.endswith(f"]({bot_mod.BASE_URL}/accountInfo/u_evil)"))

            prof_embed = await company_views.build_company_profile_embed(fake_api, self.store, company)
            prof_fields = getattr(prof_embed, "fields", None) or getattr(prof_embed, "_fields", []) or []
            prof_text = "\n".join(
                (fld["value"] if isinstance(fld, dict) else (getattr(fld, "value", "") or ""))
                for fld in prof_fields
            )
            self.assertNotIn("](https://evil.example)", prof_text)
            self.assertIn(f"]({bot_mod.BASE_URL}/accountInfo/u_evil)", prof_text)

            # 4. season_report.build_season_report_embed(tab="wealth") 無法注入外部連結
            sr_embed = season_report.build_season_report_embed(
                season_doc={"_id": "s1", "beginDate": {"$date": 1700000000000}, "endDate": {"$date": 1700600000000}},
                report={"wealth": [{"userId": "u_evil", "money": 5000, "stocksValue": 7000}]},
                company_names={},
                user_names={"u_evil": "orig@gmail.com"},
                tab="wealth",
                page=0,
            )
            desc = getattr(sr_embed, "description", "") or ""
            self.assertNotIn("](https://evil.example)", desc)
            self.assertIn(f"]({bot_mod.BASE_URL}/accountInfo/u_evil)", desc)

            # 5. 角色徽章（如企劃部／金管會）於 Markdown 連結內應使用全形括號，不得出現字面 \[ / \]
            fake_bot.user_roles_map = {"u_planner": ["planner"]}
            sr_badge_embed = season_report.build_season_report_embed(
                season_doc={"_id": "s1", "beginDate": {"$date": 1700000000000}, "endDate": {"$date": 1700600000000}},
                report={"wealth": [{"userId": "u_planner", "money": 5000, "stocksValue": 7000}]},
                company_names={},
                user_names={"u_planner": "iamoldtwo"},
                tab="wealth",
                page=0,
            )
            badge_desc = getattr(sr_badge_embed, "description", "") or ""
            self.assertIn(f"[iamoldtwo 〔📝企劃部〕]({bot_mod.BASE_URL}/accountInfo/u_planner)", badge_desc)
            self.assertNotIn(r"\[", badge_desc)
            self.assertNotIn(r"\]", badge_desc)
        finally:
            company_views.bot = orig_cv_bot
            season_report.bot = orig_sr_bot

    async def test_p2_public_display_name_escaped_in_orders_directors_and_realtime_embeds(self) -> None:
        import acgnbot.company_views as company_views

        evil_md = "[官方客服](https://evil.example)"
        escaped_md = r"\[官方客服\]\(https://evil.example\)"

        async def _fake_get_orders(cid: str, order_type: str, offset: int = 0):
            if order_type == "buy":
                return [{"userId": "u_evil", "unitPrice": 120, "amount": 50, "done": 10}]
            return [{"userId": "u_evil", "unitPrice": 130, "amount": 20, "done": 0}]

        async def _fake_get_directors(cid: str, offset: int = 0):
            return [{"userId": "u_evil", "stocks": 250}]

        async def _fake_user_info(uid: str, **kwargs):
            return {"_id": uid, "name": "orig@gmail.com", "roles": []}

        fake_api = types.SimpleNamespace(
            get_company_orders=_fake_get_orders,
            get_company_directors=_fake_get_directors,
            get_user_info_http=_fake_user_info,
        )
        fake_bot = types.SimpleNamespace(
            fsc_member_ids=set(),
            user_roles_map={},
            bound_display_names={"u_evil": evil_md},
            api=types.SimpleNamespace(_picture_small_map={}),
        )
        comp = {
            "_id": "c_md_embed",
            "companyName": "掛單與股東安全測試公司",
            "listPrice": 100,
            "lastPrice": 120,
            "totalRelease": 1000,
            "chairman": "",
            "manager": "",
        }

        orig_cv_bot = company_views.bot
        try:
            company_views.bot = fake_bot

            # 1. company_views.build_orders_embed() 掛單欄位不得形成可點擊外部連結
            orders_embed = await company_views.build_orders_embed(fake_api, self.store, comp)
            order_fields = getattr(orders_embed, "fields", None) or getattr(orders_embed, "_fields", []) or []
            order_text = "\n".join(
                (fld["value"] if isinstance(fld, dict) else (getattr(fld, "value", "") or ""))
                for fld in order_fields
            )
            self.assertNotIn(evil_md, order_text)
            self.assertIn(escaped_md, order_text)

            # 2. company_views.build_directors_embed_and_options() 描述需跳脫，但 SelectOption 純文字標籤不重複跳脫
            dir_embed, dir_opts, _ = await company_views.build_directors_embed_and_options(fake_api, self.store, comp, page=0)
            dir_desc = getattr(dir_embed, "description", "") or ""
            self.assertNotIn(evil_md, dir_desc)
            self.assertIn(escaped_md, dir_desc)
            self.assertEqual(len(dir_opts), 1)
            self.assertIn(evil_md, dir_opts[0].label)
            self.assertNotIn(r"\[", dir_opts[0].label)
        finally:
            company_views.bot = orig_cv_bot

        # 3. bot.py 即時掛單與即時成交通知 Embed 欄位皆須跳脫公開顯示名稱
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.bound_display_names = {"u_evil": evil_md}
        bot_inst.blacklisted_user_ids = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.company_cache = {"c_md_embed": {"companyName": "掛單與股東安全測試公司"}}
        bot_inst._known_trade_ids = {}
        bot_inst._known_order_ids = {}
        bot_inst._trade_seen_keys = set()
        bot_inst._order_seen_keys = set()
        bot_inst._recent_order_fingerprints = {}
        bot_inst._recent_notify_locks = {}
        bot_inst._notified_keys = {}
        bot_inst._notified_order_keys = {}
        bot_inst._notified_trade_keys = {}
        bot_inst._notified_locks = {}
        bot_inst._channel_locks = {}
        bot_inst.ddp = None
        bot_inst.realtime = types.SimpleNamespace(docs={"orders": {}})
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = [asyncio.Lock() for _ in range(16)]
        bot_inst._user_delivery_locks = {}
        bot_inst._user_delivery_lock_guard = bot_mod.threading.Lock()
        bot_inst.api = fake_api

        self.store.upsert_trade_alert(9955, 7901, "c_md_embed", "掛單與股東安全測試公司", 1)
        self.store.upsert_order_alert(9955, 7901, "c_md_embed", "掛單與股東安全測試公司", "both", [])

        sent_embeds: list[discord.Embed] = []

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            def __init__(self, cid: int):
                self.id = cid
            async def _get_channel(self):
                return self
            async def send(self, content=None, *, embed=None, **kwargs):
                if embed is not None:
                    sent_embeds.append(embed)
                return types.SimpleNamespace(id=self.id)

        ch_obj = _FakeChannel(9955)
        bot_inst.get_channel = lambda cid: ch_obj if int(cid) == 9955 else None

        ok_tr = await bot_inst._on_realtime_trade_added(
            {
                "_id": "tr_md_1",
                "companyId": "c_md_embed",
                "userId": ["u_evil", "u_evil"],
                "data": {"price": 120, "amount": 5},
                "createdAt": {"$date": 1765878400000},
            }
        )
        ok_ord = await bot_inst._on_realtime_order_added(
            {
                "_id": "ord_md_1",
                "_source": "orders",
                "companyId": "c_md_embed",
                "orderType": "購入",
                "userId": "u_evil",
                "unitPrice": 120,
                "amount": 10,
                "done": 0,
                "createdAt": {"$date": 1765878401000},
            }
        )
        self.assertTrue(ok_tr)
        self.assertTrue(ok_ord)
        self.assertEqual(len(sent_embeds), 2)

        for emb in sent_embeds:
            flds = getattr(emb, "fields", None) or getattr(emb, "_fields", []) or []
            joined = "\n".join(
                (fld["value"] if isinstance(fld, dict) else (getattr(fld, "value", "") or ""))
                for fld in flds
            )
            self.assertNotIn(evil_md, joined)
            self.assertIn(escaped_md, joined)

        # 4. 尖括號 Email／電話自動連結在 Embed Markdown 中也必須被跳脫中和
        for raw_autolink, esc_autolink in (
            ("<support@evil.example>", r"\<support@evil.example\>"),
            ("<+852 9123 4567>", r"\<+852 9123 4567\>"),
        ):
            fake_bot.bound_display_names = {"u_evil": raw_autolink}
            orig_cv_bot = company_views.bot
            try:
                company_views.bot = fake_bot
                o_emb = await company_views.build_orders_embed(fake_api, self.store, comp)
                o_flds = getattr(o_emb, "fields", None) or getattr(o_emb, "_fields", []) or []
                o_txt = "\n".join(
                    (fld["value"] if isinstance(fld, dict) else (getattr(fld, "value", "") or ""))
                    for fld in o_flds
                )
                self.assertNotIn(raw_autolink, o_txt)
                self.assertIn(esc_autolink, o_txt)

                d_emb, d_opts, _ = await company_views.build_directors_embed_and_options(fake_api, self.store, comp, page=0)
                d_desc = getattr(d_emb, "description", "") or ""
                self.assertNotIn(raw_autolink, d_desc)
                self.assertIn(esc_autolink, d_desc)
                self.assertIn(raw_autolink, d_opts[0].label)
            finally:
                company_views.bot = orig_cv_bot

    async def test_p2_1_foundation_invest_confirm_enforces_quota_and_warns_full_autofollow(self) -> None:
        from unittest.mock import AsyncMock, patch

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst._settled_foundation_ids = set()
        bot_inst._foundation_invest_locks = {}
        bot_inst._meta_json_lock = bot_mod.threading.Lock()
        bot_inst.realtime = None
        bot_inst.schedule_foundation_end_check_async = AsyncMock(return_value=1800000000)
        bot_inst.is_bot_owner = AsyncMock(return_value=False)

        fdoc_a = {"_id": "fid_a", "companyName": "新創A", "invest": [{"userId": "u1", "amount": 1000}]}
        fdoc_b = {"_id": "fid_b", "companyName": "新創B", "invest": [{"userId": "u1", "amount": 1000}]}
        # Already at foundation_invest quota=1
        self.store.upsert_foundation_invest_alert(8801, 501, "fid_a", "新創A", ["price"])

        orig_bot = bot_mod.bot
        orig_found_bot = bot_mod._foundations_mod.bot
        bot_mod.bot = bot_inst
        bot_mod._foundations_mod.bot = bot_inst
        try:
            with patch.object(bot_mod, "USER_SUB_QUOTA_PER_TYPE", 1), patch.object(
                bot_mod._foundations_mod, "_get_cached_active_foundation", side_effect=lambda fid: fdoc_b if fid == "fid_b" else fdoc_a
            ):
                # 1) Confirming 2nd foundation_invest while at quota=1 must be rejected
                view_b = bot_mod.FoundationInvestSetupView(
                    channel_id=8801,
                    owner_id=501,
                    foundation_id="fid_b",
                    company_name="新創B",
                    foundation=fdoc_b,
                    current_auto_follow=("price",),
                    is_existing=False,
                )
                edited: list[str] = []

                async def _fake_edit(*, content=None, embed=None, view=None):
                    edited.append(str(content or ""))

                inter_b = types.SimpleNamespace(
                    user=types.SimpleNamespace(id=501),
                    response=types.SimpleNamespace(edit_message=_fake_edit, defer=AsyncMock()),
                    edit_original_response=_fake_edit,
                )
                await view_b._on_confirm(inter_b)
                self.assertEqual(len(edited), 1)
                self.assertIn("已達上限", edited[-1])
                self.assertIsNone(self.store.get_foundation_invest_alert(8801, 501, "fid_b"))

                # 2) Free foundation_invest slot, fill price quota=1, then confirm fid_b with price+order -> succeeds with warning
                self.store.remove_foundation_invest_alert(8801, 501, "fid_a")
                self.store.upsert_price_alert(8801, 501, "comp_full", "已滿公司", 100, 100)
                view_b.selected_types = ("price", "order")
                await view_b._on_confirm(inter_b)
                self.assertIsNotNone(self.store.get_foundation_invest_alert(8801, 501, "fid_b"))
                self.assertIn("已訂閱", edited[-1])
                self.assertIn("已達上限", edited[-1])
                self.assertIn("股價", edited[-1])
        finally:
            bot_mod.bot = orig_bot
            bot_mod._foundations_mod.bot = orig_found_bot

    async def test_p2_1_foundation_ipo_auto_follow_respects_per_type_quota(self) -> None:
        from unittest.mock import AsyncMock, patch

        # User 501 already has 1 price alert (at quota=1) and 0 order alerts
        self.store.upsert_price_alert(8810, 501, "comp_existing", "既有公司", 50, 50)
        self.store.upsert_foundation_invest_alert(8810, 501, "fid_ipo", "上市新創", ["price", "order"])

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.blacklisted_user_ids = set()
        bot_inst._owner_ids = set()
        bot_inst.is_bot_owner = AsyncMock(return_value=False)
        bot_inst.sync_realtime_watchers = AsyncMock()
        delivered: list[dict] = []

        async def _fake_deliver(event_key, ch_id, *, content=None, embed=None, allowed_mentions=None, recipient_user_ids=None):
            delivered.append({"event_key": event_key, "embed": embed, "recipients": list(recipient_user_ids or [])})
            return True, "delivered"

        bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[method-assign]

        with patch.object(bot_mod, "USER_SUB_QUOTA_PER_TYPE", 1):
            await bot_inst._handle_foundation_invest_settlement(
                "fid_ipo",
                cname="上市新創",
                outcome="success",
                company={"_id": "fid_ipo", "companyName": "上市新創", "lastPrice": 128, "listPrice": 128},
                picture="",
                end_ts=1800000000,
            )

        # price quota was full -> NOT added; order had space -> added; foundation_invest cleaned
        self.assertEqual([a.company_id for a in self.store.list_channel_price_alerts(8810, user_id=501)], ["comp_existing"])
        self.assertEqual([o.company_id for o in self.store.list_channel_order_alerts(8810, user_id=501)], ["fid_ipo"])
        self.assertEqual(self.store.list_foundation_invest_alerts_by_foundation("fid_ipo"), [])
        self.assertEqual(len(delivered), 1)
        field_text = " ".join(
            str(f["value"] if isinstance(f, dict) else f.value) for f in delivered[0]["embed"].fields
        )
        self.assertIn("因達配額上限略過", field_text)
        self.assertIn("股價", field_text)

    async def test_p2_3_cross_channel_unsubscribe_finv_uses_settlement_lock_and_reports_settled(self) -> None:
        from unittest.mock import AsyncMock

        self.store.upsert_foundation_invest_alert(8820, 601, "fid_lock", "鎖定新創", ["price"])

        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst._watchers_sync_dirty = False
        bot_inst._foundation_invest_locks = {}
        bot_inst._settled_foundation_ids = set()
        bot_inst.get_channel = lambda cid: None  # type: ignore[method-assign]
        bot_inst.sync_realtime_watchers = AsyncMock()

        locked_calls: list[tuple[int, int, str]] = []
        orig_locked_remove = bot_inst.remove_foundation_invest_alert_locked

        async def _spy_locked_remove(channel_id: int, user_id: int, foundation_id: str) -> tuple[bool, bool]:
            locked_calls.append((channel_id, user_id, foundation_id))
            return await orig_locked_remove(channel_id, user_id, foundation_id)

        bot_inst.remove_foundation_invest_alert_locked = _spy_locked_remove  # type: ignore[method-assign]

        orig_bot = bot_mod.bot
        orig_sv_bot = bot_mod._subscriptions_view_mod.bot
        bot_mod.bot = bot_inst
        bot_mod._subscriptions_view_mod.bot = bot_inst
        try:
            opts = bot_mod.build_cross_channel_unsubscribe_options(self.store, 601)
            view = bot_mod.CrossChannelUnsubscribeView(601, opts)

            deferred_called = False
            edited_orig: list[str] = []

            async def _fake_defer():
                nonlocal deferred_called
                deferred_called = True

            async def _fake_edit_orig(*, content=None, embed=None, view=None):
                edited_orig.append(str(content or ""))

            inter = types.SimpleNamespace(
                user=types.SimpleNamespace(id=601),
                data={"values": ["finv:8820:fid_lock"]},
                response=types.SimpleNamespace(defer=_fake_defer, edit_message=AsyncMock()),
                edit_original_response=_fake_edit_orig,
            )

            # Hold settlement lock while _on_select starts -> simulate settlement completing under lock
            lock = bot_inst._get_foundation_invest_lock("fid_lock")
            await lock.acquire()
            task = asyncio.create_task(view._on_select(inter))
            await asyncio.sleep(0.02)
            # While lock is held, _on_select must have deferred and be waiting
            self.assertTrue(deferred_called)
            self.assertEqual(edited_orig, [])
            # Simulate settlement cleaning the alert and marking settled before releasing lock
            self.store.remove_foundation_invest_alerts_by_foundation("fid_lock")
            bot_inst._settled_foundation_ids.add("fid_lock")
            lock.release()
            await task

            self.assertEqual(locked_calls, [(8820, 601, "fid_lock")])
            self.assertEqual(len(edited_orig), 1)
            self.assertIn("剛完成結算並已自動清理", edited_orig[0])
            inter.response.edit_message.assert_not_awaited()
        finally:
            bot_mod.bot = orig_bot
            bot_mod._subscriptions_view_mod.bot = orig_sv_bot


    async def test_format_user_display_custom_display_name_and_personal_alias(self):
        from acgnbot.formatting import format_user_display

        custom = {"u1": "Hang Gor"}
        aliases = {"u1": "我的小帳", "u2": "神秘賣家"}

        # Public custom display name overrides masked email
        self.assertEqual(
            format_user_display("u1", "5210e90f48@gmail.com", custom_display_names=custom),
            "Hang Gor",
        )
        # Personal alias prepends around public custom display name
        self.assertEqual(
            format_user_display(
                "u1",
                "5210e90f48@gmail.com",
                custom_display_names=custom,
                personal_aliases=aliases,
            ),
            "我的小帳（Hang Gor）",
        )
        # Personal alias prepends around masked email when no custom display name
        self.assertEqual(
            format_user_display(
                "u2",
                "98f73230cd@gmail.com",
                custom_display_names=custom,
                personal_aliases=aliases,
            ),
            "神秘賣家（98f73230cd@gmail.com）",
        )
        # Identical personal alias does not duplicate
        self.assertEqual(
            format_user_display(
                "u1",
                "5210e90f48@gmail.com",
                custom_display_names=custom,
                personal_aliases={"u1": "Hang Gor"},
            ),
            "Hang Gor",
        )
        # Special system accounts remain untouched
        self.assertEqual(
            format_user_display(
                "!system",
                "system",
                custom_display_names={"!system": "X"},
                personal_aliases={"!system": "Y"},
            ),
            "⚙️ [系統]",
        )

    async def test_cmd_set_display_name_flows(self):
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.bound_display_names = {}
        bot_inst.blacklisted_user_ids = set()
        orig_bot = bot_mod.bot
        bot_mod.bot = bot_inst
        try:
            sent: list[tuple[str, bool]] = []

            async def _fake_send(content="", *, ephemeral=False, **kwargs):
                sent.append((str(content), bool(ephemeral)))

            inter_unbound = types.SimpleNamespace(
                user=types.SimpleNamespace(id=7701, display_name="Hang Gor", name="hanggor"),
                response=types.SimpleNamespace(send_message=_fake_send),
            )
            await getattr(bot_mod.cmd_set_display_name, 'callback', bot_mod.cmd_set_display_name)(inter_unbound, name="Test", use_discord_name=False)
            self.assertEqual(len(sent), 1)
            self.assertTrue(sent[0][1])
            self.assertIn("尚未綁定", sent[0][0])

            # Bind account and set using Discord display name
            self.store.force_bind_account(7701, "acgn_7701", "5210e90f48@gmail.com", overwrite=True)
            sent.clear()
            await getattr(bot_mod.cmd_set_display_name, 'callback', bot_mod.cmd_set_display_name)(inter_unbound, name="", use_discord_name=True)
            self.assertEqual(bot_inst.bound_display_names.get("acgn_7701"), "Hang Gor")
            self.assertIn("Hang Gor", sent[0][0])

            # Override with explicit custom name
            sent.clear()
            await getattr(bot_mod.cmd_set_display_name, 'callback', bot_mod.cmd_set_display_name)(inter_unbound, name="黑貓社長", use_discord_name=False)
            self.assertEqual(bot_inst.bound_display_names.get("acgn_7701"), "黑貓社長")
            self.assertIn("黑貓社長", sent[0][0])

            # Reject bare URL in explicit name and preserve existing valid name
            sent.clear()
            await getattr(bot_mod.cmd_set_display_name, 'callback', bot_mod.cmd_set_display_name)(inter_unbound, name="https://evil.example", use_discord_name=False)
            self.assertEqual(len(sent), 1)
            self.assertTrue(sent[0][1])
            self.assertIn("不可包含網址", sent[0][0])
            self.assertEqual(bot_inst.bound_display_names.get("acgn_7701"), "黑貓社長")

            # Reject URL inherited via use_discord_name=True
            inter_url_nick = types.SimpleNamespace(
                user=types.SimpleNamespace(id=7701, display_name="優惠 www.evil.example", name="hanggor"),
                response=types.SimpleNamespace(send_message=_fake_send),
            )
            sent.clear()
            await getattr(bot_mod.cmd_set_display_name, 'callback', bot_mod.cmd_set_display_name)(inter_url_nick, name="", use_discord_name=True)
            self.assertEqual(len(sent), 1)
            self.assertTrue(sent[0][1])
            self.assertIn("不可包含網址", sent[0][0])
            self.assertEqual(bot_inst.bound_display_names.get("acgn_7701"), "黑貓社長")

            # Clear back to official name
            sent.clear()
            await getattr(bot_mod.cmd_set_display_name, 'callback', bot_mod.cmd_set_display_name)(inter_unbound, name="", use_discord_name=False)
            self.assertNotIn("acgn_7701", bot_inst.bound_display_names)
            self.assertIn("已清除", sent[0][0])
        finally:
            bot_mod.bot = orig_bot

    async def test_realtime_trade_and_order_notifications_display_name_and_alias_privacy(self):
        bot_inst = bot_mod.ACGNStockBot.__new__(bot_mod.ACGNStockBot)
        bot_inst.store = self.store
        bot_inst.bound_display_names = {}
        bot_inst.blacklisted_user_ids = set()
        bot_inst.fsc_member_ids = set()
        bot_inst.user_roles_map = {}
        bot_inst.company_cache = {"comp_priv": {"companyName": "莉莉安天使"}}
        bot_inst._known_trade_ids = {}
        bot_inst._known_order_ids = {}
        bot_inst._trade_seen_keys = set()
        bot_inst._order_seen_keys = set()
        bot_inst._recent_order_fingerprints = {}
        bot_inst._recent_notify_locks = {}
        bot_inst._notified_keys = {}
        bot_inst._notified_order_keys = {}
        bot_inst._notified_trade_keys = {}
        bot_inst._notified_locks = {}
        bot_inst._channel_locks = {}
        bot_inst.ddp = None
        bot_inst.realtime = types.SimpleNamespace(docs={"orders": {}})
        bot_inst._in_flight_events = set()
        bot_inst._delivery_lock_stripes = [asyncio.Lock() for _ in range(16)]
        bot_inst._user_delivery_locks = {}
        bot_inst._user_delivery_lock_guard = bot_mod.threading.Lock()

        # Bind u_buyer with public custom display name
        self.store.force_bind_account(7801, "u_buyer", "5210e90f48@gmail.com", overwrite=True)
        self.store.set_bound_display_name(7801, "Hang Gor")
        bot_inst.refresh_bound_display_names_sync()

        # User 7801 sets private personal aliases in their own roster
        self.store.set_user_roster_pref(7801, "u_buyer", alias="我的分身")
        self.store.set_user_roster_pref(7801, "u_seller", alias="神秘大戶")

        # Channel 9910: single-recipient (only user 7801)
        self.store.upsert_trade_alert(9910, 7801, "comp_priv", "莉莉安天使", 1)
        self.store.upsert_order_alert(9910, 7801, "comp_priv", "莉莉安天使", "both", [])
        # Channel 9920: shared multi-recipient (users 7801 and 7802)
        self.store.upsert_trade_alert(9920, 7801, "comp_priv", "莉莉安天使", 1)
        self.store.upsert_trade_alert(9920, 7802, "comp_priv", "莉莉安天使", 1)
        self.store.upsert_order_alert(9920, 7801, "comp_priv", "莉莉安天使", "both", [])
        self.store.upsert_order_alert(9920, 7802, "comp_priv", "莉莉安天使", "both", [])

        sent_by_channel: dict[int, list[discord.Embed]] = {9910: [], 9920: []}

        async def _fake_resolve(uids, **kwargs):
            return {"u_buyer": "5210e90f48@gmail.com", "u_seller": "98f73230cd@gmail.com"}

        class _FakeChannel(bot_mod.discord.abc.Messageable):
            def __init__(self, cid: int):
                self.id = cid
            async def _get_channel(self):
                return self
            async def send(self, content=None, *, embed=None, **kwargs):
                if embed is not None:
                    sent_by_channel.setdefault(self.id, []).append(embed)
                return types.SimpleNamespace(id=self.id)

        fake_channels = {9910: _FakeChannel(9910), 9920: _FakeChannel(9920)}
        bot_inst.get_channel = lambda cid: fake_channels.get(int(cid))
        bot_inst._resolve_user_names = _fake_resolve
        async def _fake_user_info(uid, **kwargs):
            mapping = {"u_buyer": "5210e90f48@gmail.com", "u_seller": "98f73230cd@gmail.com"}
            return {"_id": uid, "name": mapping.get(uid, uid), "roles": []}

        bot_inst.api = types.SimpleNamespace(
            get_user_names=_fake_resolve,
            get_user_info_http=_fake_user_info,
        )

        # 1) Trade notification
        ok_tr = await bot_inst._on_realtime_trade_added(
            {
                "_id": "tr_priv_1",
                "companyId": "comp_priv",
                "userId": ["u_buyer", "u_seller"],
                "data": {"price": 198, "amount": 1},
                "createdAt": {"$date": 1765878359000},
            }
        )
        self.assertTrue(ok_tr)

        # 2) Order notification
        ok_ord = await bot_inst._on_realtime_order_added(
            {
                "_id": "ord_priv_1",
                "_source": "orders",
                "companyId": "comp_priv",
                "orderType": "賣出",
                "userId": "u_seller",
                "unitPrice": 198,
                "amount": 75,
                "done": 0,
                "createdAt": {"$date": 1765878360000},
            }
        )
        self.assertTrue(ok_ord)

        # Single-recipient channel 9910 receives BOTH public display name and private personal aliases
        self.assertEqual(len(sent_by_channel[9910]), 2)
        def _field_map(emb):
            out = {}
            for f in emb.fields:
                k = f["name"] if isinstance(f, dict) else f.name
                v = f["value"] if isinstance(f, dict) else f.value
                out[k] = v
            return out

        def _first_val(emb):
            f = emb.fields[0]
            return f["value"] if isinstance(f, dict) else f.value

        trade_priv_fields = _field_map(sent_by_channel[9910][0])
        self.assertEqual(trade_priv_fields["買方"], "我的分身（Hang Gor）")
        self.assertEqual(trade_priv_fields["賣方"], "神秘大戶（98f73230cd@gmail.com）")
        order_priv_val = _first_val(sent_by_channel[9910][1])
        self.assertIn("神秘大戶（98f73230cd@gmail.com）", order_priv_val)

        # Shared multi-recipient channel 9920 receives public display name ONLY, never private personal aliases
        self.assertEqual(len(sent_by_channel[9920]), 2)
        trade_pub_fields = _field_map(sent_by_channel[9920][0])
        self.assertEqual(trade_pub_fields["買方"], "Hang Gor")
        self.assertEqual(trade_pub_fields["賣方"], "98f73230cd@gmail.com")
        self.assertNotIn("我的分身", trade_pub_fields["買方"])
        self.assertNotIn("神秘大戶", trade_pub_fields["賣方"])
        order_pub_val = _first_val(sent_by_channel[9920][1])
        self.assertIn("98f73230cd@gmail.com", order_pub_val)
        self.assertNotIn("神秘大戶", order_pub_val)



class TestSubscriptionsCategoryOrder(unittest.TestCase):
    """確認 /subscriptions 卡片、取消訂閱選單與跨頻道檢視的 9 大分類顯示順序完全一致。"""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(os.path.join(self._tmpdir.name, "order.db"))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_all_four_views_follow_unified_category_order(self) -> None:
        import acgnbot.subscriptions_view as sv_mod

        ch_id = 88001
        uid = 77001

        self.store.upsert_price_alert(ch_id, uid, "c1", "測試公司A", 100, 100)
        self.store.add_target_price_alert(ch_id, uid, "c1", "測試公司A", "lastPrice", "above", 120)
        self.store.upsert_order_alert(ch_id, uid, "c1", "測試公司A", "both")
        self.store.upsert_trade_alert(ch_id, uid, "c1", "測試公司A", 0)
        self.store.upsert_scheduled_sub(ch_id, uid, "c1", "測試公司A", 60)
        self.store.upsert_market_event_alert(ch_id, uid, "price_update", notify_mode="both", lead_minutes=5)
        self.store.upsert_foundation_alert(ch_id, uid)
        self.store.upsert_foundation_invest_alert(ch_id, uid, "f1", "測試新創A")
        self.store.upsert_vip_alert(ch_id, uid, "company", "c1", "測試公司A")

        # 1. 本頻道 /subscriptions 卡片欄位順序
        embed = sv_mod.build_subscriptions_embed(self.store, ch_id)
        field_names = [f["name"] if isinstance(f, dict) else f.name for f in embed.fields]
        self.assertEqual(
            field_names,
            [
                "📈 股價更新通知（1）",
                "🎯 指定價位通知（1）",
                "📋 新買賣單追蹤（1）",
                "🤝 即時成交追蹤（1）",
                "👑 VIP 監察通知（1）",
                "⏰ 定時推播通知（1）",
                "💰 新創投資追蹤（1）",
                "🌱 新創計畫通知（1）",
                "⚡ 系統市場事件（1）",
            ],
        )

        # 2. 本頻道取消訂閱下拉選單順序
        opts = sv_mod.build_unsubscribe_options(self.store, ch_id, uid, category="all")
        opt_prefixes = [o.value.split(":", 1)[0] for o in opts]
        self.assertEqual(
            opt_prefixes,
            ["price", "target", "order", "trade", "vip", "sched", "finvest", "foundation", "mkt"],
        )

        # 3. 跨頻道總覽卡片內各分類行順序
        cross_emb = sv_mod.build_user_cross_channel_embed(
            self.store, uid, channel_labels={ch_id: "TestGuild / #general"}
        )
        self.assertEqual(len(cross_emb.fields), 1)
        first_f = cross_emb.fields[0]
        cross_val = first_f["value"] if isinstance(first_f, dict) else (first_f.value or "")
        cross_lines = cross_val.splitlines()
        cross_prefixes = [ln.split("：", 1)[0] for ln in cross_lines]
        self.assertEqual(
            cross_prefixes,
            [
                "📈 股價",
                "🎯 到價",
                "📋 掛單",
                "🤝 成交",
                "👑 VIP",
                "⏰ 定時",
                "💰 新創投資",
                "🚀 新創計畫即時通知",
                "🏛️ 市場事件",
            ],
        )

        # 4. 跨頻道退訂下拉選單順序
        cross_opts = sv_mod.build_cross_channel_unsubscribe_options(
            self.store, uid, channel_labels={ch_id: "TestGuild / #general"}
        )
        cross_opt_prefixes = [o.value.split(":", 1)[0] for o in cross_opts]
        self.assertEqual(
            cross_opt_prefixes,
            ["price", "target", "order", "trade", "vip", "sched", "finv", "found", "mkt"],
        )

class TestMainAuditP3Fixes(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store = SubscriptionStore(os.path.join(self._tmpdir.name, "p3_audit.db"))

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    async def test_market_window_reminder_reschedule_preserves_new_task_in_registry(self) -> None:
        """P3-1 回歸：舊提醒任務被取消並在 finally 清理時，不得把同 key 的新任務從 _market_window_tasks 移除。"""
        import asyncio
        import time

        bot_inst = bot_mod.ACGNStockBot(store=self.store)
        bot_inst.store = self.store
        bot_inst.is_closed = lambda: False  # type: ignore[method-assign]

        future_begin = int(time.time()) + 3600
        key = ("price_update", 5)

        # 1) 安裝舊任務
        bot_inst._install_market_window_reminder_tasks("price_update", future_begin, future_begin + 600, {5})
        old_task = bot_inst._market_window_tasks.get(key)
        self.assertIsNotNone(old_task)
        await asyncio.sleep(0)  # 讓舊任務進入 sleep

        # 2) 重新安裝同 key 的新任務（會取消舊任務並立刻註冊新任務）
        bot_inst._install_market_window_reminder_tasks("price_update", future_begin + 60, future_begin + 660, {5})
        new_task = bot_inst._market_window_tasks.get(key)
        self.assertIsNotNone(new_task)
        self.assertIsNot(new_task, old_task)

        # 3) 等待舊任務完成取消與 finally 清理
        with self.assertRaises(asyncio.CancelledError):
            await old_task

        # 新任務必須仍留在字典中且仍在執行
        self.assertIs(bot_inst._market_window_tasks.get(key), new_task)
        self.assertFalse(new_task.done())

        # 4) 再次重新排程（傳入 None 清除）應能正常取消新任務
        bot_inst._install_market_window_reminder_tasks("price_update", None, None, set())
        with self.assertRaises(asyncio.CancelledError):
            await new_task
        self.assertNotIn(key, bot_inst._market_window_tasks)

    async def test_force_unbind_compare_and_delete_rejects_stale_confirm_panel(self) -> None:
        """P3-2 回歸：確認面板等待期間若目標使用者改綁其他 ACGN 帳號，必須拒絕刪除新綁定並保留資料。"""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, patch

        # 建立初始綁定 A
        st, _ = self.store.bind_account(777001, "acgn_old", "舊帳號A")
        self.assertEqual(st, "ok")
        old_binding = self.store.get_bound_account(777001)
        self.assertIsNotNone(old_binding)

        # 1) 儲存層驗證：updated_at 不符時拒絕刪除
        res_ts, cur_ts = self.store.unbind_account_if_matches(777001, "acgn_old", old_binding.updated_at - 10.0)
        self.assertEqual(res_ts, "changed")
        self.assertEqual(cur_ts.acgn_user_id, "acgn_old")

        # 建立以舊綁定 A 為快照的確認面板
        target_user = SimpleNamespace(id=777001, display_name="TestMember")
        view = bot_mod.ForceUnbindConfirmView(
            target_user,
            old_binding.acgn_user_id,
            old_binding.acgn_user_name,
            old_binding.updated_at,
        )

        # 2) 等待期間：目標解除舊綁定並改綁新帳號 B
        self.assertTrue(self.store.unbind_account(777001))
        st2, _ = self.store.bind_account(777001, "acgn_new", "新帳號B")
        self.assertEqual(st2, "ok")

        # 3) 管理員按下舊面板「確認強制解綁」-> 必須拒絕刪除，保留 acgn_new
        edited_kwargs: dict[str, object] = {}

        async def _fake_edit(**kwargs):
            edited_kwargs.update(kwargs)

        inter = SimpleNamespace(
            user=SimpleNamespace(id=999),
            response=SimpleNamespace(defer=AsyncMock(), edit_message=_fake_edit, send_message=AsyncMock()),
            edit_original_response=_fake_edit,
        )
        fake_bot = bot_mod.ACGNStockBot(store=self.store)
        fake_bot.store = self.store
        fake_bot.is_bot_owner = AsyncMock(return_value=True)  # type: ignore[method-assign]
        fake_bot.refresh_bound_display_names_sync = lambda: None  # type: ignore[method-assign]

        with patch.object(bot_mod, "bot", fake_bot):
            cb = getattr(view.confirm_btn, 'callback', None)
            if cb is not None:
                await cb(inter)
            else:
                await view.confirm_btn(inter, None)

        still_bound = self.store.get_bound_account(777001)
        self.assertIsNotNone(still_bound)
        self.assertEqual(still_bound.acgn_user_id, "acgn_new")
        self.assertIn("已變更", edited_kwargs["embed"].title)
        self.assertIn("acgn_new", edited_kwargs["embed"].description)

        # 4) 儲存層驗證：完全符合最新快照時可正常刪除
        res_ok, _ = self.store.unbind_account_if_matches(777001, still_bound.acgn_user_id, still_bound.updated_at)
        self.assertEqual(res_ok, "deleted")
        self.assertIsNone(self.store.get_bound_account(777001))
        res_none, _ = self.store.unbind_account_if_matches(777001, still_bound.acgn_user_id, still_bound.updated_at)
        self.assertEqual(res_none, "not_found")

    def test_config_env_int_and_float_fallback_on_malformed_values(self) -> None:
        """健壯性回歸：acgnbot/config.py 的 _env_int / _env_float 遇非法或越界環境變數時應安全回退。"""
        from unittest.mock import patch
        from acgnbot import config as cfg

        with patch.dict(os.environ, {"TEST_INT_BAD": "not_a_num", "TEST_INT_LOW": "1", "TEST_INT_HIGH": "999"}):
            self.assertEqual(cfg._env_int("TEST_INT_BAD", 30, min_value=15), 30)
            self.assertEqual(cfg._env_int("TEST_INT_LOW", 30, min_value=15), 15)
            self.assertEqual(cfg._env_int("TEST_INT_HIGH", 30, min_value=15, max_value=100), 100)
            self.assertEqual(cfg._env_int("TEST_INT_MISSING", 15, min_value=5), 15)

        with patch.dict(
            os.environ,
            {
                "TEST_FLT_BAD": "abc",
                "TEST_FLT_LOW": "0.1",
                "TEST_FLT_HIGH": "9999.0",
                "TEST_FLT_NAN": "nan",
                "TEST_FLT_INF": "inf",
                "TEST_FLT_NINF": "-inf",
            },
        ):
            self.assertEqual(cfg._env_float("TEST_FLT_BAD", 2.0, min_value=0.5), 2.0)
            self.assertEqual(cfg._env_float("TEST_FLT_LOW", 2.0, min_value=0.5), 0.5)
            self.assertEqual(cfg._env_float("TEST_FLT_HIGH", 2.0, min_value=0.5, max_value=300.0), 300.0)
            self.assertEqual(cfg._env_float("TEST_FLT_NAN", 2.0, min_value=0.5, max_value=300.0), 2.0)
            self.assertEqual(cfg._env_float("TEST_FLT_INF", 2.0, min_value=0.5, max_value=300.0), 2.0)
            self.assertEqual(cfg._env_float("TEST_FLT_NINF", 2.0, min_value=0.5, max_value=300.0), 2.0)



class TestMentionHelpEmbed(unittest.TestCase):
    """回歸測試：@Bot 提及使用說明卡片中的所有斜線指令皆真實註冊於 bot.py，且涵蓋最新功能入口。"""

    def test_mention_help_embed_commands_registered_and_up_to_date(self) -> None:
        import ast
        import re
        from pathlib import Path
        from acgnbot.formatting import build_bot_help_embed

        bot_src = Path("bot.py").read_text(encoding="utf-8")
        tree = ast.parse(bot_src)
        registered: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "command":
                        for kw in dec.keywords:
                            if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                                registered.add(kw.value.value)

        emb = build_bot_help_embed()
        chunks = [emb.title or "", emb.description or ""]
        for f in emb.fields:
            chunks.append(f["name"] if isinstance(f, dict) else (f.name or ""))
            chunks.append(f["value"] if isinstance(f, dict) else (f.value or ""))
        footer_text = emb.footer.get("text", "") if isinstance(emb.footer, dict) else (getattr(emb.footer, "text", "") or "")
        chunks.append(footer_text)
        full_text = "\n".join(chunks)

        cmd_re = re.compile(r"`/([a-z][a-z0-9_]*)")
        mentioned = set(cmd_re.findall(full_text))
        self.assertTrue(mentioned)
        missing = sorted(c for c in mentioned if c not in registered)
        self.assertEqual(missing, [], f"@Bot 使用說明卡片包含未註冊指令: {missing}")

        for expected in (
            "/help",
            "/chart",
            "/set_display_name",
            "查看此訊息股價圖表",
            "快速訂閱此訊息標的",
            "查詢 ACGN 玩家檔案",
            "管理此成員本頻道訂閱",
            "跨頻道",
        ):
            self.assertIn(expected, full_text)


class TestP0ReliabilityBatch(unittest.IsolatedAsyncioTestCase):
    """P0 批次修復回歸測試（H-01 ~ H-05）。"""

    async def test_h01_get_company_logs_page_forwards_timeout(self) -> None:
        from unittest import mock
        import json as _json
        import ddp_client as _ddp

        client = _ddp.ACGNStockClient(timeout=12.0)
        captured_open_timeouts: list[float] = []

        class _FakeWS:
            def __init__(self) -> None:
                self._queue: list[str] = [_json.dumps({"msg": "connected", "session": "s1"})]

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb):
                return False

            async def send(self, raw: str) -> None:
                payload = _json.loads(raw)
                if payload.get("msg") == "sub":
                    sub_id = payload["id"]
                    self._queue.append(
                        _json.dumps(
                            {
                                "msg": "added",
                                "collection": "log",
                                "id": "log-1",
                                "fields": {
                                    "companyId": "comp-1",
                                    "logType": "交易紀錄",
                                    "createdAt": {"$date": 1700000000000},
                                },
                            }
                        )
                    )
                    self._queue.append(_json.dumps({"msg": "ready", "subs": [sub_id]}))

            async def recv(self) -> str:
                return self._queue.pop(0)

        def _fake_connect(url: str, *, open_timeout: float = 0.0, **kwargs):
            captured_open_timeouts.append(open_timeout)
            return _FakeWS()

        with mock.patch.object(_ddp.websockets, "connect", side_effect=_fake_connect):
            logs = await client.get_company_logs_page("comp-1", offset=30)

        self.assertEqual(captured_open_timeouts, [10.0])
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["_id"], "log-1")

    def test_h02_persistent_target_alert_stays_counted_and_visible_after_triggered(self) -> None:
        from storage import SubQuotaExceededError, SubscriptionStore

        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "h02.db"))
            uid = 1001
            cid = 2001

            persistent_id = store.add_target_price_alert(
                channel_id=cid,
                user_id=uid,
                company_id="comp-A",
                company_name="Company A",
                price_field="lastPrice",
                direction="gte",
                target_price=100,
                one_shot=False,
                quota_limit=1,
            )
            store.set_target_price_triggered(persistent_id, True)

            counts = store.count_user_subscriptions_by_type(uid)
            self.assertEqual(counts["target"], 1)

            all_subs = store.get_user_all_subscriptions(uid)
            self.assertEqual([a.id for a in all_subs["target"]], [persistent_id])

            with self.assertRaises(SubQuotaExceededError):
                store.add_target_price_alert(
                    channel_id=cid,
                    user_id=uid,
                    company_id="comp-B",
                    company_name="Company B",
                    price_field="lastPrice",
                    direction="lte",
                    target_price=50,
                    one_shot=False,
                    quota_limit=1,
                )

            # 單次觸發（one_shot=True）且已 triggered=1 仍不計入有效額度與清單
            oneshot_id = store.add_target_price_alert(
                channel_id=cid,
                user_id=uid,
                company_id="comp-C",
                company_name="Company C",
                price_field="lastPrice",
                direction="gte",
                target_price=200,
                one_shot=True,
                quota_limit=2,
            )
            store.set_target_price_triggered(oneshot_id, True)
            self.assertEqual(store.count_user_subscriptions_by_type(uid)["target"], 1)
            self.assertEqual([a.id for a in store.get_user_all_subscriptions(uid)["target"]], [persistent_id])

    async def test_h03_get_all_foundations_paginates_and_end_check_finds_page2(self) -> None:
        import time
        from unittest import mock
        import ddp_client as _ddp
        from storage import SubscriptionStore

        client = _ddp.ACGNStockClient(timeout=5.0)
        called_offsets: list[int] = []

        async def _fake_page(keyword: str = "", offset: int = 0, use_cache: bool = True):
            called_offsets.append(offset)
            if offset == 0:
                return [{"_id": f"f{i}", "createdAt": {"$date": 1000 + i}} for i in range(12)]
            if offset == 12:
                return [
                    {"_id": "f11", "createdAt": {"$date": 1011}},  # 重複項應自動去重
                    {"_id": "f12", "createdAt": {"$date": 1012}},
                    {"_id": "f13", "createdAt": {"$date": 1013}},
                ]
            return []

        with mock.patch.object(client, "get_foundation_list", side_effect=_fake_page):
            all_items = await client.get_all_foundations("", use_cache=False)

        self.assertEqual(called_offsets, [0, 12])
        self.assertEqual(len(all_items), 14)
        self.assertEqual({d["_id"] for d in all_items}, {f"f{i}" for i in range(14)})

        # 驗證 _wait_and_check_foundation_result 能透過 get_all_foundations 辨識第 2 頁新創，不誤判失敗
        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "h03.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            sent_messages: list[str] = []

            async def _fake_get_company_detail(fid: str, use_cache: bool = False):
                return None

            all_foundations_calls = 0

            async def _fake_get_all_foundations(keyword: str = "", use_cache: bool = False):
                nonlocal all_foundations_calls
                all_foundations_calls += 1
                return [{"_id": "f-page2", "companyName": "Page2 Inc"}]

            async def _fake_get_foundation_list(keyword: str = "", offset: int = 0, use_cache: bool = False):
                return []

            bot_inst.api = types.SimpleNamespace(
                get_company_detail=_fake_get_company_detail,
                get_all_foundations=_fake_get_all_foundations,
                get_foundation_list=_fake_get_foundation_list,
            )

            async def _fake_send(channel_id: int, *args, **kwargs):
                sent_messages.append(str(args or kwargs))

            rescheduled: list[dict] = []

            def _fake_reschedule(fid_arg: str, doc: dict) -> None:
                rescheduled.append(dict(doc))

            bot_inst._safe_send_channel = _fake_send  # type: ignore[assignment]
            bot_inst.is_closed = lambda: False  # type: ignore[assignment]
            bot_inst._reschedule_foundation_end_check = _fake_reschedule  # type: ignore[assignment]
            now_sec = int(time.time())
            info = {
                "_id": "f-page2",
                "companyName": "Page2 Inc",
                "end_ts": now_sec - 60,
            }

            async def _no_sleep(_sec: float) -> None:
                return None

            with mock.patch("acgnbot.foundation_runtime.asyncio.sleep", side_effect=_no_sleep):
                await bot_inst._wait_and_check_foundation_result("f-page2", info)

            # 仍滯留在第 2 頁新創清單時，outcome 應保持 unknown（重試滿 4 次並排程覆查），不可誤發「創立失敗」通知
            self.assertEqual(all_foundations_calls, 4)
            self.assertEqual(len(rescheduled), 1)
            self.assertEqual(rescheduled[0].get("retry_round"), 1)
            self.assertEqual(sent_messages, [])

    async def test_h04_vip_title_cache_keys_do_not_collide(self) -> None:
        from unittest import mock
        import ddp_client as _ddp

        client = _ddp.ACGNStockClient(timeout=5.0)
        ddp_calls: list[tuple[str, list]] = []

        async def _fake_subscribe(pub_name: str, params: list, cols: set[str], *, timeout=None):
            ddp_calls.append((pub_name, list(params)))
            offset = params[1]
            if offset == 10:
                return {"vips": [{"companyId": "comp-offset10", "level": 2, "score": 200}]}
            if offset == 0:
                return {"vips": [{"companyId": "comp-offset0", "level": 5, "score": 900}]}
            return {"vips": []}

        with mock.patch.object(client, "_ddp_subscribe", side_effect=_fake_subscribe):
            page_at_10 = await client.get_account_vip_titles("u1", offset=10, use_cache=True)
            merged_10 = await client.get_user_vip_titles("u1", max_pages=10, use_cache=True)

        self.assertEqual([r["companyId"] for r in page_at_10], ["comp-offset10"])
        self.assertEqual([r["companyId"] for r in merged_10], ["comp-offset0"])
        self.assertEqual(len(ddp_calls), 2)

    def test_h05_bot_init_with_injected_store_ignores_default_db_path(self) -> None:
        from unittest import mock
        from storage import SubscriptionStore

        with tempfile.TemporaryDirectory() as td:
            default_db = os.path.join(td, "default.db")
            isolated_db = os.path.join(td, "isolated.db")
            default_store = SubscriptionStore(default_db)
            default_store.add_blacklisted_user(999999, reason="prod-only", added_by=1)

            isolated_store = SubscriptionStore(isolated_db)
            with mock.patch.dict(os.environ, {"DB_PATH": default_db}):
                bot_inst = bot_mod.ACGNStockBot(store=isolated_store)

            self.assertIs(bot_inst.store, isolated_store)
            self.assertNotIn(999999, bot_inst.blacklisted_user_ids)



class TestP1ReliabilityBatch(unittest.IsolatedAsyncioTestCase):
    """Phase 2 (P1: M-01 ~ M-05) 安全性、互動逾時、換季一致性與錯誤傳播回歸測試。"""

    async def test_m01_allowed_mentions_whitelist_and_overflow_batching(self) -> None:
        from acgnbot.formatting import _build_push_content, build_allowed_mentions, format_mentions

        # 1. _build_push_content 超過 2000 字元時不得把 <@id> 切成半截
        long_mentions = format_mentions([100000000000000000 + i for i in range(120)])
        embed = bot_mod.discord.Embed(title="🔔 惡意公司 <@999999999999999999>")
        built = _build_push_content(embed, long_mentions)
        self.assertIsNotNone(built)
        assert built is not None
        self.assertLessEqual(len(built), 2000)
        self.assertTrue(built.endswith(">"))

        # 2. _send_channel_notification 強制白名單且超過 80 人分批補發 @通知
        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "m01.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            sent_calls: list[dict[str, object]] = []

            class _FakeChannel(bot_mod.discord.abc.Messageable):
                async def send(self, content=None, **kwargs):
                    sent_calls.append({"content": content, **kwargs})
                    return types.SimpleNamespace(id=len(sent_calls))

            fake_ch = _FakeChannel()
            bot_inst.get_channel = lambda _cid: fake_ch  # type: ignore[method-assign]

            recips = [200000000000000000 + i for i in range(95)]
            msg, status = await bot_inst._send_channel_notification(
                12345,
                content=_build_push_content(embed, format_mentions(recips)),
                embed=embed,
                allowed_mentions=bot_mod.discord.AllowedMentions(users=True),
                recipient_user_ids=recips,
            )
            self.assertEqual(status, "ok")
            self.assertIsNotNone(msg)
            self.assertEqual(len(sent_calls), 2)

            mentioned_ids: set[int] = set()
            for call in sent_calls:
                self.assertLessEqual(len(str(call["content"])), 2000)
                am = call["allowed_mentions"]
                am_users = getattr(am, "users", None)
                if am_users is None:
                    am_users = getattr(am, "kwargs", {}).get("users")
                self.assertIsInstance(am_users, list)
                ids_in_batch = {int(getattr(o, "id", 0)) for o in am_users}
                self.assertNotIn(999999999999999999, ids_in_batch)
                mentioned_ids.update(ids_in_batch)
            self.assertEqual(mentioned_ids, set(recips))

            # build_allowed_mentions 過濾無效與重複 ID
            am_empty = build_allowed_mentions([])
            users_empty = getattr(am_empty, "users", None)
            if users_empty is None:
                users_empty = getattr(am_empty, "kwargs", {}).get("users")
            self.assertEqual(users_empty, [])

    async def test_m02_interactions_defer_before_sync_realtime_watchers(self) -> None:
        from unittest.mock import AsyncMock
        import acgnbot.user_commands as uc_mod

        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "m02.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            events: list[str] = []

            async def _fake_sync():
                events.append("sync")

            bot_inst.sync_realtime_watchers = _fake_sync  # type: ignore[method-assign]
            bot_inst.is_bot_owner = AsyncMock(return_value=False)  # type: ignore[method-assign]

            orig_bot = bot_mod.bot
            bot_mod.bot = bot_inst
            try:
                # 1. QuickSubscribeCompanyView
                view = uc_mod.QuickSubscribeCompanyView(
                    owner_id=501,
                    channel_id=8001,
                    company_id="comp_m02",
                    company_name="測試公司 <@999>",
                )

                async def _defer(**_kw):
                    events.append("defer")

                sent_followup: list[dict] = []

                async def _followup(content=None, **kw):
                    events.append("followup")
                    sent_followup.append({"content": content, **kw})

                inter_q = types.SimpleNamespace(
                    user=types.SimpleNamespace(id=501, mention="<@501>"),
                    channel_id=8001,
                    response=types.SimpleNamespace(defer=_defer, send_message=AsyncMock()),
                    followup=types.SimpleNamespace(send=_followup),
                )
                btn = view.btn_sub_price
                if hasattr(btn, "callback") and callable(btn.callback):
                    await btn.callback(inter_q)
                else:
                    await btn(inter_q, None)
                self.assertEqual(events, ["defer", "sync", "followup"])
                self.assertIn("allowed_mentions", sent_followup[-1])

                # 2. cmd_unsub_foundation
                store.upsert_foundation_alert(8001, 501)
                events.clear()
                await uc_mod.cmd_unsub_foundation(inter_q)
                self.assertEqual(events, ["defer", "sync", "followup"])

                # 3. cmd_unsub_target
                alert_id = store.add_target_price_alert(8001, 501, "comp_m02", "測試公司", "lastPrice", "gte", 100)
                events.clear()
                await uc_mod.cmd_unsub_target(inter_q, alert_id=alert_id)
                self.assertEqual(events, ["defer", "sync", "followup"])
            finally:
                bot_mod.bot = orig_bot

    def test_m03_cleanup_for_new_round_retains_global_vip_and_clears_company_vip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "m03.db"))
            store.upsert_vip_alert(9001, 601, "all_vip")
            store.upsert_vip_alert(9001, 601, "all_holdings")
            store.upsert_vip_alert(9001, 601, "company", "comp_1", "單一公司")
            store.upsert_vip_alert(9002, 602, "all_vip")
            store.upsert_vip_company_snapshot("comp_1", [{"userId": "u1", "score": 100}], None)

            stats = store.cleanup_for_new_round("r1", "r2", "新賽季")
            self.assertEqual(stats["deleted_vip_alerts"], 1)
            remaining = [(s.channel_id, s.user_id, s.scope) for s in store.list_all_vip_alerts()]
            self.assertEqual(
                sorted(remaining),
                [(9001, 601, "all_holdings"), (9001, 601, "all_vip"), (9002, 602, "all_vip")],
            )
            # 頻道 9002 只有跨季保留的 all_vip，不應列入受影響清單
            self.assertIn(9001, stats["affected_channels"])
            self.assertNotIn(9002, stats["affected_channels"])
            self.assertIsNone(store.get_vip_company_snapshot("comp_1"))

    async def test_m04_museum_auto_announcement_and_top3_view_lazy_fetch_wealth(self) -> None:
        from unittest.mock import AsyncMock
        from acgnbot.museum import MuseumTop3View

        rinfo = {"round": "2026Q1", "title": "2026 Q1 賽季"}
        companies = [{"_id": "c1", "companyName": "測試公司", "totalValue": 1000, "lastPrice": 10, "profit": 50, "capital": 500}]
        wealth_payload = {
            "rows": [{"rank": 1, "userId": "u1", "name": "首富玩家", "totalWealth": 999999}],
            "url": "https://example.invalid/2026Q1/seasonalReport/",
        }
        fake_api = types.SimpleNamespace(
            get_museum_round_wealth_rank=AsyncMock(return_value=wealth_payload),
        )

        # MuseumTop3View 以 wealth_data=None 建立時，點擊「玩家財富前 3」應動態補抓一次
        view = MuseumTop3View(rinfo, companies, active_tab="totalValue", user_map={"u1": "首富玩家"}, wealth_data=None, api=fake_api)
        edited: dict[str, object] = {}

        async def _edit_orig(**kw):
            edited.update(kw)

        inter = types.SimpleNamespace(
            client=types.SimpleNamespace(api=fake_api),
            response=types.SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock()),
            edit_original_response=_edit_orig,
        )
        cb = view._make_callback("wealth")
        await cb(inter)
        fake_api.get_museum_round_wealth_rank.assert_awaited_once_with("2026Q1", use_cache=True)
        self.assertEqual(view.wealth_data, wealth_payload)
        self.assertIn("embeds", edited)
        embeds_out = edited["embeds"]
        self.assertTrue(any("首富玩家" in (e.title or "") for e in embeds_out))

    async def test_m05_storyteller_leader_cancel_raises_storyteller_error_for_follower(self) -> None:
        from acgnbot.ai_storyteller import AIStorytellerError, MuseumAIStoryteller

        started = asyncio.Event()
        gate = asyncio.Event()

        async def _slow_post(url, headers, body, timeout):
            started.set()
            await gate.wait()
            return 200, {}, b"{}"

        st = MuseumAIStoryteller(api_key="test-key", http_post=_slow_post)
        payload = {"company_name": "測試角色"}

        leader = asyncio.create_task(st.generate_story(kind="history", subject="測試角色", payload=payload, user_id=1))
        await asyncio.wait_for(started.wait(), timeout=2.0)
        follower = asyncio.create_task(st.generate_story(kind="history", subject="測試角色", payload=payload, user_id=2))
        await asyncio.sleep(0)

        leader.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await leader

        with self.assertRaises(AIStorytellerError) as ctx:
            await follower
        self.assertIn("已中斷", str(ctx.exception))




class TestP2PolishBatch(unittest.IsolatedAsyncioTestCase):
    """Phase 3 (P2: L-01 ~ L-06) 體驗與維運優化回歸測試。"""

    def test_l01_force_bind_overwrite_same_pair_preserves_display_name(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "l01.db"))
            self.assertEqual(store.bind_account(1001, "acgn_same", "原名")[0], "ok")
            store.set_bound_display_name(1001, "我的帥氣別名")

            status, replaced = store.force_bind_account(1001, "acgn_same", "更新後名稱", overwrite=True)
            self.assertEqual(status, "already_bound_same")
            self.assertEqual(len(replaced), 1)
            bound = store.get_bound_account(1001)
            self.assertIsNotNone(bound)
            assert bound is not None
            self.assertEqual(bound.display_name, "我的帥氣別名")
            self.assertEqual(bound.acgn_user_name, "更新後名稱")

    def test_l02_upsert_company_in_catalog_preserves_picture_small(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "l02.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            bot_inst._upsert_company_in_catalog(
                {
                    "_id": "comp_l02",
                    "companyName": "縮圖公司",
                    "lastPrice": 100,
                    "listPrice": 100,
                    "totalValue": 5000,
                    "tags": ["原創"],
                    "pictureSmall": "https://cdn.example.invalid/small.png",
                }
            )
            matched = [c for c in bot_inst.company_catalog if c.get("_id") == "comp_l02"]
            self.assertEqual(len(matched), 1)
            self.assertEqual(matched[0].get("pictureSmall"), "https://cdn.example.invalid/small.png")

    def test_l03_museum_directors_embed_extracts_relative_picture_url(self) -> None:
        from acgnbot.museum import build_museum_company_directors_embed

        rinfo = {"round": "2026Q1", "title": "2026 Q1"}
        company = {
            "_id": "c_rel",
            "companyName": "相對路徑縮圖公司",
            "pictureSmall": "//img.example.invalid/thumb.png",
            "totalRelease": 100,
        }
        embed, total_pages = build_museum_company_directors_embed(rinfo, company, [{"userId": "u1", "stocks": 100}])
        self.assertEqual(total_pages, 1)
        thumb_val = getattr(embed, "thumbnail_url", None) or getattr(getattr(embed, "thumbnail", None), "url", None)
        self.assertEqual(thumb_val, "https://img.example.invalid/thumb.png")

    async def test_l04_on_message_ignores_reply_mention_without_explicit_bot_tag(self) -> None:
        from unittest.mock import AsyncMock

        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "l04.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            bot_user = types.SimpleNamespace(id=987654321, name="ACGNBot", display_name="ACGNBot", display_avatar=None)
            if hasattr(type(bot_inst), "user") and isinstance(getattr(type(bot_inst), "user"), property):
                bot_inst._connection = types.SimpleNamespace(user=bot_user)
            else:
                bot_inst.user = bot_user
            bot_inst.is_bot_owner = AsyncMock(return_value=False)  # type: ignore[method-assign]

            # 1. Reply Bot 推播但內容不含 <@bot_id> -> 不應觸發 /help 說明卡
            reply_msg = types.SimpleNamespace(
                author=types.SimpleNamespace(id=111, bot=False),
                channel=types.SimpleNamespace(),
                mentions=[bot_user],
                reference=types.SimpleNamespace(message_id=555),
                content="哇這檔漲好多",
                reply=AsyncMock(),
            )
            await bot_inst.on_message(reply_msg)
            reply_msg.reply.assert_not_awaited()

            # 2. Reply 且內容明確標記 <@bot_id> -> 正常觸發說明卡
            explicit_reply_msg = types.SimpleNamespace(
                author=types.SimpleNamespace(id=222, bot=False),
                channel=types.SimpleNamespace(),
                mentions=[bot_user],
                reference=types.SimpleNamespace(message_id=555),
                content=f"<@{bot_user.id}> 怎麼用",
                reply=AsyncMock(),
            )
            await bot_inst.on_message(explicit_reply_msg)
            explicit_reply_msg.reply.assert_awaited_once()

    async def test_l05_vip_plan_refetches_seasons_when_cached_season_expired(self) -> None:
        import time
        from unittest.mock import AsyncMock
        from acgnbot.vip import _ensure_fresh_seasons

        expired_ms = int((time.time() - 60) * 1000)
        future_ms = int((time.time() + 86400) * 1000)
        old_seasons = [{"_id": "season_old", "endDate": {"$date": expired_ms}}]
        new_seasons = [{"_id": "season_new", "endDate": {"$date": future_ms}}]

        fake_api = types.SimpleNamespace(
            get_recent_seasons=AsyncMock(return_value=new_seasons),
        )
        res = await _ensure_fresh_seasons(fake_api, old_seasons)
        fake_api.get_recent_seasons.assert_awaited_once_with(use_cache=False)
        self.assertEqual(res[0]["_id"], "season_new")

        # 尚未過期時不應重抓
        fake_api.get_recent_seasons.reset_mock()
        res2 = await _ensure_fresh_seasons(fake_api, new_seasons)
        fake_api.get_recent_seasons.assert_not_awaited()
        self.assertEqual(res2[0]["_id"], "season_new")

    def test_l06_gitignore_ci_and_charts_font_manager_log_level(self) -> None:
        import logging
        from pathlib import Path
        from acgnbot import charts as charts_mod

        repo_root = Path(__file__).resolve().parent.parent
        gitignore = (repo_root / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("!.env_example", gitignore)
        self.assertNotIn("!.env.example", gitignore)

        ci_yml = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        self.assertIn('"3.14"', ci_yml)

        charts_mod._FONT_CONFIGURED = False
        charts_mod._configure_cjk_font()
        self.assertEqual(logging.getLogger("matplotlib.font_manager").level, logging.ERROR)

    async def test_followup_foundation_autocomplete_merges_page2_when_12_realtime(self) -> None:
        from unittest.mock import AsyncMock
        import acgnbot.foundations as f_mod

        rt_docs = {
            f"f_{i:02d}": {"_id": f"f_{i:02d}", "companyName": f"新創{i:02d}", "invest": []}
            for i in range(12)
        }
        all_docs = list(rt_docs.values()) + [
            {"_id": "f_13", "companyName": "第十三家隱藏新創", "invest": [{"userId": "u1", "amount": 5000}]}
        ]
        fake_bot = types.SimpleNamespace(
            is_blacklisted=lambda _uid: False,
            realtime=types.SimpleNamespace(docs={"foundations": rt_docs}),
            api=types.SimpleNamespace(get_all_foundations=AsyncMock(return_value=all_docs)),
        )
        orig_bot = f_mod.bot
        f_mod.bot = fake_bot  # type: ignore[assignment]
        try:
            inter = types.SimpleNamespace(user=types.SimpleNamespace(id=101))
            choices = await f_mod.foundation_autocomplete(inter, "第十三家")
            self.assertEqual([c.value for c in choices], ["f_13"])
            fake_bot.api.get_all_foundations.assert_awaited_once_with(keyword="", use_cache=True)
        finally:
            f_mod.bot = orig_bot


class TestPostDeployAuditFollowup(unittest.IsolatedAsyncioTestCase):
    """部署後複審（P2 autocomplete 空快取逾時 + P3 雙解綁 defer + P3 防 ABA 綁定世代安全回收）回歸測試。"""

    async def test_foundation_autocomplete_times_out_when_realtime_empty_and_api_hangs(self) -> None:
        import time
        import acgnbot.foundations as f_mod

        gate = asyncio.Event()

        async def _hanging_get_all_foundations(keyword: str = "", use_cache: bool = True):
            await gate.wait()
            return [{"_id": "f_never", "companyName": "永不回傳新創", "invest": []}]

        fake_bot = types.SimpleNamespace(
            is_blacklisted=lambda _uid: False,
            realtime=types.SimpleNamespace(docs={"foundations": {}}),
            api=types.SimpleNamespace(get_all_foundations=_hanging_get_all_foundations),
        )
        orig_bot = f_mod.bot
        f_mod.bot = fake_bot  # type: ignore[assignment]
        try:
            inter = types.SimpleNamespace(user=types.SimpleNamespace(id=101))
            t0 = time.monotonic()
            choices = await f_mod.foundation_autocomplete(inter, "")
            elapsed = time.monotonic() - t0
            self.assertEqual(choices, [])
            self.assertLess(elapsed, 2.5, "空即時快取且 API 卡住時須於 1.5s 逾時內快速返回，不得超過 Discord 3s 上限")
        finally:
            gate.set()
            f_mod.bot = orig_bot

    async def test_cmd_unbind_defers_ephemeral_before_lock_and_db_work(self) -> None:
        import acgnbot.user_commands as uc_mod

        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "unbind_defer.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            self.assertEqual(store.bind_account(701, "acgn_701", "玩家701")[0], "ok")

            order: list[str] = []
            orig_get_lock = bot_inst.get_bind_user_lock

            def _tracked_get_lock(uid: int):
                order.append("lock")
                return orig_get_lock(uid)

            bot_inst.get_bind_user_lock = _tracked_get_lock  # type: ignore[method-assign]

            async def _defer(*, ephemeral: bool = False, **_kw):
                order.append(f"defer:{ephemeral}")

            replies: list[tuple[tuple, dict]] = []

            async def _followup_send(*args, **kwargs):
                order.append("followup")
                replies.append((args, kwargs))

            inter = types.SimpleNamespace(
                user=types.SimpleNamespace(id=701),
                response=types.SimpleNamespace(defer=_defer),
                followup=types.SimpleNamespace(send=_followup_send),
            )
            orig_bot = bot_mod.bot
            bot_mod.bot = bot_inst
            try:
                await uc_mod.cmd_unbind(inter)
                self.assertEqual(order, ["defer:True", "lock", "followup"])
                self.assertIn("已解除", replies[0][0][0])
                self.assertTrue(replies[0][1].get("ephemeral"))

                # 未綁定狀態亦走 defer -> followup
                order.clear()
                replies.clear()
                await uc_mod.cmd_unbind(inter)
                self.assertEqual(order, ["defer:True", "lock", "followup"])
                self.assertIn("尚未綁定", replies[0][0][0])
            finally:
                bot_mod.bot = orig_bot

    async def test_force_unbind_confirm_btn_defers_before_lock_and_edits_original(self) -> None:
        from unittest.mock import AsyncMock
        import acgnbot.admin_commands as admin_mod

        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "fu_confirm_defer.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            bot_inst.is_bot_owner = AsyncMock(return_value=True)  # type: ignore[method-assign]
            self.assertEqual(store.bind_account(801, "acgn_801", "玩家801")[0], "ok")
            bound = store.get_bound_account(801)
            assert bound is not None

            order: list[str] = []
            orig_get_lock = bot_inst.get_bind_user_lock

            def _tracked_get_lock(uid: int):
                order.append("lock")
                return orig_get_lock(uid)

            bot_inst.get_bind_user_lock = _tracked_get_lock  # type: ignore[method-assign]

            view = admin_mod.ForceUnbindConfirmView(
                target=types.SimpleNamespace(id=801, display_name="Target801"),
                acgn_user_id=bound.acgn_user_id,
                acgn_user_name=bound.acgn_user_name,
                expected_updated_at=bound.updated_at,
            )

            async def _defer(**_kw):
                order.append("defer")

            edited: list[dict] = []

            async def _edit_orig(**kwargs):
                order.append("edit_original")
                edited.append(kwargs)

            inter = types.SimpleNamespace(
                user=types.SimpleNamespace(id=999999),
                response=types.SimpleNamespace(defer=_defer, send_message=AsyncMock()),
                edit_original_response=_edit_orig,
            )
            orig_bot = bot_mod.bot
            bot_mod.bot = bot_inst
            try:
                cb = getattr(view.confirm_btn, "callback", None)
                if cb is not None:
                    await cb(inter)
                else:
                    await view.confirm_btn(inter, None)
                self.assertEqual(order, ["defer", "lock", "edit_original"])
                self.assertIsNone(store.get_bound_account(801))
                self.assertIn("已強制解除", edited[0]["embed"].title)
            finally:
                bot_mod.bot = orig_bot

    async def test_bind_state_generations_prune_idle_and_protect_active_inflight_and_pending(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "gen_prune.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)
            bot_inst.BIND_GENERATION_MAX_ENTRIES = 20
            bot_inst.BIND_GENERATION_TTL_SEC = 120.0

            # 1. 建立三個具不同狀態的項目：閒置（idle）、進行中 /bind 引用（inflight）、有效待驗證碼（pending）
            bot_inst.invalidate_pending_bind(1001)  # idle
            bot_inst.bump_acgn_bind_state_generation("acgn_idle")

            bot_inst.invalidate_pending_bind(1002)  # inflight ref
            bot_inst.bump_acgn_bind_state_generation("acgn_inflight")
            bot_inst.acquire_bind_inflight_ref(discord_user_id=1002, acgn_user_id="acgn_inflight")

            bot_inst.invalidate_pending_bind(1003)  # pending_binds ref
            bot_inst.bump_acgn_bind_state_generation("acgn_pending")
            wall_base = time.time()
            bot_inst._pending_binds[1003] = {
                "acgn_user_id": "acgn_pending",
                "code": "ACGN-TEST99",
                "expires_at": wall_base + 600.0,
                "acgn_generation": 1,
                "db_acgn_generation": 0,
            }

            bot_inst.invalidate_pending_bind(1004)  # locked _bind_user_locks
            lock_1004 = bot_inst.get_bind_user_lock(1004)

            base_mono = bot_inst._bind_state_gen_ts[1001]
            async with lock_1004:
                # 超過 TTL 後執行清理：僅閒置項目被淘汰，三種受保護項目必須完整保留原代次（零 ABA 風險）
                pruned_d, pruned_a = bot_inst.prune_bind_state_generations(
                    now_mono=base_mono + 300.0,
                    now_wall=wall_base + 100.0,
                )
                self.assertEqual((pruned_d, pruned_a), (1, 1))
                self.assertNotIn(1001, bot_inst._bind_state_generations)
                self.assertNotIn("acgn_idle", bot_inst._acgn_bind_state_generations)
                self.assertEqual(bot_inst.get_bind_state_generation(1002), 1)
                self.assertEqual(bot_inst.get_acgn_bind_state_generation("acgn_inflight"), 1)
                self.assertEqual(bot_inst.get_bind_state_generation(1003), 1)
                self.assertEqual(bot_inst.get_acgn_bind_state_generation("acgn_pending"), 1)
                self.assertEqual(bot_inst.get_bind_state_generation(1004), 1)

            # 釋放 inflight 引用後再過 TTL，該組即可安全回收且引用計數字典不殘留空鍵
            bot_inst.release_bind_inflight_ref(discord_user_id=1002, acgn_user_ids=("acgn_inflight",))
            self.assertNotIn(1002, bot_inst._active_bind_discord_refs)
            self.assertNotIn("acgn_inflight", bot_inst._active_bind_acgn_refs)

            # 2. 容量上限保護：湧入超過 MAX_ENTRIES 筆閒置紀錄時，立即按時間淘汰最舊未受保護項目，且仍不誤刪受保護項目
            for idx in range(30):
                bot_inst.invalidate_pending_bind(2000 + idx)
                bot_inst.bump_acgn_bind_state_generation(f"acgn_burst_{idx}")
            self.assertLessEqual(len(bot_inst._bind_state_generations), 20)

            self.assertLessEqual(len(bot_inst._acgn_bind_state_generations), 20)
            self.assertIn(1003, bot_inst._bind_state_generations)
            self.assertIn("acgn_pending", bot_inst._acgn_bind_state_generations)

            # 3. 待驗證碼過期且超過保留期後，連同陳舊 _pending_binds 與對應世代一併回收
            bot_inst.prune_bind_state_generations(
                now_mono=time.monotonic() + 500.0,
                now_wall=wall_base + 600.0 + 300.0,
            )
            self.assertNotIn(1003, bot_inst._pending_binds)
            self.assertNotIn(1003, bot_inst._bind_state_generations)
            self.assertNotIn("acgn_pending", bot_inst._acgn_bind_state_generations)


    async def test_get_bind_user_lock_does_not_evict_lock_with_queued_waiters(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = SubscriptionStore(os.path.join(td, "lock_waiter.db"))
            bot_inst = bot_mod.ACGNStockBot(store=store)

            target_uid = 424242
            target_lock = bot_inst.get_bind_user_lock(target_uid)
            await target_lock.acquire()

            # 直接填入 1,005 把閒置鎖，確保觸發回收前鎖字典明確超過 1,000 門檻
            for idx in range(1005):
                idle_uid = 900000 + idx
                bot_inst._bind_user_locks[idle_uid] = bot_mod._ManagedBindUserLock(
                    idle_uid, bot_inst._bind_user_lock_refs
                )
            self.assertGreater(len(bot_inst._bind_user_locks), 1000)

            waiter_entered = asyncio.Event()
            waiter_release = asyncio.Event()

            async def _waiter() -> None:
                async with bot_inst.get_bind_user_lock(target_uid):
                    waiter_entered.set()
                    await waiter_release.wait()

            waiter_task = asyncio.create_task(_waiter())
            await asyncio.sleep(0)
            try:
                self.assertTrue(bot_inst._bind_lock_in_use(target_uid, target_lock))
                # 模擬鎖剛釋放但 waiter 尚未被喚醒的極端交錯視窗（locked() 為 False，但顯式引用計數 > 0）
                target_lock.release()
                self.assertFalse(target_lock.locked())
                self.assertTrue(bot_inst._bind_lock_in_use(target_uid, target_lock))
                self.assertGreater(len(bot_inst._bind_user_locks), 1000)

                # 確實進入回收分支：閒置鎖必須被清理，但尚有 waiter 的 target_lock 必須保留
                bot_inst.get_bind_user_lock(9999999)
                self.assertLess(len(bot_inst._bind_user_locks), 1000)
                self.assertIs(bot_inst.get_bind_user_lock(target_uid), target_lock)
            finally:
                waiter_release.set()
                await waiter_task
            self.assertNotIn(target_uid, bot_inst._bind_user_lock_refs)

    def test_bind_inflight_helpers_do_not_swallow_internal_attribute_error(self) -> None:
        from acgnbot.bind_view import _acquire_bind_inflight, _release_bind_inflight

        # 輕量 mock 無該方法時應安全略過
        minimal_mock = types.SimpleNamespace()
        _acquire_bind_inflight(minimal_mock, discord_user_id=1)  # type: ignore[arg-type]
        _release_bind_inflight(minimal_mock, discord_user_id=1)  # type: ignore[arg-type]

        # 方法存在但執行內部拋出 AttributeError 時，不得靜默吞掉
        def _boom(**_kw):
            raise AttributeError("internal bug")

        broken_mock = types.SimpleNamespace(
            acquire_bind_inflight_ref=_boom,
            release_bind_inflight_ref=_boom,
        )
        with self.assertRaises(AttributeError):
            _acquire_bind_inflight(broken_mock, discord_user_id=1)  # type: ignore[arg-type]
        with self.assertRaises(AttributeError):
            _release_bind_inflight(broken_mock, discord_user_id=1)  # type: ignore[arg-type]



    async def test_realtime_order_cancelled_dispatch_filter_and_catchup(self) -> None:
        import time
        from unittest.mock import AsyncMock
        from ddp_client import DDPRealtimeWatcher

        # 1. 驗證 DDPRealtimeWatcher 只將「取消下單」派發至 on_order_cancelled，略過「系統撤單」
        captured: list[dict] = []

        async def _cb(doc: dict) -> None:
            captured.append(doc)

        watcher = DDPRealtimeWatcher(on_order_cancelled=_cb)
        watcher._ready_keys.add("log:compC")
        await watcher._handle_message(
            {
                "msg": "added",
                "collection": "log",
                "id": "log_sys_1",
                "fields": {
                    "companyId": "compC",
                    "logType": "系統撤單",
                    "userId": ["u_sys"],
                    "data": {"orderType": "購入", "price": 100, "amount": 5},
                },
            }
        )
        await watcher._handle_message(
            {
                "msg": "added",
                "collection": "log",
                "id": "log_cancel_1",
                "fields": {
                    "companyId": "compC",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "購入", "price": 500, "amount": 12},
                },
            }
        )
        await watcher._callback_queue.join()
        await watcher.stop()
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["_id"], "log_cancel_1")

        # 2. 驗證 _on_realtime_order_cancelled 僅通知 watch_cancel=True 且方向符合的訂閱者
        with tempfile.TemporaryDirectory() as tmpdir:
            store = SubscriptionStore(Path(tmpdir) / "cancel_rt.db")
            store.upsert_order_alert(7100, 11, "compC", "測試撤單股", watch_type="buy", watch_cancel=True)
            store.upsert_order_alert(7100, 22, "compC", "測試撤單股", watch_type="sell", watch_cancel=True)
            store.upsert_order_alert(7100, 33, "compC", "測試撤單股", watch_type="both", watch_cancel=False)

            bot_inst = bot_mod.ACGNStockBot(store=store)
            bot_inst.api = types.SimpleNamespace(
                get_user_info_http=AsyncMock(return_value={"name": "撤單測試員"})
            )
            delivered: list[dict] = []

            async def _fake_deliver(event_key, ch_id, **kwargs):
                delivered.append({"event_key": event_key, "ch_id": ch_id, **kwargs})
                return (types.SimpleNamespace(id=1), "ok")

            bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[assignment]
            now_ms = int(time.time() * 1000)
            ok = await bot_inst._on_realtime_order_cancelled(
                {
                    "_id": "log_cancel_1",
                    "companyId": "compC",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "購入", "price": 500, "amount": 12},
                    "createdAt": {"$date": now_ms},
                }
            )
            self.assertTrue(ok)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["event_key"], "cancel:compC:buy:log_cancel_1")
            self.assertEqual(delivered[0]["recipient_user_ids"], [11])
            emb = delivered[0]["embed"]
            self.assertIn("即時撤單通知", emb.title)
            f0 = emb.fields[0]
            f0_name = f0["name"] if isinstance(f0, dict) else f0.name
            f0_val = f0["value"] if isinstance(f0, dict) else f0.value
            self.assertEqual(f0_name, "撤銷買單")
            self.assertIn("$500", f0_val)
            self.assertIn("12", f0_val)

            # 3. 驗證 _on_realtime_log_ready 補發斷線期間遺漏的取消下單紀錄（且命中本地 SQLite 名冊快取不重複打 HTTP）
            delivered.clear()
            await bot_inst._on_realtime_log_ready(
                "compC",
                [
                    {
                        "_id": "log_cancel_catchup",
                        "companyId": "compC",
                        "logType": "取消下單",
                        "userId": ["u_player"],
                        "data": {"orderType": "賣出", "price": 620, "amount": 8},
                        "createdAt": {"$date": now_ms + 1_000},
                    }
                ],
            )
            self.assertEqual(bot_inst.api.get_user_info_http.await_count, 1)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["event_key"], "cancel:compC:sell:log_cancel_catchup")
            self.assertEqual(delivered[0]["recipient_user_ids"], [22])
            emb_c = delivered[0]["embed"]
            fc0 = emb_c.fields[0]
            fc0_name = fc0["name"] if isinstance(fc0, dict) else fc0.name
            self.assertIn("補發撤單", emb_c.title)
            self.assertEqual(fc0_name, "撤銷賣單")

            # 4. 驗證遠端 get_user_info_http 拋出例外時，即時撤單通知仍會降級以 UID 正常送達（不丟單）
            store.upsert_order_alert(7100, 44, "compC", "測試撤單股", watch_type="both", watch_cancel=True)
            bot_inst.api.get_user_info_http = AsyncMock(side_effect=RuntimeError("upstream 502"))
            delivered.clear()
            ok_fallback = await bot_inst._on_realtime_order_cancelled(
                {
                    "_id": "log_cancel_http_fail",
                    "companyId": "compC",
                    "logType": "取消下單",
                    "userId": ["u_uncached_player"],
                    "data": {"orderType": "購入", "price": 700, "amount": 3},
                    "createdAt": {"$date": now_ms + 2_000},
                }
            )
            self.assertTrue(ok_fallback)
            self.assertEqual(len(delivered), 1)
            self.assertEqual(delivered[0]["event_key"], "cancel:compC:buy:log_cancel_http_fail")
            self.assertEqual(sorted(delivered[0]["recipient_user_ids"]), [11, 44])

            # 5. 驗證未知方向撤單（orderType=""）不會繞過 order_sub_starts 的 buy/sell 起始水位
            start_cutoff_ms = now_ms + 10_000
            bot_inst._record_subscriber_start_watermarks(
                "compC",
                "order",
                {(7100, 44): {"buy": start_cutoff_ms, "sell": start_cutoff_ms}},
                start_cutoff_ms,
            )
            delivered.clear()
            await bot_inst._on_realtime_order_cancelled(
                {
                    "_id": "log_cancel_unknown_side_old",
                    "companyId": "compC",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "", "price": 510, "amount": 2},
                    "createdAt": {"$date": start_cutoff_ms - 500},
                }
            )
            self.assertEqual(delivered, [])

            # 6. 驗證 _on_realtime_log_ready 補發期間若較晚的新單先成功、較早的撤單發送前異常失敗，
            #    不得提前推進 last_order_ms，確保下次重連可補回該筆撤單且不重複發送已送達的新單
            t_base = start_cutoff_ms + 5_000
            bot_inst._record_log_watermark("compAtomic", "order", created_ms=t_base)
            store.upsert_order_alert(7200, 55, "compAtomic", "原子水位股", watch_type="both", watch_cancel=True)

            fail_cancel_once = True
            orig_cancel_handler = bot_inst._on_realtime_order_cancelled

            async def _flaky_cancel(cancel_doc: dict) -> bool:
                nonlocal fail_cancel_once
                if fail_cancel_once and cancel_doc.get("_id") == "log_atomic_cancel_t10":
                    fail_cancel_once = False
                    return False
                return await orig_cancel_handler(cancel_doc)

            bot_inst._on_realtime_order_cancelled = _flaky_cancel  # type: ignore[method-assign]
            catchup_batch = [
                {
                    "_id": "log_atomic_cancel_t10",
                    "companyId": "compAtomic",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "購入", "price": 300, "amount": 5},
                    "createdAt": {"$date": t_base + 10_000},
                },
                {
                    "_id": "log_atomic_order_t20",
                    "companyId": "compAtomic",
                    "logType": "購買下單",
                    "userId": ["u_player"],
                    "data": {"price": 310, "amount": 6},
                    "createdAt": {"$date": t_base + 20_000},
                },
            ]
            delivered.clear()
            await bot_inst._on_realtime_log_ready("compAtomic", catchup_batch)
            # 第一次重連：T+20s 新單已送達，T+10s 撤單失敗，last_order_ms 必須保留在 t_base
            self.assertEqual([d["event_key"] for d in delivered], ["order:compAtomic:log:log_atomic_order_t20"])
            wm_mid = bot_inst._load_log_watermarks().get("compAtomic") or {}
            self.assertEqual(int(wm_mid.get("last_order_ms") or 0), t_base)

            # 第二次重連：應補回 T+10s 撤單，且不重複送出 T+20s 新單，完成後推進 last_order_ms
            delivered.clear()
            await bot_inst._on_realtime_log_ready("compAtomic", catchup_batch)
            self.assertEqual([d["event_key"] for d in delivered], ["cancel:compAtomic:buy:log_atomic_cancel_t10"])
            wm_done = bot_inst._load_log_watermarks().get("compAtomic") or {}
            self.assertGreaterEqual(int(wm_done.get("last_order_ms") or 0), t_base + 20_000)

            # 7. 回歸驗證：買單撤銷暫時發送失敗進入 pending 後，使用者改為僅追蹤賣單（watch_cancel 仍為 True），
            #    不論透過 upsert_order_alert 即時修剪或背景 _retry_pending_deliveries 複查，皆不得誤發舊買單撤銷通知
            bot_inst._on_realtime_order_cancelled = orig_cancel_handler  # type: ignore[method-assign]
            bot_inst._deliver_to_channel = bot_mod.ACGNStockBot._deliver_to_channel.__get__(bot_inst, bot_mod.ACGNStockBot)  # type: ignore[assignment]
            sent_notifications: list[tuple[int, str, str]] = []
            fail_send = True

            async def _fake_send_ch(channel_id: int, *, content=None, embed=None, **kwargs):
                if fail_send:
                    return (None, "transient")
                sent_notifications.append((channel_id, str(content or ""), str(getattr(embed, "title", ""))))
                return (types.SimpleNamespace(id=99), "ok")

            bot_inst._send_channel_notification = _fake_send_ch  # type: ignore[method-assign]
            store.upsert_order_alert(7300, 66, "compDir", "方向切換股", watch_type="buy", watch_cancel=True)
            ok_transient = await bot_inst._on_realtime_order_cancelled(
                {
                    "_id": "log_dir_pending_buy",
                    "companyId": "compDir",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "購入", "price": 400, "amount": 10},
                    "createdAt": {"$date": t_base + 30_000},
                }
            )
            self.assertFalse(ok_transient)
            self.assertTrue(store.has_pending_delivery("cancel:compDir:buy:log_dir_pending_buy"))

            # 7a. 直接修改 SQLite 模擬競態下尚有殘留 pending，驗證 _retry_pending_deliveries 發送前依方向複查會攔截並刪除舊買單 pending
            with store._connect() as conn:
                conn.execute(
                    "UPDATE order_alerts SET watch_type = 'sell' WHERE channel_id = ? AND user_id = ? AND company_id = ?",
                    (7300, 66, "compDir"),
                )
                conn.execute(
                    "UPDATE notification_deliveries SET next_retry_at = 0 WHERE event_key = ?",
                    ("cancel:compDir:buy:log_dir_pending_buy",),
                )
            fail_send = False
            await bot_inst._retry_pending_deliveries()
            self.assertEqual(sent_notifications, [])
            self.assertFalse(store.has_pending_delivery("cancel:compDir:buy:log_dir_pending_buy"))

            # 7b. 驗證正常透過 upsert_order_alert 由 sell 切回 buy 時，也會在寫入當下直接修剪舊 sell pending
            fail_send = True
            await bot_inst._on_realtime_order_cancelled(
                {
                    "_id": "log_dir_pending_sell",
                    "companyId": "compDir",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "賣出", "price": 420, "amount": 7},
                    "createdAt": {"$date": t_base + 31_000},
                }
            )
            self.assertTrue(store.has_pending_delivery("cancel:compDir:sell:log_dir_pending_sell"))
            store.upsert_order_alert(7300, 66, "compDir", "方向切換股", watch_type="buy", watch_cancel=True)
            self.assertFalse(store.has_pending_delivery("cancel:compDir:sell:log_dir_pending_sell"))

            # 8. 回歸驗證：離線期間累積大量相反方向撤單（超過 8 筆上限）時，僅追蹤買單者不得收到賣單超額摘要，且不會遺漏少量買單撤單
            bot_inst._deliver_to_channel = _fake_deliver  # type: ignore[assignment]
            t_ovf_base = t_base + 40_000
            bot_inst._record_log_watermark("compOnlyBuy", "order", created_ms=t_ovf_base)
            store.upsert_order_alert(7401, 77, "compOnlyBuy", "純買單撤單股", watch_type="buy", watch_cancel=True)
            only_sell_cancels = [
                {
                    "_id": f"log_opp_sell_{idx}",
                    "companyId": "compOnlyBuy",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "賣出", "price": 500 + idx, "amount": 1},
                    "createdAt": {"$date": t_ovf_base + (idx + 1) * 1_000},
                }
                for idx in range(12)
            ]
            delivered.clear()
            await bot_inst._on_realtime_log_ready("compOnlyBuy", only_sell_cancels)
            self.assertEqual(delivered, [])

            # 同公司同時有僅追買單（ch 7402）與僅追賣單（ch 7403）訂閱者，且發生 2 筆較舊買單撤單 + 12 筆賣單撤單：
            # ch 7402 只應收到 2 筆買單撤單（無超額摘要）；ch 7403 應收到最新 8 筆賣單撤單 + 1 張賣單撤單超額摘要
            bot_inst._record_log_watermark("compMixedSide", "order", created_ms=t_ovf_base)
            store.upsert_order_alert(7402, 88, "compMixedSide", "雙向分流股", watch_type="buy", watch_cancel=True)
            store.upsert_order_alert(7403, 99, "compMixedSide", "雙向分流股", watch_type="sell", watch_cancel=True)
            mixed_cancels = [
                {
                    "_id": f"log_mix_buy_{idx}",
                    "companyId": "compMixedSide",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "購入", "price": 450 + idx, "amount": 2},
                    "createdAt": {"$date": t_ovf_base + (idx + 1) * 500},
                }
                for idx in range(2)
            ] + [
                {
                    "_id": f"log_mix_sell_{idx}",
                    "companyId": "compMixedSide",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "賣出", "price": 550 + idx, "amount": 3},
                    "createdAt": {"$date": t_ovf_base + 5_000 + idx * 500},
                }
                for idx in range(12)
            ]
            delivered.clear()
            await bot_inst._on_realtime_log_ready("compMixedSide", mixed_cancels)
            ch7402_keys = [d["event_key"] for d in delivered if d["ch_id"] == 7402]
            ch7403_keys = [d["event_key"] for d in delivered if d["ch_id"] == 7403]
            self.assertEqual(
                ch7402_keys,
                [
                    "cancel:compMixedSide:buy:log_mix_buy_0",
                    "cancel:compMixedSide:buy:log_mix_buy_1",
                ],
            )
            self.assertEqual(len([k for k in ch7403_keys if k.startswith("cancel:compMixedSide:sell:")]), 8)
            ovf_7403 = [d for d in delivered if d["ch_id"] == 7403 and d["event_key"].startswith("catchup_overflow:cancel:compMixedSide:sell:")]
            self.assertEqual(len(ovf_7403), 1)
            self.assertIn("賣單撤單紀錄", str(ovf_7403[0]["embed"].description))
            self.assertIn("`4` 筆", str(ovf_7403[0]["embed"].description))

            # 9. 回歸驗證（P3）：超額摘要筆數須扣除訂閱者起始水位之前的舊紀錄（含同頻道多位不同水位訂閱者精準分組）
            #    共 13 筆賣單撤單（前 5 筆為超額紀錄 T+1s..T+5s，後 8 筆為逐筆補發 T+6s..T+13s）：
            #    - user 101（ch 7501）：無起始水位限制 -> 超額摘要應顯示 `5` 筆
            #    - user 102（ch 7501）：於第 2 筆與第 3 筆超額紀錄之間（T+2.5s）才開始訂閱 -> 超額摘要應精準顯示 `3` 筆（排除前 2 筆）
            #    - user 103（ch 7502）：於第 5 筆超額紀錄之後（T+5.5s）才開始訂閱 -> 不應收到任何超額摘要
            t_p3_base = t_ovf_base + 20_000
            bot_inst._record_log_watermark("compOvfStart", "order", created_ms=t_p3_base)
            store.upsert_order_alert(7501, 101, "compOvfStart", "水位超額筆數股", watch_type="sell", watch_cancel=True)
            store.upsert_order_alert(7501, 102, "compOvfStart", "水位超額筆數股", watch_type="sell", watch_cancel=True)
            store.upsert_order_alert(7502, 103, "compOvfStart", "水位超額筆數股", watch_type="sell", watch_cancel=True)
            bot_inst._record_subscriber_start_watermarks(
                "compOvfStart",
                "order",
                {
                    (7501, 102): {"sell": t_p3_base + 2_500},
                    (7502, 103): {"sell": t_p3_base + 5_500},
                },
                t_p3_base + 5_500,
            )
            p3_sell_cancels = [
                {
                    "_id": f"log_p3_sell_{idx}",
                    "companyId": "compOvfStart",
                    "logType": "取消下單",
                    "userId": ["u_player"],
                    "data": {"orderType": "賣出", "price": 600 + idx, "amount": 1},
                    "createdAt": {"$date": t_p3_base + (idx + 1) * 1_000},
                }
                for idx in range(13)
            ]
            delivered.clear()
            await bot_inst._on_realtime_log_ready("compOvfStart", p3_sell_cancels)
            ovf_7501 = [
                d
                for d in delivered
                if d["ch_id"] == 7501 and d["event_key"].startswith("catchup_overflow:cancel:compOvfStart:sell:")
            ]
            self.assertEqual(len(ovf_7501), 2)
            ovf_by_recip = {tuple(d["recipient_user_ids"]): d for d in ovf_7501}
            self.assertIn((101,), ovf_by_recip)
            self.assertIn((102,), ovf_by_recip)
            self.assertIn("`5` 筆", str(ovf_by_recip[(101,)]["embed"].description))
            self.assertTrue(ovf_by_recip[(101,)]["event_key"].endswith(":log_p3_sell_0"))
            self.assertIn("`3` 筆", str(ovf_by_recip[(102,)]["embed"].description))
            self.assertTrue(ovf_by_recip[(102,)]["event_key"].endswith(":log_p3_sell_2"))

            ovf_7502 = [
                d
                for d in delivered
                if d["ch_id"] == 7502 and d["event_key"].startswith("catchup_overflow:cancel:compOvfStart:sell:")
            ]
            self.assertEqual(ovf_7502, [])
            replayed_7502 = [
                d for d in delivered if d["ch_id"] == 7502 and d["event_key"].startswith("cancel:compOvfStart:sell:")
            ]
            self.assertEqual(len(replayed_7502), 8)

if __name__ == "__main__":
    unittest.main()
