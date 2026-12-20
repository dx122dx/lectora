# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""边界校验：外部数据进入 / 离开内部时按契约校验形态（trycast 封装）。

只做**外部边界**（HTTP 请求体、JSON / YAML 解析、写出文件前的响应）。内部
函数之间的运行时类型检查由 ``tools/typeguard_hook.py`` 经 ``agent.py`` 提供，
主程序不依赖 typeguard。

失败处置由 ``type.strict`` 控制：

- ``False``（默认）：记 WARNING 并原样返回，不中断；
- ``True``：抛 ``trycast.ValidationError``（``ValueError`` 子类），由边界就
  地翻译成既有错误类型（HTTP 4xx / ``ResourceError(malformed)``）。

校验频率由 ``type.check.max-rate`` 控制：

- ``-1``（默认）：每次都校验；
- ``0``：完全关闭；
- ``N > 0``：每个校验点每秒最多 N 次，超出后**静默跳过**（不等待），跳过
  只计数，由 ``type.check.report-interval`` 定期汇总一条日志。

豁免清单：真正「自由形态」的 dict 才允许 ``dict[str, Any]``，且必须用本模块
的 :data:`FreeDict` 别名并在此登记理由：

- :data:`FreeDict` —— 任意 JSON 对象（插件 constants.json、任意 JSON 文件
  的未知结构）。这是**唯一**获批的裸 dict 别名。
"""
from __future__ import annotations

import functools
import logging
import operator
import threading
import time
from collections import abc as _abc
from dataclasses import dataclass
from typing import (Annotated, Any, NotRequired, Optional, Required, TypedDict,
                    TypeGuard, TypeVar, Union, cast, get_args, get_origin,
                    get_type_hints, is_typeddict, no_type_check)

import trycast as tc

__all__ = [
    "FreeDict", "EXEMPTIONS",
    "apply_config", "reset", "is_strict", "set_strict", "throttle_stats",
    "check_in", "check_out", "try_in", "is_shape",
    "is_meta", "meta_errors", "check_meta",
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
# 运行期状态（由 ConfigComponent 回填）
# =========================================================================== #

DEFAULT_CHECK_RATE = -1
DEFAULT_BUCKET_CAPACITY = 1024
DEFAULT_BUCKET_TTL = 300
DEFAULT_REPORT_INTERVAL = 60

_check_rate: int = DEFAULT_CHECK_RATE
_strict: bool = False
_bucket_capacity: int = DEFAULT_BUCKET_CAPACITY
_bucket_ttl: float = float(DEFAULT_BUCKET_TTL)
_report_interval: float = float(DEFAULT_REPORT_INTERVAL)

_limits_lock = threading.Lock()
_buckets: dict[str, "_Bucket"] = {}
_throttle_counts: dict[str, int] = {}
_last_report: Optional[float] = None
_sweep_calls = 0

#: 归一化分隔符：`where` 里这些字符之后都是变量部分。
_KEY_SEPARATORS = frozenset("/:#[ \t")


@dataclass
class _Bucket:
    """单个校验点的令牌桶；``last`` 是上次补充的单调时钟。"""

    tokens: float
    last: float


def _now() -> float:
    """单调时钟；测试可替换。"""
    return time.monotonic()


def _throttle_key(where: str) -> str:
    """把 ``where`` 归一化成低基数节流键。

    调用点会拼变量（``formats/{name}``、``{name}#{i}``、``overlay/{ns}/…``），
    直接当键会让桶无限增长。取第一个分隔符之前的静态前缀，缺省 ``"?"``。
    """
    key = str(where or "").strip()
    for i, ch in enumerate(key):
        if ch in _KEY_SEPARATORS:
            key = key[:i]
            break
    return (key or "?")[:64]


def _count_locked(key: str) -> None:
    """跳过计数；超出容量时并入 ``"?"``，保持有界。"""
    if key not in _throttle_counts and len(_throttle_counts) >= _bucket_capacity:
        key = "?"
    _throttle_counts[key] = _throttle_counts.get(key, 0) + 1


def _report_locked(now: float) -> Optional[str]:
    """到点生成一条汇总；首次只记起点，不打印 0 次。"""
    global _last_report
    if _last_report is None:
        _last_report = now
        return None
    elapsed = now - _last_report
    if elapsed < _report_interval:
        return None
    _last_report = now
    if not _throttle_counts:
        return None

    counts = dict(_throttle_counts)
    _throttle_counts.clear()
    ordered = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    head, rest = ordered[:8], ordered[8:]
    parts = [f"{k}={v}" for k, v in head]
    if rest:
        parts.append(f"其余 {len(rest)} 个校验点合计 "
                     f"{sum(v for _, v in rest)} 次")
    return (f"过去 {elapsed:.0f}s 节流跳过 {sum(counts.values())} 次："
            + ", ".join(parts))


def _sweep_locked(now: float) -> None:
    """清理冷桶；每 256 次或超容量时触发。"""
    global _sweep_calls
    _sweep_calls += 1
    over = len(_buckets) > _bucket_capacity
    if _sweep_calls % 256 != 0 and not over:
        return
    if _bucket_ttl > 0:
        expired = [k for k, b in _buckets.items()
                   if now - b.last > _bucket_ttl]
        for k in expired:
            _buckets.pop(k, None)
    if over and len(_buckets) > _bucket_capacity:
        drop = len(_buckets) - _bucket_capacity
        for k, _ in sorted(_buckets.items(), key=lambda kv: kv[1].last)[:drop]:
            _buckets.pop(k, None)


def _allow(key: str) -> tuple[bool, Optional[str]]:
    """非阻塞探测 + 扣减；返回 ``(是否校验, 到点汇总文本)``。"""
    now = _now()
    with _limits_lock:
        bucket = _buckets.get(key)
        if bucket is None:
            _buckets[key] = _Bucket(tokens=max(float(_check_rate) - 1.0, 0.0),
                                    last=now)
            _sweep_locked(now)
            return True, _report_locked(now)

        if now > bucket.last:
            bucket.tokens = min(
                float(_check_rate),
                bucket.tokens + (now - bucket.last) * _check_rate)
            bucket.last = now
        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            return True, _report_locked(now)

        _count_locked(key)
        return False, _report_locked(now)


def _reset_throttle() -> None:
    global _last_report, _sweep_calls
    with _limits_lock:
        _buckets.clear()
        _throttle_counts.clear()
        _last_report = None
        _sweep_calls = 0


def apply_config(*, check_rate: int, strict: bool, bucket_capacity: int,
                 bucket_ttl: int, report_interval: int) -> None:
    """由 ``ConfigComponent`` 在配置装载后回填。"""
    global _check_rate, _strict, _bucket_capacity, _bucket_ttl, \
        _report_interval
    _check_rate = int(check_rate)
    _strict = bool(strict)
    _bucket_capacity = int(bucket_capacity)
    _bucket_ttl = float(bucket_ttl)
    _report_interval = float(report_interval)
    _reset_throttle()


def reset() -> None:
    """恢复默认状态（仅供测试）。"""
    apply_config(check_rate=DEFAULT_CHECK_RATE, strict=False,
                 bucket_capacity=DEFAULT_BUCKET_CAPACITY,
                 bucket_ttl=DEFAULT_BUCKET_TTL,
                 report_interval=DEFAULT_REPORT_INTERVAL)
    _RESOLVE_CACHE.clear()


def is_strict() -> bool:
    return _strict


def set_strict(on: bool) -> bool:
    global _strict
    _strict = bool(on)
    return _strict


def throttle_stats() -> dict[str, int]:
    """当前汇总窗口内各校验点的跳过量（供测试与诊断）。"""
    with _limits_lock:
        return dict(_throttle_counts)


# =========================================================================== #
# 记录
# =========================================================================== #

def _record(text: str, *, tag: str = "boundary") -> None:
    """记一条类型问题。

    ``tag`` 区分事件类型：``mismatch``（边界数据不匹配，是真问题）、
    ``unsupported``（类型/泛型本身无法运行时校验，属于噪音）。
    """
    _log.warning("[%s] %s", tag, text)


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
# TypedDict 交给 trycast。原类不动。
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


def _name(t: Any) -> str:
    return getattr(t, "__name__", None) or str(t)


# =========================================================================== #
# 边界校验
# =========================================================================== #

def _check(value: Any, expected: Any, *, where: str, direction: str) -> Any:
    """边界校验的公共实现。"""
    if _check_rate == 0 or expected is None:
        return value
    if _check_rate > 0:
        allowed, report = _allow(_throttle_key(where))
        if report is not None:
            _log.info("%s", report)
        if not allowed:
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
    """只判定形态是否符合 ``expected``（不受模式与频率影响，永远真正校验）。"""
    return try_in(value, expected) is not None


def check_meta(value: Any, schema: type[_T] | None, *,
               where: str = "") -> _T:
    """**开放文档**边界校验：已知键宽容，未知键放行，不重建、不改数据。

    与 :func:`check_in`（trycast，拒绝未知键，适合封闭 payload）互补——本函数
    用于 sources.json / exports.json / plugin.json 这类可能携带
    未知键的外部文档：只校验已知键类型，问题记日志并原样返回。

    返回类型取自 ``schema``：``doc = check_meta(doc, Doc)`` 之后 ``doc`` 静态
    窄化为 ``Doc``。运行期不重建 —— 未知键仍原样保留，TypedDict 允许额外键。
    """
    if _check_rate == 0 or schema is None:
        return cast(_T, value)
    if _check_rate > 0:
        allowed, report = _allow(_throttle_key(where))
        if report is not None:
            _log.info("%s", report)
        if not allowed:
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
# 字段直接标成 TypedDict，校验会对合法内容报错。
#
# 解法：字段仍存 ``dict[str, Any]``（保留未知键、不重建），另用下面两个函数
# 把「TypedDict 原类型」当作**契约**做「已知键宽容」校验：
#
# - ``is_meta(value, schema) -> TypeGuard[T]``：返回 ``bool``（运行时），
#   标注 ``TypeGuard[T]`` 供静态检查器把 ``value`` 窄化为 ``T``。不带
#   ``schema``（或带 ``dict``）时退化为「任意 dict 形态」，恒真。
# - ``meta_errors(value, schema) -> list[str]``：同上但返回具体问题列表
#   （空表示通过），便于边界处记日志 / 翻成错误响应。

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
