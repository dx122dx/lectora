# -*- coding: utf-8 -*-
"""RestrictedPython 求值层：编译、执行、把结果降级成可安全 JSON 的文本。

语言层安全交给 RestrictedPython（属性/下标/写操作/解包/增量赋值都有官方
守卫）；这里只负责"把用户代码放进一个只有 Facade 与 WebApi 的命名空间"，
以及"别把不可序列化对象抛成 500"。

**执行超时**：命令跑在 daemon 线程里，超时后向该线程注入 ``_ExecTimeout``
（``PyThreadState_SetAsyncExc``）。异常在目标线程的下一个字节码边界抛出，
所以纯 Python 的死循环——包括自己调 ``sys.settrace(None)`` 的——会被真正
打断；阻塞在 C 调用（``time.sleep``、大数组运算、系统调用）里的代码没有
字节码可打断，只能放弃等待。
"""
from __future__ import annotations

import ctypes
import inspect
import io
import json
import operator
import threading
import warnings
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import Any, NamedTuple, Optional, TypedDict

from RestrictedPython.compile import (compile_restricted_eval,
                                      compile_restricted_exec)
from RestrictedPython.Eval import (default_guarded_getitem,
                                   default_guarded_getiter)
from RestrictedPython.Guards import (full_write_guard,
                                     guarded_iter_unpack_sequence,
                                     guarded_unpack_sequence, safe_builtins,
                                     safe_globals, safer_getattr)
from RestrictedPython.PrintCollector import PrintCollector

from ...content.library import ChildrenStream, SearchStream
from ...json_file import JsonFile
from ...resource.uri import Response
from .context import DebugContext
from .proxy import ProxiedNameError, Proxy, build, importer

_MAX_DEPTH = 4
_MAX_ITEMS = 50

# 往指定线程注入异常。ident 是 CPython 的 ``unsigned long``；返回值是命中的
# thread state 数（0 = 线程已退出，1 = 成功，>1 只在 ident 被复用时出现）。
# 两个原型各自 PYFUNCTYPE：共用 ``pythonapi`` 的属性会共享 argtypes。
_SET_ASYNC_EXC = ctypes.PYFUNCTYPE(ctypes.c_int, ctypes.c_ulong,
                                   ctypes.py_object)(
    ("PyThreadState_SetAsyncExc", ctypes.pythonapi))

# 撤销要传 NULL，py_object 原型表达不了。
_CLEAR_ASYNC_EXC = ctypes.PYFUNCTYPE(ctypes.c_int, ctypes.c_ulong,
                                     ctypes.c_void_p)(
    ("PyThreadState_SetAsyncExc", ctypes.pythonapi))

# 注入后等目标线程到达下一个字节码边界的时间（秒）。
_INTERRUPT_GRACE = 0.5

_MISSING = object()

_INPLACE = {
    "+=": operator.iadd,
    "-=": operator.isub,
    "*=": operator.imul,
    "/=": operator.itruediv,
    "//=": operator.ifloordiv,
    "%=": operator.imod,
    "**=": operator.ipow,
    "|=": operator.ior,
    "&=": operator.iand,
    "^=": operator.ixor,
    "<<=": operator.ilshift,
    ">>=": operator.irshift,
}


class ExecResult(TypedDict):
    """一次执行的完整回显；``value`` 与 ``stdout`` 都已经是文本。

    ``valueType`` 是返回值的类型限定名，语句没有返回值时为空串。
    """

    ok: bool
    stdout: str
    value: str
    valueType: str
    error: str


def _inplacevar(op: str, left: Any, right: Any) -> Any:
    try:
        return _INPLACE[op](left, right)
    except KeyError:
        raise ValueError(f"不支持的增量运算：{op}") from None


def new_globals() -> dict[str, Any]:
    """一套干净的执行命名空间：安全内建 + RestrictedPython 守卫。"""
    namespace: dict[str, Any] = dict(safe_globals)
    # 浅拷贝后 __builtins__ 仍指向共享的 safe_builtins；换成副本才能在会话里
    # 注入受限 __import__ 而不污染别的命名空间。
    namespace["__builtins__"] = dict(safe_builtins)
    namespace.update({
        "_getattr_": safer_getattr,
        "_getitem_": default_guarded_getitem,
        "_getiter_": default_guarded_getiter,
        "_iter_unpack_sequence_": guarded_iter_unpack_sequence,
        "_unpack_sequence_": guarded_unpack_sequence,
        "_write_": full_write_guard,
        "_print_": PrintCollector,
        "_inplacevar_": _inplacevar,
    })
    return namespace


_HELP_HINT = "提示：help() 列出命名空间；help(对象) 查看文档、方法与属性。"

# 每轮重新绑定的注入对象：它们不是"用户变量"，不该出现在会话变量列表里。
_INJECTED = frozenset({"ctx", "facade", "webapi", "get_ctx", "help", "src"})

# 成员一次最多列这么多，避免把巨量成员刷满整屏。
_ATTR_LIMIT = 80


def _help(store: dict[str, Any], ctx: DebugContext, *targets: Any) -> str:
    """``help()`` 的实现：无参列命名空间，有参逐个描述对象。"""
    if targets:
        return "\n\n".join(_describe(target) for target in targets)
    return _namespace(store, ctx)


def _namespace(store: dict[str, Any], ctx: DebugContext) -> str:
    summary = ctx.summary()
    lines = [f"当前上下文：{summary['name']}"
             f"（{summary['kind']} · {summary['prefix']}）", ""]
    variables = {
        name: value for name, value in store.items()
        if not name.startswith("_") and name not in _INJECTED
        # 被用户同名覆盖的内建算用户变量（否则看不见）
        and (name not in safe_globals or store[name] is not safe_globals[name])
    }
    lines.append(f"会话变量（{len(variables)}）：")
    if variables:
        lines.extend(f"  {name} = {_oneline(variables[name])}"
                     for name in sorted(variables))
    else:
        lines.append("  （无）")
    lines.append("")
    lines.append("注入对象：ctx（当前上下文）、facade（门面）、"
                 "webapi（本机接口）、get_ctx('名称')（取另一个已注册上下文）、"
                 "src（按 server.debug.proxied 下钻的内部对象）")
    lines.append("import 只能进 server.debug.proxied 名单里的根，"
                 "from … import … 取的名字同样过名单。")
    builtins_ = sorted(name for name in safe_globals
                       if not name.startswith("_"))
    lines.append(f"可用内建（{len(builtins_)}）：")
    for start in range(0, len(builtins_), 6):
        lines.append("  " + "、".join(builtins_[start:start + 6]))
    lines.append(_HELP_HINT)
    return "\n".join(lines)


def _type_name(value: Any) -> str:
    """类型的限定名。

    模块 / 类 / 函数报自身标识（与 repr 同形，但不带来源路径与内存地址）；
    其余报类型全名：内置类型用短名，其余带模块前缀。
    """
    if isinstance(value, Proxy):
        try:
            return f"(Proxied) {_type_name(value._target())}"
        except ProxiedNameError as exc:
            return f"(Proxied) <无法解析：{exc}>"
    if inspect.ismodule(value):
        return f"<module {value.__name__!r}>"
    if inspect.isclass(value):
        return f"<class {_qualified(value)!r}>"
    if inspect.isfunction(value):
        return f"<function {value.__name__}>"
    if inspect.isbuiltin(value):
        return f"<built-in function {value.__name__}>"
    return _qualified(type(value))


def _qualified(value: Any) -> str:
    """类的限定名：内置类用短名，其余带模块前缀。"""
    if value.__module__ == "builtins":
        return value.__qualname__
    return f"{value.__module__}.{value.__qualname__}"


class _Members(NamedTuple):
    """help 的成员分组：类 / 方法 / 属性 / 其它可调用对象。"""

    classes: list[str]
    methods: list[str]
    attrs: list[str]
    callables: list[str]
    hidden: int


def _describe(target: Any) -> str:
    if isinstance(target, Proxy):
        # 代理只是路径：类型/签名/文档照真实对象，成员只遍历名单。
        try:
            real: Any = target._target()
        except ProxiedNameError as exc:
            return f"类型：(Proxied) <无法解析：{exc}>"
        return _layout(real, "(Proxied) ", _proxied_members(target, real))
    if isinstance(target, DebugContext):
        summary = target.summary()
        return (f"DebugContext：{summary['name']}"
                f"（{summary['kind']} · {summary['prefix']}）\n"
                "  facade  门面：content / assets / config / fonts / external / tasks / tokens\n"
                "  webapi  以该上下文的 token 调本机 /api/*："
                'get(path, **query) / post(path, body)')
    return _layout(target, "", _members(target))


def _layout(target: Any, prefix: str, members: _Members) -> str:
    """help 正文：类型、签名、文档，然后是类 / 方法 / 属性 / 可调用对象。"""
    lines = [f"类型：{prefix}{_type_name(target)}"]
    signature = _signature(target)
    if signature:
        lines.append(f"签名：{signature}")
    doc = _doc_block(target)
    lines.extend(doc)
    for title, items in (("类", members.classes), ("方法", members.methods),
                         ("属性", members.attrs), ("可调用对象", members.callables)):
        if items:
            lines.append(f"{title}（{len(items)}）：")
            lines.extend(f"  {item}" for item in items)
    if members.hidden:
        lines.append(f"…（另有 {members.hidden} 个成员未列出）")
    if not signature and not doc and not any(
            (members.classes, members.methods, members.attrs, members.callables)):
        lines.append("没有可展示的文档或属性。")
    return "\n".join(lines)


def _signature(target: Any) -> str:
    if not callable(target):
        return ""
    try:
        # 模块多用 `from __future__ import annotations`，不 eval 会显示带引号的
        # 字符串注解；eval 失败（引用了沙箱外名字）再退回原样。
        return str(inspect.signature(target, eval_str=True))
    except Exception:  # noqa: BLE001 - 注解求值可能抛任意异常
        try:
            return str(inspect.signature(target))
        except (TypeError, ValueError):
            return ""


def _doc_lines(target: Any) -> list[str]:
    """原样保留文档的空行与缩进：help 是学 API 的入口，截断只会误导。"""
    raw = getattr(target, "__doc__", None)
    if not isinstance(raw, str):
        return []
    return raw.strip().splitlines()


def _doc_block(target: Any) -> list[str]:
    """文档段：非空行缩进两格，空行留空。"""
    doc = _doc_lines(target)
    if not doc:
        return []
    return ["文档："] + ["  " + line if line.strip() else "" for line in doc]


def _members(target: Any) -> _Members:
    """可访问成员分类：类 / 方法 / 属性 / 其它可调用对象。

    沙箱拒绝下划线开头，所以只看其余成员。
    """
    try:
        names = sorted(name for name in dir(target)
                       if not name.startswith("_"))
    except Exception:  # noqa: BLE001 - 个别对象的 dir 会抛
        return _Members([], [], [], [], 0)
    return _member_lines(names, lambda name: getattr(target, name))


def _proxied_members(proxy: Proxy, target: Any) -> _Members:
    """代理的成员只看名单：列出的名字都能点，名单外不出现在 help 里。"""
    return _member_lines(proxy._names(),
                         lambda name: getattr(target, name))


def _member_lines(names: list[str],
                  read: Callable[[str], Any]) -> _Members:
    """成员分类；取值失败（property 抛异常）落到属性列并标「不可读」。"""
    classes: list[str] = []
    methods: list[str] = []
    attrs: list[str] = []
    callables: list[str] = []
    for name in names[:_ATTR_LIMIT]:
        try:
            value = read(name)
        except Exception:  # noqa: BLE001 - property 可能抛
            attrs.append(f"{name}（不可读）")
            continue
        if inspect.isclass(value):
            classes.append(f"{name}{_signature(value)}")
        elif inspect.isroutine(value):
            methods.append(f"{name}{_signature(value)}")
        elif callable(value):
            callables.append(f"{name}{_signature(value)}")
        else:
            attrs.append(f"{name}: {_type_name(value)}")
    return _Members(classes, methods, attrs, callables,
                    len(names) - min(len(names), _ATTR_LIMIT))


def _get_ctx(contexts: Mapping[str, DebugContext], name: str) -> DebugContext:
    """按注册名取一个上下文；不动会话的当前上下文。"""
    try:
        return contexts[name]
    except KeyError:
        known = "、".join(sorted(contexts)) or "（无）"
        raise KeyError(f"没有名为 {name!r} 的上下文；可用：{known}") from None


def _oneline(value: Any, limit: int = 72) -> str:
    if isinstance(value, DebugContext):
        # ctx 的 repr 含明文 token，这里只报名字。
        return f"<DebugContext {value.name}>"
    text = " ".join(repr(value).split())
    return text if len(text) <= limit else text[:limit] + "…"


def run(source: str, ctx: DebugContext, store: dict[str, Any],
        contexts: Mapping[str, DebugContext], *,
        max_output: int, timeout: float,
        proxied: Mapping[str, Any] | None = None) -> ExecResult:
    """在会话命名空间里执行 ``source``；错误一律回文本，不向上抛。

    ``timeout`` 秒内没结束就向执行线程注入 ``_ExecTimeout`` 把它打断；只有
    阻塞在 C 调用里的代码打断不了，那时返回超时错误并放弃等待（daemon 线程，
    不阻塞进程退出）。``proxied`` 是代理名单：``src`` 的属性与 ``import`` 的根
    都受它约束。
    """
    if not source.strip():
        return _result(True, "", "", "")
    _bind(store, ctx, contexts, proxied)
    mode, code, syntax_error = _compile(source)
    if code is None:
        return _result(False, "", "", syntax_error)
    if timeout <= 0:
        return _evaluate(mode, code, store, max_output, timeout)
    return _run_guarded(mode, code, store, max_output, timeout)


def _run_guarded(mode: str, code: Any, store: dict[str, Any],
                 max_output: int, timeout: float) -> ExecResult:
    box: list[ExecResult] = []
    worker = threading.Thread(
        target=lambda: box.append(
            _evaluate(mode, code, store, max_output, timeout)),
        name="debug-exec", daemon=True)
    worker.start()
    worker.join(timeout)
    if not worker.is_alive():
        return box[0] if box else _result(False, "", "", "执行线程异常退出")
    _interrupt(worker)
    worker.join(_INTERRUPT_GRACE)
    if box:
        return box[0]
    return _result(False, "", "",
                   f"执行超时（{timeout:g} 秒）；当前调用阻塞在 C 调用里"
                   "（系统调用 / 大数组运算等），无法中断，已放弃等待。")


class _ExecTimeout(BaseException):
    """超时中断信号；不继承 Exception，用户代码的 except 不该吞掉它。"""


def _interrupt(worker: threading.Thread) -> None:
    """把 ``_ExecTimeout`` 送到执行线程。

    注入只在目标线程拿到 GIL 后、执行下一条字节码前生效，因此线程若整段卡在
    C 调用里就永远收不到它——那是超时唯一吃不掉的情况。
    """
    ident = worker.ident
    if ident is None or not worker.is_alive():
        return
    # 注入的是异常**类**：PyErr_SetObject 只接受类，消息由捕获处补。
    fired = _SET_ASYNC_EXC(ctypes.c_ulong(ident), _ExecTimeout)
    if fired > 1:
        # ident 被复用才会一次命中多个 thread state；撤销掉，宁可没打断也
        # 不要往无关线程里扔异常。
        _CLEAR_ASYNC_EXC(ctypes.c_ulong(ident), None)


def _evaluate(mode: str, code: Any, store: dict[str, Any],
              max_output: int, timeout: float) -> ExecResult:
    store.pop("_print", None)
    try:
        if mode == "eval":
            store["_print"] = PrintCollector(safer_getattr)
            value: Any = eval(code, store)  # noqa: S307 - 已过 RestrictedPython
        else:
            exec(code, store)  # noqa: S102 - 已过 RestrictedPython
            value = _MISSING
        stdout = _take_print(store)
        return _result(True, _clip(stdout, max_output),
                       _render(value, max_output), "",
                       "" if value is _MISSING else _type_name(value))
    except _ExecTimeout:
        return _result(False, _clip(_take_print(store), max_output), "",
                       f"执行超时（{timeout:g} 秒）")
    except BaseException as exc:  # noqa: BLE001 - 单条命令不应打崩请求线程
        return _result(False, _clip(_take_print(store), max_output), "",
                       _clip(_format_exc(exc), max_output))


# --------------------------------------------------------------------------- #
# 编译
# --------------------------------------------------------------------------- #

def _compile(source: str) -> tuple[str, Optional[Any], str]:
    """先按表达式编；不行再按语句编。返回 ``(mode, code, error)``。"""
    with warnings.catch_warnings():
        # RestrictedPython 会对"有 print 但从不读 _print"发 SyntaxWarning，
        # 这里只是探路编译，警告没有意义。
        warnings.simplefilter("ignore")
        evaluated = compile_restricted_eval(source, "<debug>")
        if evaluated.code is not None:
            return "eval", evaluated.code, ""
        executed = compile_restricted_exec(source, "<debug>")
        if executed.code is not None:
            return "exec", executed.code, ""
    return "exec", None, _format_syntax(executed.errors or evaluated.errors)


def _format_syntax(errors: Sequence[str]) -> str:
    text = "\n".join(str(err) for err in errors) or "无法编译"
    return f"SyntaxError: {text}"


# --------------------------------------------------------------------------- #
# 命名空间 / 打印采集
# --------------------------------------------------------------------------- #

def _bind(store: dict[str, Any], ctx: DebugContext,
          contexts: Mapping[str, DebugContext],
          proxied: Mapping[str, Any] | None = None) -> None:
    if not store:
        store.update(new_globals())
    # 每轮重新绑定：用户把 facade 赋成别的值也不会跨命令残留。
    store["ctx"] = ctx
    store["facade"] = ctx.facade
    store["webapi"] = ctx.webapi
    store["get_ctx"] = partial(_get_ctx, contexts)
    store["src"] = build(proxied)
    # import 语句只查 builtins 里的 __import__；每轮按当前名单重造，配置改了
    # 不用换会话也立即生效。
    namespace = store.get("__builtins__")
    if isinstance(namespace, dict):
        namespace["__import__"] = importer(proxied)
    # help 要看见会话命名空间，所以绑定当前 store（活引用）而不是无参函数。
    store["help"] = partial(_help, store, ctx)


def _take_print(store: dict[str, Any]) -> str:
    collector = store.pop("_print", None)
    if collector is None:
        return ""
    try:
        return str(collector())
    except Exception:  # pragma: no cover - 采集器不应失败
        return ""


def _result(ok: bool, stdout: str, value: str, error: str,
            value_type: str = "") -> ExecResult:
    return {"ok": ok, "stdout": stdout, "value": value,
            "valueType": value_type, "error": error}


def _format_exc(exc: BaseException) -> str:
    name = type(exc).__name__
    message = str(exc)
    return f"{name}: {message}" if message else name


# --------------------------------------------------------------------------- #
# 结果渲染
# --------------------------------------------------------------------------- #

def _render(value: Any, max_output: int) -> str:
    if value is _MISSING:
        return ""
    shown = _display(value, 0)
    if isinstance(shown, str):
        return _clip(shown, max_output)
    return _clip(
        json.dumps(shown, ensure_ascii=False, indent=2, default=str),
        max_output,
    )


def _clip(text: str, limit: int) -> str:
    if limit > 0 and len(text) > limit:
        return text[:limit] + f"\n…(已截断，共 {len(text)} 字符)"
    return text


def _display(value: Any, depth: int) -> Any:
    if depth > _MAX_DEPTH:
        return "…(层级过深)"
    if isinstance(value, Response):
        return {
            "kind": value.kind,
            "ok": value.ok,
            "uri": value.uri.raw if value.uri is not None else "",
            "data": _display(value.data, depth + 1),
        }
    if isinstance(value, JsonFile):
        return {
            "$json": str(value.path),
            "data": _display(value.data, depth + 1),
        }
    if isinstance(value, (ChildrenStream, SearchStream)):
        items: list[Any] = []
        for index, item in enumerate(value.items):
            if index >= _MAX_ITEMS:
                items.append("…(还有更多)")
                break
            items.append(_display(item, depth + 1))
        return {
            "$stream": True,
            "total": getattr(value, "total", None),
            "items": items,
        }
    if isinstance(value, io.IOBase):
        return {
            "$io": str(getattr(value, "name", "")),
            "closed": bool(value.closed),
        }
    if isinstance(value, bytes):
        return f"<bytes {len(value)}>"
    if isinstance(value, dict):
        shown: dict[str, Any] = {}
        for key, item in _head(value.items()):
            shown[str(key)] = _display(item, depth + 1)
        if len(value) > _MAX_ITEMS:
            shown["…"] = f"(还有 {len(value) - _MAX_ITEMS} 项)"
        return shown
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_display(item, depth + 1) for item in _head(value)]
        if len(value) > _MAX_ITEMS:
            items.append(f"…(还有 {len(value) - _MAX_ITEMS} 项)")
        return items
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return value
    return repr(value)


def _head(values: Any) -> list[Any]:
    """只取前 ``_MAX_ITEMS`` 个，避免把整棵大树搬进内存。"""
    return list(values)[:_MAX_ITEMS]


__all__ = ["ExecResult", "new_globals", "run"]
