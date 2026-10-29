# -*- coding: utf-8 -*-
"""受限 ``__import__``：只认名单里的模块。

名单是一棵树，形态与 ``server.debug.proxied`` 一致，但语义是「模块可达性」：

- 对象               只放行下列子模块 / 属性；
- 字符串             读模块上同名属性的名字数组（宿主模块的 ``__safe__``）；
- 字符串数组         逐个名字放行。

没有「整模块放行」：模块命名空间里的子模块（``calendar.sys``、``json.codecs``）
是插件逃逸的现成梯子，所以名字必须逐个落地。求值出的名字里凡是值是模块对象
的，运行期再过滤一次。

任何一段不在名单里就抛 ``ImportError`` 并列出本层可用项，不给「静默返回
None」的机会。
"""
from __future__ import annotations

import importlib
import types
from dataclasses import dataclass
from types import MappingProxyType
from typing import (Any, Iterable, Mapping, Optional, Protocol,
                    runtime_checkable)

from .namespace import ESCAPE_ATTRS, _SAFE_DUNDER

#: 编译期特性模块，import 它只影响代码生成，不提供任何运行期能力。
_FUTURE = "__future__"

#: 名单里永远不放开的名字（与运行期黑名单同源）。
_DENY = frozenset(ESCAPE_ATTRS) - _SAFE_DUNDER


def _deny(name: str) -> AttributeError:
    return AttributeError(
        f"沙箱不允许访问 {name!r}：它能把真实命名空间带回受限代码")


@dataclass(frozen=True)
class Rule:
    """一条模块树规则。"""

    children: Mapping[str, "Rule"] | None = None
    names: frozenset[str] | None = None
    source: str | None = None      # 字符串规则：模块上的属性名（__safe__ / __all__）

    @property
    def is_leaf(self) -> bool:
        return self.names is not None or self.source is not None


def freeze(tree: Mapping[str, Any] | None) -> Mapping[str, Rule]:
    """把配置树冻结成 ``{模块名: Rule}``；非法值直接抛 ``ValueError``。

    这是模块树的**唯一**校验入口：配置字段与 ``plugin.json`` 的解析都走它，
    免得同一个语义（对象 / 名称来源 / 名字数组）被实现两遍、口径跑偏。
    """
    if tree is None:
        return MappingProxyType({})
    if not isinstance(tree, Mapping):
        raise ValueError(f"模块名单必须是对象，得到 {type(tree).__name__}")
    for key in tree:
        if not isinstance(key, str) or not key.isidentifier():
            raise ValueError(f"{key!r} 不是合法的模块名")
    return MappingProxyType(
        {str(key): _freeze_rule(value, str(key)) for key, value in tree.items()})


def _freeze_rule(value: Any, where: str) -> Rule:
    if isinstance(value, Mapping):
        if not value:
            raise ValueError(
                f"{where} 不能是空对象：请列出子模块 / 属性名")
        children: dict[str, Rule] = {}
        for k, v in value.items():
            name = str(k)
            if not name.isidentifier():
                raise ValueError(f"{where}.{name} 不是合法的属性名")
            children[name] = _freeze_rule(v, f"{where}.{name}")
        return Rule(children=MappingProxyType(children))
    if isinstance(value, str):
        if not value.isidentifier():
            raise ValueError(
                f"{where} 的名称来源必须是不含点号的属性名，得到 {value!r}")
        return Rule(source=value)
    if isinstance(value, (list, tuple)):
        if not value:
            raise ValueError(f"{where} 不能是空数组")
        names = frozenset(_check_name(item, where) for item in value)
        return Rule(names=names)
    raise ValueError(
        f"{where} 必须是对象 / 属性名字符串 / 名字数组，"
        f"得到 {type(value).__name__}")


def _check_name(name: Any, where: str) -> str:
    if not isinstance(name, str) or not name.isidentifier():
        raise ValueError(f"{where} 里的 {name!r} 不是合法名字")
    if name in _DENY:
        raise ValueError(f"{where} 里的 {name!r} 是沙箱禁止的名字")
    return name


def _module_attr(module: Any, name: str) -> Any:
    """读模块 ``__dict__`` 里的名字，绕开模块级 ``__getattr__`` 的副作用。"""
    return getattr(module, "__dict__", {}).get(name)


def _names_for(rule: Rule, module: Any, where: str) -> frozenset[str]:
    """把 ``source`` 规则求值成名字集合。

    两种来源都要过一遍「值是模块对象的名字不要」：``calendar.sys`` /
    ``json.codecs`` 就是这么进来的。
    """
    if rule.names is not None:
        return frozenset(
            name for name in rule.names
            if not isinstance(_module_attr(module, name), types.ModuleType))
    if rule.source is None:
        # 纯子模块节点：本层只放 children，没有直接属性。
        return frozenset()
    values = getattr(module, rule.source, None)
    if not isinstance(values, (list, tuple, frozenset)):
        raise ImportError(
            f"{where} 声明了名称来源 {rule.source!r}，但模块上没有这个列表；"
            f"请在模块里写 __safe__ = [...]")
    return frozenset(
        name for name in values
        if isinstance(name, str) and name not in _DENY
        and not isinstance(_module_attr(module, name), types.ModuleType))


class ModuleView:
    """受限模块视图：只暴露规则允许的名字。"""

    __slots__ = ("_path", "_module", "_rule", "_loader", "_names")

    def __init__(self, path: str, module: Any, rule: Rule, *,
                 loader: "ModuleLoader | None" = None) -> None:
        object.__setattr__(self, "_path", path)
        object.__setattr__(self, "_module", module)
        object.__setattr__(self, "_rule", rule)
        object.__setattr__(self, "_loader", loader)
        object.__setattr__(self, "_names", _names_for(rule, module, path))

    # -- 守卫 ---------------------------------------------------------- #

    def __getattribute__(self, name: str) -> Any:
        if name.startswith("_") and name not in _SAFE_DUNDER:
            raise _deny(name)
        return object.__getattribute__(self, name)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") and name not in _SAFE_DUNDER:
            raise _deny(name)
        rule = object.__getattribute__(self, "_rule")
        module = object.__getattribute__(self, "_module")
        path = object.__getattribute__(self, "_path")
        loader = object.__getattribute__(self, "_loader")
        names = object.__getattribute__(self, "_names")

        if name in names:
            value = getattr(module, name)
            if isinstance(value, types.ModuleType):
                # 名单里写了模块名也不给：``calendar.sys`` 就是这一步的梯子。
                raise ImportError(
                    f"{path}.{name} 是模块对象，不在可放行范围内")
            return value
        children = rule.children or {}
        if name in children:
            child_rule = children[name]
            sub = getattr(module, name, None)
            if sub is None and loader is not None:
                sub = loader.load(f"{path}.{name}")
            return ModuleView(f"{path}.{name}", sub, child_rule,
                              loader=loader)
        if loader is not None:
            loaded = loader.try_load(f"{path}.{name}")
            if loaded is not None:
                return loaded
        available = "、".join(sorted(set(names) | set(children))) or "（无）"
        # 抛 ImportError 而不是 AttributeError：CPython 的 IMPORT_FROM 会把
        # AttributeError 重新包装成 ``cannot import name ... from '<unknown
        # module name>'``，丢掉这里的可用项提示。
        raise ImportError(f"{path} 没有 {name!r}；本层可用：{available}")

    # -- 元信息 -------------------------------------------------------- #

    def __repr__(self) -> str:
        return f"<Proxied {object.__getattribute__(self, '_path')}>"

    def __dir__(self) -> list[str]:
        rule = object.__getattribute__(self, "_rule")
        names = object.__getattribute__(self, "_names")
        return sorted(set(names) | set(rule.children or {}))


@runtime_checkable
class ModuleLoader(Protocol):
    """插件模块加载器协议，由 :class:`src.sandbox.loader.PluginModuleLoader` 实现。"""

    def load(self, dotted: str) -> Any: ...

    def try_load(self, dotted: str) -> Any | None: ...

    def import_relative(self, package: str, name: str, level: int,
                        fromlist: Any) -> Any: ...


class SandboxImporter:
    """可调用对象，充当受限命名空间里的 ``__import__``。"""

    def __init__(self, tree: Mapping[str, Any] | None, *,
                 loader: ModuleLoader | None = None) -> None:
        self.tree: Mapping[str, Rule] = freeze(tree)
        self.loader: Optional[ModuleLoader] = loader

    # -- __import__ 协议 ----------------------------------------------- #

    def __call__(self, name: str, globals: Mapping[str, Any] | None = None,
                 locals: Mapping[str, Any] | None = None,
                 fromlist: Any = (), level: int = 0) -> Any:
        if fromlist and "*" in fromlist:
            raise ImportError("不支持 import *")
        if level:
            return self._relative(name, globals, fromlist, level)
        if not name or any(not part.isidentifier() for part in name.split(".")):
            raise ImportError(f"模块名不合法：{name!r}")
        parts = name.split(".")
        if parts[0] == _FUTURE:
            return importlib.import_module(_FUTURE)

        root = parts[0]
        rule = self.tree.get(root)
        if rule is None:
            return self._plugin_import(name, fromlist)

        module = importlib.import_module(root)
        node: Rule = rule
        path = root
        for depth, part in enumerate(parts[1:], start=2):
            children = node.children or {}
            if part not in children:
                if node.is_leaf:
                    raise ImportError(
                        f"{'.'.join(parts[:depth - 1])} 是名单终点，"
                        f"不能再取 {part}")
                raise ImportError(self._missing(f"{path}.{part}"))
            node = children[part]
            path = f"{path}.{part}"
            sub = getattr(module, part, None)
            module = sub if sub is not None else importlib.import_module(path)

        if fromlist:
            return ModuleView(path, module, node, loader=self.loader)
        # import a.b 只绑定根名：返回根视图（与 CPython 语义一致）。
        if path == root:
            return ModuleView(root, module, node, loader=self.loader)
        root_node = self.tree[root]
        return ModuleView(root, importlib.import_module(root), root_node,
                          loader=self.loader)

    # -- 内部 ---------------------------------------------------------- #

    def _plugin_import(self, name: str, fromlist: Any) -> Any:
        """树里没有的根：只可能是插件自己的模块，交给 loader 受限加载。"""
        if self.loader is None:
            raise ImportError(self._missing(name))
        module = self.loader.try_load(name)
        if module is None:
            raise ImportError(self._missing(name))
        for item in (fromlist or ()):
            if isinstance(item, str) and item != "*":
                sub = self.loader.try_load(f"{name}.{item}")
                if sub is not None:
                    setattr(module, item, sub)
        if fromlist:
            return module
        return self.loader.load(name.split(".", 1)[0])

    def _relative(self, name: str, globals: Mapping[str, Any] | None,
                  fromlist: Any, level: int) -> Any:
        if self.loader is None:
            raise ImportError("沙箱不支持相对导入")
        package = ""
        if globals:
            package = str(globals.get("__package__") or "")
        return self.loader.import_relative(package, name, level, fromlist)

    def _missing(self, dotted: str) -> str:
        roots = "、".join(sorted(self.tree)) or "（无）"
        return (f"{dotted} 不在 sandbox.proxied 名单里；"
                f"可导入的根：{roots}。"
                f"插件可在 plugin.json 的 sandbox.requires 里申请额外模块。")


__all__ = ["ModuleLoader", "ModuleView", "Rule", "SandboxImporter", "freeze"]
