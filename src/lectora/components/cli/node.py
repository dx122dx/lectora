# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""命令树节点：注册、parser 声明、执行下钻、身份声明。

一个节点 = 命令树的一层（``cli`` → ``sources`` → ``sources update``）。节点自己
声明 argparse 参数与帮助节，父节点把子节点挂成子命令；执行沿同一棵树下钻，
parser 与实际行为因此只有一份声明。

节点用装饰器注册到父节点，顺序即声明顺序（也就是帮助里的顺序）。注册表存在
各自类的 ``__dict__`` 里，避免所有子类共享同一张表。
"""
from __future__ import annotations

import argparse
from typing import (TYPE_CHECKING, Any, Callable, ClassVar, Iterable, Optional,
                    TypeVar, cast)

from lectora.components.security.component import SecurityComponent
from lectora.components.security import TokenKind
from lectora.core.session import SessionError

from .render import HelpSection

if TYPE_CHECKING:
    from lectora.components.config import AppConfig
    from lectora.components.security import TokenLike
    from lectora.core.session import Session

    from .api import Cli
    from .help import RichArgumentParser

_Node = TypeVar("_Node", bound="CommandNodeBase")

#: 子命令帮助末尾统一的「全局选项」段。
GLOBAL_OPTIONS = (
    "  [cyan]-cKEY=VALUE[/cyan]        配置覆盖（子命令前后均可）\n"
    "  [cyan]-DKEY=VALUE[/cyan]        引导键（root/data/type.*/config.file）\n"
    "  [cyan]--[/cyan]                 其后原样交给命令，不再解析保留参数"
)


def set_help(parser: "RichArgumentParser", blocks: tuple[HelpSection, ...],
             exit_hints: str, slug: str) -> None:
    """给命令的 parser 装入帮助节：自身块 + 全局选项 + 相关退出码。"""
    parser.help_blocks = [
        *blocks,
        HelpSection("全局选项", f"{slug}-global-options", GLOBAL_OPTIONS),
        HelpSection("相关退出码", f"{slug}-exit-codes", exit_hints),
    ]


class CommandNodeBase:
    """命令树节点。

    子类通过 :meth:`register` 挂到父节点上：

    ::

        @Cli.register("sources", help="查看 / 更新数据源")
        class SourcesCommandNode(CommandNodeBase):
            dest = "sources_cmd"

        @SourcesCommandNode.register("update", permissions=CLI_PERMISSIONS)
        class SourcesUpdateCommandNode(CommandNodeBase):
            ...
    """

    name: ClassVar[str] = ""
    """argparse 子命令名；根节点为空。"""

    help: ClassVar[str] = ""
    description: ClassVar[str] = ""

    dest: ClassVar[str] = ""
    """``add_subparsers`` 的 dest；省略时用 ``f"{name}_cmd"``。"""

    default_child: ClassVar[str] = ""
    """省略子命令时的默认动作（空 = 子命令必填）。"""

    sub_metavar: ClassVar[str] = "COMMAND"

    #: 把 ``-h/--help`` 交给命令自身处理（占位节点先把原始参数收齐再激活插件）。
    defer_help: ClassVar[bool] = False

    permissions: ClassVar[tuple[str, ...]] = ()
    """本节点要申请的身份权限；空 = 不使用身份（访问 ``_token`` 即报错）。"""

    help_blocks: ClassVar[tuple[HelpSection, ...]] = ()
    exit_hints: ClassVar[str] = ""

    def __init__(self, parent: "CommandNodeBase | None" = None) -> None:
        self.parent: Optional[CommandNodeBase] = parent
        self._own_token: Optional["TokenLike"] = None
        self.children: list[CommandNodeBase] = [
            cls(self) for cls in type(self).registered()]

    # ------------------------------------------------------------------ #
    # 注册
    # ------------------------------------------------------------------ #

    @classmethod
    def registered(cls) -> list["type[CommandNodeBase]"]:
        """本节点下已注册的子节点（按声明顺序）。"""
        return cls.__dict__.get("_children", [])

    @classmethod
    def register(cls, name: Optional[str] = None, *,
                 permissions: Iterable[str] = (),
                 help: str = "", description: str = ""
                 ) -> Callable[[type[_Node]], type[_Node]]:
        """把被装饰的节点类挂到本节点下。"""
        def decorator(node_cls: type[_Node]) -> type[_Node]:
            node_cls.name = name or node_cls.name
            node_cls.help = help or node_cls.help
            node_cls.description = description or node_cls.description
            if permissions:
                node_cls.permissions = tuple(permissions)
            kids = cls.__dict__.get("_children")
            if kids is None:
                kids = []
                setattr(cls, "_children", kids)
            kids.append(node_cls)
            return node_cls

        return decorator

    # ------------------------------------------------------------------ #
    # 环境
    # ------------------------------------------------------------------ #

    @property
    def root(self) -> "Cli":
        """树根（``Cli``）；节点自身不持有会话引用。"""
        node: CommandNodeBase = self
        while node.parent is not None:
            node = node.parent
        return cast("Cli", node)

    @property
    def path(self) -> str:
        """命令路径，如 ``sources/update``；用于身份名与帮助 slug。"""
        if self.parent is None or not self.parent.name:
            return self.name
        return f"{self.parent.path}/{self.name}"

    @property
    def session(self) -> "Session":
        return self.root.session

    @property
    def _token(self) -> "TokenLike":
        """本节点身份；首次访问时按 ``permissions`` 从最近的有身份祖先派生。

        未声明权限的节点不使用身份，访问即报错（fail-closed：命令若真的需要
        身份就必须显式声明，不能默默沿用父节点的全部能力）。
        """
        if self._own_token is not None:
            return self._own_token
        perms = type(self).permissions
        if not perms:
            raise SessionError(
                f"{type(self).__name__} 未声明 permissions，不使用身份")
        parent = self._parent_node()
        parent_path = parent.path
        relative = self.path[len(parent_path) + 1:] if parent_path else self.path
        token = self.session.get[SecurityComponent]().derive(
            parent._token, perms, kind=TokenKind.RUNTIME, name=relative,
            note=f"internal:component/cli/{self.path}")
        self._own_token = token
        return token

    def _parent_node(self) -> "CommandNodeBase":
        """最近一个有身份（或声明了权限）的祖先；逐层下传而非从根直接派生。"""
        node = self.parent
        while node is not None:
            if node._own_token is not None or type(node).permissions:
                return node
            node = node.parent
        raise SessionError("CLI 根节点没有可用身份")

    # ------------------------------------------------------------------ #
    # parser
    # ------------------------------------------------------------------ #

    @property
    def sub_dest(self) -> str:
        return self.dest or f"{self.name}_cmd"

    def add_arguments(self, parser: argparse.ArgumentParser,
                      config: Optional["AppConfig"] = None) -> None:
        """本节点自己的位置参数与选项（默认无）。

        ``config`` 只供需要配置默认值的节点使用（browse 的监听地址 / 端口）。
        """

    def build_parser(self, parser: argparse.ArgumentParser,
                     config: Optional["AppConfig"] = None) -> None:
        """声明本节点参数，再把已注册的子节点挂成子命令。"""
        rich = cast("RichArgumentParser", parser)
        self.add_arguments(parser, config)
        if self.parent is None:
            rich.help_blocks = list(self.help_blocks)
        elif self.help_blocks or self.exit_hints:
            set_help(rich, self.help_blocks, self.exit_hints,
                     self.path.replace("/", "-"))
        if not self.children:
            return
        sub = parser.add_subparsers(
            dest=self.sub_dest, required=not self.default_child,
            metavar=self.sub_metavar)
        if self.default_child:
            parser.set_defaults(**{self.sub_dest: self.default_child})
        for node in self.children:
            child = sub.add_parser(node.name, help=node.help,
                                   description=node.description,
                                   add_help=not node.defer_help)
            node.build_parser(child, config)

    # ------------------------------------------------------------------ #
    # 执行
    # ------------------------------------------------------------------ #

    def child(self, args: argparse.Namespace) -> "CommandNodeBase":
        """按解析结果取命中的子节点。"""
        name = str(getattr(args, self.sub_dest, "") or "")
        for node in self.children:
            if node.name == name:
                return node
        from .errors import fail
        from .exit import Exit

        fail(Exit.USAGE, f"未知命令：{name}")

    def run(self, args: argparse.Namespace) -> None:
        """执行本节点：有子节点则继续下钻，叶子节点实现具体逻辑。"""
        if self.children:
            self.child(args).run(args)
            return
        raise NotImplementedError(f"{type(self).__name__} 未实现 run")


__all__ = ["CommandNodeBase", "GLOBAL_OPTIONS", "set_help"]
