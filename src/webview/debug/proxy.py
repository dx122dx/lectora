# -*- coding: utf-8 -*-
"""配置驱动的只读对象代理：把 ``src.<模块路径>`` 逐级展开成可点访问。

名单来自 ``server.debug.proxied`` 的属性树，展开规则与插件沙箱共用
:func:`src.sandbox.imports.freeze` 的 ``Rule``：

- 对象：键是属性名，值是该名字的下一层规则；
- 字符串：从该对象这个属性取名称数组（最常用 ``"__all__"``）；
- 字符串数组：直接列出名称。

名称出现在名单里就是终点，取值时解析成真实对象（模块 / 类 / 函数）。名字
不在名单里一律报错——调试控制台要能翻看内部实现，可达集就必须是写死在
配置里、审得清的一份。

``import`` 走同一份名单：``importer()`` 造出的 ``__import__`` 只从这棵树里取
节点。``from X import Y`` 被 CPython 拆成 ``__import__(X, fromlist=('Y',))``
加一次 C 层 ``getattr``，返回代理后那次 ``getattr`` 就落进
``Proxy.__getattr__``，边界没有旁路。
"""
from __future__ import annotations

import importlib
from typing import Any, Callable, Mapping

from ...sandbox.imports import Rule, freeze

# 代理根：既是注入到命名空间的名字，也是配置树的第一个键。
ROOT = "src"

#: 空名单：什么都不许点（配置里没有 ``src`` 段时的默认）。
_EMPTY = Rule(names=frozenset())


def build(proxied: Mapping[str, Any] | None) -> "Proxy":
    """按配置建根代理；没配 ``src`` 段时得到一个什么都不许点的空代理。"""
    tree = freeze(proxied if isinstance(proxied, Mapping) else {})
    return Proxy((ROOT,), tree.get(ROOT, _EMPTY))


def importer(proxied: Mapping[str, Any] | None) -> Callable[..., Any]:
    """造受限 ``__import__``：只从 proxied 树里取节点，不碰标准导入系统。

    ``import X.Y`` 不真导入，只沿名单校验整条路径再返回根代理——Python 本来也
    只绑定根名，之后的 ``X.Y`` 是普通属性链，逐层过名单。``from X import Y``
    返回 ``X`` 的代理，CPython 的 ``IMPORT_FROM`` 对代理做 ``getattr``，取什么
    名字同样由名单决定。
    """
    tree = freeze(proxied if isinstance(proxied, Mapping) else {})
    roots = "、".join(sorted(tree)) or "（无）"

    def proxied_import(name: str, globals: Any = None, locals: Any = None,
                       fromlist: Any = (), level: int = 0) -> Any:
        if level:
            raise ImportError("不支持相对导入")
        if fromlist and "*" in fromlist:
            raise ImportError("不支持 import *")
        parts = name.split(".")
        if not name or not all(part.isidentifier() for part in parts):
            raise ImportError(f"模块名不合法：{name!r}")
        root = parts[0]
        if root not in tree:
            raise ImportError(
                f"{root} 不在 server.debug.proxied 名单里；可导入的根：{roots}")
        node: Any = Proxy((root,), tree[root])
        for depth, part in enumerate(parts[1:], start=2):
            if not isinstance(node, Proxy):
                raise ImportError(
                    f"{'.'.join(parts[:depth - 1])} 是名单终点，不能再取 {part}")
            try:
                node = getattr(node, part)
            except ProxiedNameError as exc:
                raise ImportError(str(exc)) from None
        if fromlist:
            return node
        return Proxy((root,), tree[root])

    return proxied_import


class ProxiedNameError(LookupError):
    """名单外的名字 / 无法解析。

    刻意不继承 ``AttributeError``：RestrictedPython 的 ``_getattr_`` 是
    ``getattr(obj, name, None)``，AttributeError 会被吞成 ``None``——那就成了
    静默失败，比直接报错更难查。
    """


class Proxy:
    """一个尚未展开的限定名前缀。

    ``__getattr__`` 只看当前层的名单：名字还有下一层规则就返回下一个代理，
    是名单终点就解析成真实对象，其余报错并列出本层可用的名字。只读——调试时
    改到正在跑的进程对象是事故，不是特性。
    """

    __slots__ = ("path", "rule", "_kids")

    def __init__(self, path: tuple[str, ...] = (ROOT,),
                 rule: Rule = _EMPTY) -> None:
        object.__setattr__(self, "path", tuple(path))
        object.__setattr__(self, "rule", rule)
        object.__setattr__(self, "_kids", None)

    def __getattr__(self, name: str) -> Any:
        # 下划线名走 AttributeError：那是探测协议的语义（沙箱的 _getattr_ 也已
        # 先拒一遍），别把它变成用户可见的报错。
        if name.startswith("_"):
            raise AttributeError(name)
        kids = self._children()
        if name not in kids:
            raise ProxiedNameError(_miss(self.path, name, kids))
        sub = kids[name]
        if sub is None:  # 名单终点：解析成真实对象
            return _resolve((*self.path, name))
        return Proxy((*self.path, name), sub)

    def __setattr__(self, name: str, value: Any) -> None:
        raise ProxiedNameError(f"{self._qualified} 是只读代理，不能赋值")

    # 下面几个供宿主侧（_type_name / help）用，故意以下划线开头：沙箱的
    # _getattr_ 会拒掉这类名字，用户在 REPL 里不会把它们当成配置项。
    @property
    def _qualified(self) -> str:
        """完整路径，如 ``src.webview.debug.repl``。"""
        return ".".join(self.path)

    def _target(self) -> Any:
        """本节点指向的真实对象；解析失败抛 ``ProxiedNameError``。"""
        return _resolve(self.path)

    def _names(self) -> list[str]:
        """本层可用的名字（``dir()`` 用）；名单外的一律报错。"""
        return sorted(self._children())

    def __dir__(self) -> list[str]:
        return self._names()

    def __repr__(self) -> str:
        """真实对象的 repr，前置 ``(Proxied)`` 标明这一层来自名单。"""
        try:
            target = self._target()
        except ProxiedNameError as exc:
            return f"(Proxied) <无法解析：{exc}>"
        return f"(Proxied) {target!r}"

    # ---- 名单展开 ------------------------------------------------------ #

    def _children(self) -> dict[str, Any]:
        """本层「名字 → 下一层规则（``None`` = 终点）」，按节点缓存。"""
        kids: dict[str, Any] | None = self._kids
        if kids is None:
            kids = self._expand()
            object.__setattr__(self, "_kids", kids)
        return kids

    def _expand(self) -> dict[str, Any]:
        rule = self.rule
        if rule.children is not None:
            return dict(rule.children)
        if rule.names is not None:
            return dict.fromkeys(rule.names)
        if rule.source is not None:
            target = _resolve(self.path)
            names = getattr(target, rule.source, None)
            if not isinstance(names, (list, tuple)):
                raise ProxiedNameError(
                    f"{self._qualified} 没有 {rule.source}（名称来源必须是名称数组）")
            return dict.fromkeys(n for n in names if isinstance(n, str))
        raise ProxiedNameError(f"{self._qualified} 的配置无效：{rule!r}")


def _resolve(path: tuple[str, ...]) -> Any:
    """按最长可导入前缀解析：``src.webview.debug.repl.run_code`` 逐段拆。

    先尝试整段当模块，失败再退一段，剩余段走 ``getattr``——这样模块、类、
    函数属性都能落到同一套规则上。
    """
    cause: Exception | None = None
    for cut in range(len(path), 0, -1):
        try:
            obj: Any = importlib.import_module(".".join(path[:cut]))
        except Exception as exc:  # noqa: BLE001 - 导入期可能抛任意异常
            cause = exc
            continue
        try:
            for name in path[cut:]:
                obj = getattr(obj, name)
        except AttributeError as exc:
            cause = exc
            continue
        return obj
    raise _unavailable(path, cause)


def _miss(path: tuple[str, ...], name: str,
          kids: Mapping[str, Any]) -> str:
    known = "、".join(sorted(kids)) or "（无）"
    return f"{'.'.join(path)} 没有 {name!r}；本层可用：{known}"


def _unavailable(path: tuple[str, ...],
                 cause: Exception | None) -> ProxiedNameError:
    text = f"{'.'.join(path)} 无法解析"
    if cause is not None:
        text += f"（{type(cause).__name__}: {cause}）"
    return ProxiedNameError(text)


__all__ = ["ProxiedNameError", "ROOT", "Proxy", "build", "importer"]
