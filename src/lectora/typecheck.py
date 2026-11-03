# -*- coding: utf-8 -*-
"""类型检查：四级模式（``Mode``）+ 外部边界校验（trycast 封装）。

**为什么放在 ``lectora/`` 顶层**：typeguard 的 import hook 只对「安装之后被导入」
的模块生效，所以 :func:`install` 必须在任何 ``lectora`` 子模块被导入之前调用 ——
唯一满足该条件的位置是 ``lectora/__init__.py``。由此产生两条硬约束：

1. 本模块只依赖标准库与 ``trycast``（必需依赖，顶层导入）；typeguard 一律在
   函数内惰性导入 —— hook 只对安装之后导入的模块生效。
2. 本模块**不得 import 任何 ``lectora.*`` 子模块**（否则 hook 会漏装它们）。

四级模式（见 :class:`Mode`）：

===========  =====================  ==================================
模式          trycast（外部边界）    typeguard（内部运行时）
===========  =====================  ==================================
trace        启用                   全包 hook + ALL_ITEMS + 记录并继续
debug        启用                   关键模块 hook + FIRST_ITEM + 即抛
productive   启用                   关闭
optimized    关闭（纯透传）         关闭
===========  =====================  ==================================

边界校验的**失败处置**分两步落地（``type.strict`` 控制）：

- 当前（默认 ``False``）：只告警 —— 记入 :func:`records` 并写日志，**不中断**，
  数据原样返回。用来收集噪音、逐步清理。
- 噪音清零后（``True``）：改用 ``trycast.checkcast``，直接抛
  ``trycast.ValidationError``（``ValueError`` 子类），由各边界就地翻译成既有
  错误类型（HTTP 4xx / ``ResourceError(malformed)``）。

豁免清单：真正「自由形态」的 dict 才允许 ``dict[str, Any]``，且必须用本模块
的 :data:`FreeDict` 别名并在此登记理由：

- :data:`FreeDict` —— 任意 JSON 对象（插件 constants.json、任意 JSON 文件
  的未知结构）。这是**唯一**获批的裸 dict 别名。

不在豁免清单里的 dict 一律要有 TypedDict 原类型（front matter、module
params schema、``Bundle.meta`` 都已建型，见各自定义处）。
"""
from __future__ import annotations

import functools
import logging
import operator
import os
import sys
from collections import abc as _abc
from enum import StrEnum
from typing import (Annotated, Any, Callable, Iterable, Literal, NotRequired,
                    Optional, Required, Sequence, TypedDict, TypeGuard,
                    TypeVar, Union, cast, get_args, get_origin,
                    get_type_hints, is_typeddict, no_type_check)

import trycast as tc

__all__ = [
    # 模式
    "Mode", "MODES", "CRITICAL_PACKAGES",
    "ENV_MODE", "ENV_STRICT", "CLI_MODE_KEY", "CLI_STRICT_KEY",
    "current_mode", "set_mode", "is_strict", "set_strict",
    "configure", "apply_config", "autoinstall", "reset",
    "resolve_mode", "resolve_strict", "split_flag",
    # 内部运行时检查
    "install", "uninstall", "hook_installed",
    # 边界校验
    "check_in", "check_out", "try_in", "is_shape",
    "is_meta", "meta_errors", "check_meta",
    "typecheck_enabled", "boundary_enabled",
    "records", "clear_records", "set_log_sink",
    # 豁免
    "FreeDict", "EXEMPTIONS",
]


_log = logging.getLogger("reader.typecheck")


# =========================================================================== #
# 豁免：唯一允许的自由形态 dict 别名
# =========================================================================== #

FreeDict = dict[str, Any]
"""自由形态 JSON 对象。用途受限，见模块 docstring。"""

_T = TypeVar("_T", default=FreeDict)
"""边界校验函数的返回值类型：``schema`` 或入参驱动。"""


EXEMPTIONS: tuple[str, ...] = (
    "FreeDict —— 任意 JSON 对象（插件 constants.json、任意 JSON 文件的未知"
    "结构）：键集合由外部数据决定，无法静态枚举。",
)


# =========================================================================== #
# 模式
# =========================================================================== #

class Mode(StrEnum):
    """类型检查模式（四级）。

    - ``boundary``   ：是否用 trycast 校验外部边界（入口 / 出口）
    - ``internal``   ：是否给模块装 typeguard import hook
    - ``all_items``  ：集合检查策略（``ALL_ITEMS`` vs ``FIRST_ITEM``）
    - ``record``     ：内部检查失败时「记录并继续」而不是抛异常
    """

    TRACE = "trace"
    DEBUG = "debug"
    PRODUCTIVE = "productive"
    OPTIMIZED = "optimized"

    # ---------------- 解析 ---------------- #

    @classmethod
    def parse(cls, value: Any, *, default: "Mode | None" = None) -> "Mode":
        """把任意输入解析成 :class:`Mode`；无法识别时回退 ``default``。"""
        if isinstance(value, cls):
            return value
        s = str(value or "").strip().lower()
        for m in cls:
            if m.value == s:
                return m
        if default is not None:
            return default
        raise ValueError(
            f"未知的类型检查模式：{value!r}；可选：{', '.join(MODES)}")

    # ---------------- 能力位 ---------------- #

    @property
    def boundary(self) -> bool:
        """外部边界是否启用 trycast（optimized 关闭）。"""
        return self is not Mode.OPTIMIZED

    @property
    def internal(self) -> bool:
        """内部是否安装 typeguard import hook（仅 trace / debug）。"""
        return self in (Mode.TRACE, Mode.DEBUG)

    @property
    def all_items(self) -> bool:
        """集合检查策略：trace 遍历全部元素，其余只看第一个。"""
        return self is Mode.TRACE

    @property
    def record(self) -> bool:
        """内部检查失败时记录并继续（trace），而不是抛异常（debug）。"""
        return self is Mode.TRACE


MODES: tuple[str, ...] = tuple(m.value for m in Mode)


# =========================================================================== #
# 模式来源：env / 原始 argv
# =========================================================================== #

ENV_MODE = "READER_TYPE_MODE"
ENV_STRICT = "READER_TYPE_STRICT"

CLI_MODE_KEY = "type.mode"
CLI_STRICT_KEY = "type.strict"

_CLI_MODE_LONG = "--type-mode"
_CLI_STRICT_LONG = "--type-strict"

DEFAULT_MODE = Mode.PRODUCTIVE
DEFAULT_STRICT = False

_TRUE = ("1", "true", "yes", "on")


def split_flag(token: str,
               nxt: Optional[str] = None) -> Optional[tuple[str, str, str, int]]:
    """``-D`` / ``-c`` 的键值：返回 ``(前缀, 键, 值, 消费的 token 数)``。

    只认两种形态：

    - 连写 ``-XKEY=VALUE``（消费 1 个 token）；
    - 断词 ``-XKEY`` + 下一 token ``.SUB=VALUE`` → 键拼回 ``KEY.SUB``
      （消费 2 个 token）。Windows PowerShell 会把 ``-Dtype.mode=trace`` 拆成
      ``-Dtype`` + ``.mode=trace``，所以两 token 形态必须收。

    不是这两种形态（含空子键、缺 ``=``）→ ``None``，一个 token 都不消费。

    **这是全仓唯一实现**：CLI 保留参数解析（``cli/_reserved``）与本模块的启动
    预扫描共用它，两边不再各写一份。
    """
    if token[:2] not in ("-D", "-c") or token[2:3] in ("", "-"):
        return None
    body = token[2:]
    if "=" in body:
        key, _, value = body.partition("=")
        return token[:2], key, value, 1
    nxt = nxt or ""
    sub, sep, value = nxt[1:].partition("=")
    if not (nxt.startswith(".") and sep and sub.strip()):
        return None
    return token[:2], f"{body}.{sub}", value, 2


def _scan_cli(argv: Sequence[str], key: str, long_name: str) -> Optional[str]:
    """从原始 argv 里扫出 ``-D<key>=V`` / ``-c<key>=V`` /
    ``-D<key>`` + ``.<sub>=V`` / ``--<long> V`` / ``--<long>=V``。

    用户入口是 ``-D``（``-c`` 不接受引导键，见 ``cli/_reserved.BOOT_KEYS``）；
    ``-c`` 与长选项分支保留为内部 / 直调能力。这里只是**预扫描**——hook
    安装早于 AppConfig 装配，读不到配置对象。

    **终止符**与 CLI 口径一致（见 ``cli/_reserved.extract_reserved``）：首个
    裸 ``--`` 之后不再解析 —— 否则脚本参数里的 ``-Dtype.mode=…`` 会在这里
    意外改掉启动行为。
    """
    for i, arg in enumerate(argv):
        if arg == "--":                 # 保留参数终止符：其后一律不再解析
            return None
        pair = split_flag(arg, argv[i + 1] if i + 1 < len(argv) else None)
        if pair is not None:
            _prefix, k, v, _step = pair
            if k.strip() == key:
                return v.strip()
            continue
        if arg == long_name:
            if i + 1 < len(argv):
                return str(argv[i + 1]).strip()
            return None
        if arg.startswith(long_name + "="):
            return arg[len(long_name) + 1:].strip()
    return None


def resolve_mode(argv: Optional[Sequence[str]] = None,
                 env: Optional[dict[str, str]] = None) -> Mode:
    """按「CLI > env > 默认」解析模式。"""
    if argv is None:
        argv = sys.argv[1:]
    if env is None:
        env = dict(os.environ)
    raw = _scan_cli(argv, CLI_MODE_KEY, _CLI_MODE_LONG)
    if raw is None:
        raw = env.get(ENV_MODE)
    if raw is None:
        return DEFAULT_MODE
    return Mode.parse(raw, default=DEFAULT_MODE)


def resolve_strict(argv: Optional[Sequence[str]] = None,
                   env: Optional[dict[str, str]] = None) -> bool:
    """解析 ``type.strict``（边界校验失败是否抛错）。"""
    if argv is None:
        argv = sys.argv[1:]
    if env is None:
        env = dict(os.environ)
    raw = _scan_cli(argv, CLI_STRICT_KEY, _CLI_STRICT_LONG)
    if raw is None:
        raw = env.get(ENV_STRICT)
    if raw is None:
        return DEFAULT_STRICT
    return str(raw).strip().lower() in _TRUE


# =========================================================================== #
# 运行时状态
# =========================================================================== #

_mode: Mode = DEFAULT_MODE
_strict: bool = DEFAULT_STRICT
_hook: Any = None
_records: list[str] = []
_log_sink: Optional[Callable[[str], None]] = None
_max_records = 2000


def current_mode() -> Mode:
    return _mode


def set_mode(mode: Any) -> Mode:
    """切换模式（只影响随后的边界校验；已导入模块无法补装 hook）。"""
    global _mode
    _mode = Mode.parse(mode)
    return _mode


def is_strict() -> bool:
    return _strict


def set_strict(on: bool) -> bool:
    global _strict
    _strict = bool(on)
    return _strict


def configure(argv: Optional[Sequence[str]] = None,
              env: Optional[dict[str, str]] = None) -> Mode:
    """按 env / argv 落定模式与 strict，返回模式。"""
    set_mode(resolve_mode(argv, env))
    set_strict(resolve_strict(argv, env))
    return _mode


_config_warned = False


def apply_config(mode: Any = None, strict: Optional[bool] = None) -> Mode:
    """供 ``AppConfig`` 在装配完成后回填（配置文件里的 ``type.*``）。

    hook 在 ``lectora/__init__.py`` 就已按 env / CLI 安装完毕，配置文件里的
    ``type.mode`` **无法追溯已导入的模块** —— 此时若要求装 hook 会告警提示
    改用 ``-Dtype.mode=`` / 环境变量。边界校验（trycast）则立即生效。
    告警同一进程只报一次（AppConfig 可能被构造多次）。
    """
    global _config_warned
    if mode is not None:
        set_mode(mode)
    if strict is not None:
        set_strict(strict)
    if _mode.internal and _hook is None and not _config_warned:
        _config_warned = True
        _log.warning(
            "type.mode=%s 来自配置文件，晚于 import hook 安装点；"
            "内部运行时检查不会生效。请改用 -D%s=%s 或环境变量 %s。",
            _mode.value, CLI_MODE_KEY, _mode.value, ENV_MODE)
    return _mode


def autoinstall(argv: Optional[Sequence[str]] = None,
                env: Optional[dict[str, str]] = None) -> Mode:
    """``lectora/__init__.py`` 的唯一入口：先定模式，再装 hook。"""
    mode = configure(argv, env)
    install(CRITICAL_PACKAGES)
    return mode


def reset() -> None:
    """恢复默认状态（仅供测试）。"""
    global _mode, _strict, _hook, _config_warned
    uninstall()
    _mode = DEFAULT_MODE
    _strict = DEFAULT_STRICT
    _hook = None
    _config_warned = False
    clear_records()
    _RESOLVE_CACHE.clear()


# =========================================================================== #
# 内部运行时检查（typeguard import hook）
# =========================================================================== #

CRITICAL_PACKAGES: tuple[str, ...] = (
    "lectora.core", "lectora.components.security", "lectora.components.resource", "lectora.components.content",
    "lectora.components.module", "lectora.components.pipeline", "lectora.utils.json_file", "lectora.webview",
)
"""debug 模式的「关键模块」白名单。

刻意**不含** ``lectora.components.module.builtins`` / ``lectora.cli`` / ``lectora.components.plugin``：它们是动态执行
与参数改写层，注解仍在收敛。trace 模式才对 ``lectora`` 全包安装。
"""


def _on_internal_failure(exc: BaseException, memo: Any) -> None:
    """trace 模式的 ``typecheck_fail_callback``：记录并继续。"""
    try:
        from typeguard import TypeCheckMemo
    except ImportError:  # pragma: no cover - typeguard 一定在
        where = "?"
    else:
        m = memo if isinstance(memo, TypeCheckMemo) else None
        where = ""
        if m is not None:
            fns = getattr(m, "func_name", None)
            mod = (m.globals or {}).get("__name__", "")
            where = f"{mod}.{fns}" if fns else mod
    _record(f"{where}: {exc}", tag="internal")


def install(packages: Optional[Iterable[str]] = None) -> Any:
    """按当前模式安装 typeguard import hook；返回句柄（未启用则 ``None``）。

    - ``trace``：全包 ``lectora``（含 builtins / cli / plugin）
    - ``debug``：只装 :data:`CRITICAL_PACKAGES`（``packages`` 为 ``None`` 时）

    幂等：重复调用返回同一个句柄。
    """
    global _hook
    if _hook is not None:
        return _hook
    if not _mode.internal:
        return None

    try:
        import typeguard
        from typeguard import CollectionCheckStrategy, install_import_hook
    except ImportError as e:  # pragma: no cover - 依赖缺失时降级
        _log.warning("typeguard 未安装，跳过内部运行时检查：%s", e)
        return None

    typeguard.config.collection_check_strategy = (
        CollectionCheckStrategy.ALL_ITEMS if _mode.all_items
        else CollectionCheckStrategy.FIRST_ITEM)
    typeguard.config.typecheck_fail_callback = (
        _on_internal_failure if _mode.record else None)

    if _mode is Mode.TRACE:
        target: Any = ("lectora",)
    else:  # debug：关键模块白名单
        target = tuple(packages) if packages else tuple(CRITICAL_PACKAGES)
    _hook = install_import_hook(target)
    return _hook


def uninstall() -> None:
    if _hook is None:
        return
    try:
        _hook.uninstall()
    except Exception:  # pragma: no cover - 卸载失败无副作用
        pass


def hook_installed() -> bool:
    return _hook is not None


# =========================================================================== #
# 记录（trace 收集 / 告警期收集）
# =========================================================================== #

def _record(text: str, *, tag: str = "boundary") -> None:
    """记一条类型问题。

    ``tag`` 用来区分事件类型：``internal``（内部运行时检查）、``mismatch``
    （边界数据不匹配，是真问题）、``unsupported``（类型/泛型本身无法运行时
    校验，属于噪音）。
    """
    line = f"[{tag}] {text}"
    if len(_records) < _max_records:
        _records.append(line)
    sink = _log_sink
    if sink is not None:
        sink(line)
    else:
        _log.warning("%s", line)


def records(tag: Optional[str] = None) -> tuple[str, ...]:
    """收集到的类型问题；传 ``tag`` 可只看某一类（见 :func:`_record`）。"""
    if tag is None:
        return tuple(_records)
    return tuple(r for r in _records if r.startswith(f"[{tag}]"))


def clear_records() -> None:
    _records.clear()


def set_log_sink(fn: Optional[Callable[[str], None]]) -> None:
    """替换记录的输出目标（默认走 ``reader.typecheck`` logger）。"""
    global _log_sink
    _log_sink = fn


def typecheck_enabled() -> bool:
    """当前模式是否开启 typeguard hook（trace / debug）。"""
    return _mode.internal


def boundary_enabled() -> bool:
    """当前模式是否开启边界校验（trace / debug / productive）。"""
    return _mode.boundary


# =========================================================================== #
# 外部边界校验（trycast）
# =========================================================================== #

# =========================================================================== #
# TypedDict 解析：抹平 Python 3.14 + PEP 563 的 ForwardRef 问题
# =========================================================================== #
#
# Python 3.14 + ``from __future__ import annotations`` 下，TypedDict 的
# ``__annotations__`` 是**未解析**的 ``ForwardRef``（带 ``owner``），实测带来
# 两个问题：
#
# 1. trycast 1.3 认不出这种形态，把 ``NotRequired`` 当必填键
#    （``trycast(T, {"name": "x"}) → None``）。
# 2. 更隐蔽：``NotRequired`` 在**类创建时**也没被识别 —— ``__optional_keys__``
#    是空的，可选键被登记成了必填。
#
# 对策：用 ``get_type_hints(include_extras=True)``（**保留** ``Required`` /
# ``NotRequired``；默认调用才会剥离）取解析后的注解，再**函数式重建**一个等价
# TypedDict 交给 trycast。原类不动 —— 它仍是类型注解与 typeguard 用的形态。
#
# 可选性必须**三者结合**判定，缺一不可：
#
#   a. 注解里显式的 ``Required`` / ``NotRequired``（优先级最高）；
#   b. ``__optional_keys__`` / ``__required_keys__``（非 PEP 563 模块可信）；
#   c. ``__total__``（``total=False`` 的类全部键可选）。
#
# 只按 b 会让问题 2 复发（PEP 563 下键集本身是错的）；只按 a 会漏掉
# ``total=False``。重建统一用 ``total=True`` + 显式 ``NotRequired`` 表达。

_RESOLVE_CACHE: dict[Any, Any] = {}
_CACHE_CAP = 1024
_MAX_DEPTH = 6


def _cache_put(t: Any, out: Any) -> Any:
    if len(_RESOLVE_CACHE) >= _CACHE_CAP:
        _RESOLVE_CACHE.clear()
    try:
        _RESOLVE_CACHE[t] = out
    except TypeError:  # 不可哈希的类型：不缓存，每次重算
        pass
    return out


def _unwrap_marker(v: Any) -> tuple[Any, Any]:
    """拆掉 ``Required`` / ``NotRequired`` 包裹：返回 ``(基础类型, 标记)``。"""
    origin = get_origin(v)
    if origin in (NotRequired, Required):
        args = get_args(v)
        if args:
            return args[0], origin
    return v, None

@no_type_check
def _rebuild(origin: Any, args: tuple[Any, ...], fallback: Any) -> Any:
    """按 origin 重建泛型别名；无法表达时返回原对象并记一条（不静默吞掉）。"""
    try:
        if origin in (NotRequired, Required):
            return origin[args[0]]
        if origin is Union:
            # 重建为 PEP 604 形态（不用 typing.Union 构造）
            return functools.reduce(operator.or_, args)
        if origin is Annotated:
            return Annotated[args]
        if origin is Literal:
            return Literal[args]
        if origin is _abc.Callable:
            return _abc.Callable[args]
        if origin in (list, set, frozenset, _abc.Sequence, _abc.MutableSequence,
                      _abc.Iterable, _abc.Collection, _abc.Set, _abc.MutableSet):
            return origin[args[0]]
        if origin in (dict, _abc.Mapping, _abc.MutableMapping):
            return origin[args[0], args[1]]
        if origin is tuple:
            if len(args) == 2 and args[1] is Ellipsis:
                return tuple[args[0], ...]
            return tuple[args]
    except Exception:  # pragma: no cover - 重建失败就退回原类型
        return fallback
    _record(f"无法重建的泛型 {origin!r}，按原类型校验", tag="unsupported")
    return fallback


def _resolve_td(td: Any, depth: int) -> Any:
    """把 TypedDict 重建为「注解已解析 + 可选性正确」的等价物。

    不做「是否需要解析」的静态判断（容易漏检嵌套引用），直接交给
    ``get_type_hints`` 的事实行为决定；失败即保持原类。
    """
    try:
        hints = get_type_hints(td, include_extras=True)
    except Exception:
        # 注解引用了无法解析的名字（TYPE_CHECKING 等）→ 保持原样
        return _cache_put(td, td)
    if not hints:
        return _cache_put(td, td)

    total = bool(getattr(td, "__total__", True))
    optional = set(getattr(td, "__optional_keys__", ()) or ())
    required = set(getattr(td, "__required_keys__", ()) or ())

    fields: dict[str, Any] = {}
    for k, v in hints.items():
        base, marker = _unwrap_marker(v)
        base = _resolve_expected(base, depth + 1)
        if marker is NotRequired:
            is_opt = True
        elif marker is Required:
            is_opt = False
        elif k in optional:
            is_opt = True
        elif k in required:
            is_opt = False
        else:
            is_opt = not total
        fields[k] = NotRequired[base] if is_opt else base

    try:
        new = TypedDict(td.__name__, fields)  # type: ignore[operator]
    except Exception:  # pragma: no cover
        return _cache_put(td, td)
    return _cache_put(td, new)


def _resolve_expected(t: Any, depth: int = 0) -> Any:
    """递归解析 ``t``（含嵌套容器）中的 TypedDict，使其可被 trycast 校验。"""
    if t is None:
        return None
    try:
        cached = _RESOLVE_CACHE.get(t)
    except TypeError:
        cached = None
    if cached is not None:
        return cached
    if depth > _MAX_DEPTH:
        return t
    if is_typeddict(t):
        return _resolve_td(t, depth)
    origin = get_origin(t)
    args = get_args(t) if origin is not None else ()
    if not args:
        return _cache_put(t, t)
    new_args = tuple(_resolve_expected(a, depth + 1) for a in args)
    if new_args == args:
        return _cache_put(t, t)
    return _cache_put(t, _rebuild(origin, new_args, t))


def _describe(value: Any) -> str:
    """只描述形态，不打印内容 —— 避免大 payload 入日志。"""
    if isinstance(value, dict):
        keys = list(value)[:8]
        more = "…" if len(value) > 8 else ""
        return f"dict[{len(value)}] keys={keys}{more}"
    if isinstance(value, list):
        return f"list[{len(value)}] first={type(value[0]).__name__}" if value \
            else "list[0]"
    return type(value).__name__


def _check(value: Any, expected: Any, *, where: str, direction: str) -> Any:
    """边界校验的公共实现。"""
    if not _mode.boundary or expected is None:
        return value
    expected = _resolve_expected(expected)

    label = f"{direction}:{where or '?'}"
    try:
        if _strict:
            return tc.checkcast(expected, value)
        got = tc.trycast(expected, value)
    except tc.ValidationError as e:
        _record(f"{label} 期望 {_name(expected)}，"
                f"实际 {_describe(value)}：{e}", tag="mismatch")
        raise
    except (tc.TypeNotSupportedError, tc.UnresolvedForwardRefError,
            tc.UnresolvableTypeError) as e:
        # 类型本身无法运行时校验 —— 只提示，不拦数据
        _record(f"{label} 类型 {_name(expected)} 无法运行时校验：{e}",
                tag="unsupported")
        return value
    except Exception as e:  # pragma: no cover - 兜底：校验器不得打断业务
        _record(f"{label} 校验器异常：{type(e).__name__}: {e}",
                tag="unsupported")
        return value

    if got is None:
        _record(f"{label} 期望 {_name(expected)}，实际 {_describe(value)}",
                tag="mismatch")
        return value
    return got


def _name(t: Any) -> str:
    return getattr(t, "__name__", None) or str(t)


def check_in(value: Any, expected: Any, *, where: str = "") -> Any:
    """**入口**边界校验：外部 → 内部（HTTP 请求体、JSON/YAML 解析…）。

    入口数据本身没有静态类型，返回值无从收窄；要拿到类型用
    :func:`check_meta`（``schema`` 驱动）或 :func:`is_meta`（``TypeGuard``）。
    """
    return _check(value, expected, where=where, direction="in")


def check_out(value: _T, expected: Any, *, where: str = "") -> _T:
    """**出口**边界校验：内部 → 外部（HTTP 响应、写出文件…）。

    返回类型沿用 ``value``：出口侧的值已有静态类型，校验只确认形态。
    """
    return cast(_T, _check(value, expected, where=where, direction="out"))


def try_in(value: Any, expected: Any) -> Optional[Any]:
    """宽松入口校验：匹配返回值，不匹配返回 ``None``，不告警、不记录。"""
    if expected is None:
        return value
    try:
        return tc.trycast(_resolve_expected(expected), value)
    except Exception:  # pragma: no cover - 宽松语义：任何异常都当不匹配
        return None


def is_shape(value: Any, expected: Any) -> bool:
    """只判定形态是否符合 ``expected``（不受模式影响，永远真正校验）。"""
    return try_in(value, expected) is not None


def check_meta(value: Any, schema: type[_T] | None, *,
               where: str = "") -> _T:
    """**开放文档**边界校验：已知键宽容，未知键放行，不重建、不改数据。

    与 :func:`check_in`（trycast，拒绝未知键，适合封闭 payload）互补——本函数
    用于 sources.json / exports.json / plugin.json 这类可能携带
    未知键的外部文档：只校验已知键类型，问题记入 :func:`records` 并原样返回。

    返回类型取自 ``schema``：``doc = check_meta(doc, Doc)`` 之后 ``doc`` 静态
    窄化为 ``Doc``。运行期不重建 —— 未知键仍原样保留，TypedDict 允许额外键。

    ``optimized`` 模式（``_mode.boundary`` 为 ``False``）下直接透传。
    """
    if not _mode.boundary or schema is None:
        return cast(_T, value)
    errs = meta_errors(value, schema)
    label = f"in:{where or '?'}"
    for e in errs:
        _record(f"{label} {e}", tag="mismatch")
    return cast(_T, value)


# =========================================================================== #
# 已知键宽容校验：TypedDict 契约 + 原始 dict 数据
# =========================================================================== #
#
# typeguard / trycast 对 TypedDict 默认**拒绝未知键**，而 front matter、
# ``Bundle.meta`` 这类数据是「开放形态」（内容 / 插件会塞任意键）。若把这些
# 字段直接标成 TypedDict，debug / trace 模式会对合法内容报错。
#
# 解法：字段仍存 ``dict[str, Any]``（保留未知键、不重建），另用下面两个函数
# 把「TypedDict 原类型」当作**契约**做「已知键宽容」校验：
#
# - ``is_meta(value, schema) -> TypeGuard[T]``：返回 ``bool``（运行时），
#   标注 ``TypeGuard[T]`` 供静态检查器把 ``value`` 窄化为 ``T``。不带
#   ``schema``（或带 ``dict``）时退化为「任意 dict 形态」，恒真。
# - ``meta_errors(value, schema) -> list[str]``：同上但返回具体问题列表
#   （空表示通过），便于边界处记入 :func:`records` / 翻成错误响应。

def _known_hints(schema: Any) -> dict[str, Any]:
    """解析 TypedDict 的「已知键 → (已解析类型, 是否可选)」，供 lenient 校验。

    可选性判定沿用 :func:`_resolve_td` 的三要素合并逻辑（显式标记 +
    ``__optional_keys__`` / ``__required_keys__`` + ``__total__``），并递归
    解析嵌套 TypedDict / 泛型里的 ``ForwardRef``。
    """
    try:
        hints = get_type_hints(schema, include_extras=True)
    except Exception:
        return {}
    if not hints:
        return {}
    total = bool(getattr(schema, "__total__", True))
    optional = set(getattr(schema, "__optional_keys__", ()) or ())
    required = set(getattr(schema, "__required_keys__", ()) or ())

    out: dict[str, Any] = {}
    for k, v in hints.items():
        base, marker = _unwrap_marker(v)
        base = _resolve_expected(base, 0)
        if marker is NotRequired:
            is_opt = True
        elif marker is Required:
            is_opt = False
        elif k in optional:
            is_opt = True
        elif k in required:
            is_opt = False
        else:
            is_opt = not total
        out[k] = (base, is_opt)
    return out


def is_meta(value: Any, schema: type[_T] = dict) -> TypeGuard[_T]:
    """「已知键宽容」校验：只查 ``schema`` 声明的已知键类型，未知键放行。

    不重建 dict、不改变 ``value``——仅返回校验结果（``True`` = 通过）。

    标注 ``TypeGuard[_T]`` 纯为静态窄化：运行时 `value` 仍是原 dict。未传
    ``schema``（或传 ``dict``）时恒真、窄化为 ``dict[str, Any]``。
    """
    if not isinstance(value, dict):
        return False
    if schema is dict or schema is FreeDict:
        return True
    hints = _known_hints(schema)
    if not hints:
        return True
    for k, (t, opt) in hints.items():
        if k not in value:
            if not opt:
                return False
            continue
        v = value[k]
        if v is None and opt:
            continue
        if tc.trycast(t, v) is None:
            return False
    return True


def meta_errors(value: Any, schema: Any) -> list[str]:
    """``is_meta`` 的「带原因」版本：返回已知键的类型问题（空 = 通过）。"""
    if not isinstance(value, dict):
        return [f"期望 dict，实际 {type(value).__name__}"]
    if schema is dict or schema is FreeDict:
        return []
    hints = _known_hints(schema)
    if not hints:
        return []
    errs: list[str] = []
    for k, (t, opt) in hints.items():
        if k not in value:
            if not opt:
                errs.append(f"缺少必填键 {k!r}")
            continue
        v = value[k]
        if v is None and opt:
            continue
        if tc.trycast(t, v) is None:
            errs.append(f"键 {k!r} 期望 {_name(t)}，实际 {_describe(v)}")
    return errs
