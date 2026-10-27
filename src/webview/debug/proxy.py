# -*- coding: utf-8 -*-
"""配置驱动的只读对象代理：把 ``src.<模块路径>`` 逐级展开成可点访问。

名单来自 ``server.debug.proxied`` 的属性树。每个节点给出一份「可用名称」：

- 对象：键是属性名，值是该名字的下一层规则；
- 字符串：从该对象这个属性取名称数组（最常用 ``"__all__"``）；
- 字符串数组：直接列出名称。

名称出现在名单里就是终点，取值时解析成真实对象（模块 / 类 / 函数）。名字
不在名单里一律报错——调试控制台要能翻看内部实现，可达集就必须是写死在
配置里、审得清的一份。
"""
from __future__ import annotations

import importlib
from typing import Any, Mapping

# 代理根：既是注入到命名空间的名字，也是配置树的第一个键。
ROOT = "src"


def build(proxied: Mapping[str, Any] | None) -> SrcProxy:
    """按配置建根代理；没配 ``src`` 段时得到一个什么都不许点的空代理。"""
    tree: Any = proxied if isinstance(proxied, Mapping) else {}
    return SrcProxy((ROOT,), tree.get(ROOT, []))


class ProxiedNameError(LookupError):
    """名单外的名字 / 无法解析。

    刻意不继承 ``AttributeError``：RestrictedPython 的 ``_getattr_`` 是
    ``getattr(obj, name, None)``，AttributeError 会被吞成 ``None``——那就成了
    静默失败，比直接报错更难查。
    """


class SrcProxy:
    """一个尚未展开的限定名前缀。

    ``__getattr__`` 只看当前层的名单：名字还有下一层规则就返回下一个代理，
    是名单终点就解析成真实对象，其余报错并列出本层可用的名字。只读——调试时
    改到正在跑的进程对象是事故，不是特性。
    """

    __slots__ = ("path", "rule", "_kids")

    def __init__(self, path: tuple[str, ...] = (ROOT,),
                 rule: Any = ()) -> None:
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
        return SrcProxy((*self.path, name), sub)

    def __setattr__(self, name: str, value: Any) -> None:
        raise ProxiedNameError(f"{self._qualified} 是只读代理，不能赋值")

    # 下面两个供宿主侧（_type_name / help）用，故意以下划线开头：沙箱的
    # _getattr_ 会拒掉这类名字，用户在 REPL 里不会把它们当成配置项。
    @property
    def _qualified(self) -> str:
        """完整路径，如 ``src.webview.debug.repl``。"""
        return ".".join(self.path)

    def _names(self) -> list[str]:
        """本层可用的名字；``help()`` 只列这些。"""
        return sorted(self._children())

    def __dir__(self) -> list[str]:
        return self._names()

    def __repr__(self) -> str:
        return f"<Proxied {self._qualified}>"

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
        if isinstance(rule, Mapping):
            return dict(rule)
        if isinstance(rule, list):
            return dict.fromkeys(rule)
        if isinstance(rule, str):
            target = _resolve(self.path)
            names = getattr(target, rule, None)
            if not isinstance(names, (list, tuple)):
                raise ProxiedNameError(
                    f"{self._qualified} 没有 {rule}（名称来源必须是名称数组）")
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


__all__ = ["ProxiedNameError", "ROOT", "SrcProxy", "build"]
