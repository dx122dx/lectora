# -*- coding: utf-8 -*-
"""编译期策略：把 RestrictedPython 放宽到能跑真实插件，但保留硬边界。

默认策略会在编译期直接拒绝所有 ``_`` 开头的名字与属性，插件里
``self._cache``、``_books``、``__init__``、``__all__`` 一律过不去。这里改成
**「语法放行、运行期判定」**：

- 名字（变量 / 参数 / 函数 / 类 / import 别名）不再按下划线拦，只留
  ``__roles__`` 这个 Zope 残留；
- 属性访问不再按下划线拦，交给 :data:`src.sandbox.namespace.ESCAPE_ATTRS`
  在运行期判；
- ``INSPECT_ATTRIBUTES``（``f_globals`` / ``gi_frame`` 这类直接掏帧的对象）
  仍在编译期拒绝——它们在语法层就没有正当用途；
- ``import *``、``nonlocal``、``metaclass=`` 关键字继续拒绝。

注意：编译期放行不等于运行期放行。``obj.__class__`` 能编过，但取值时会被
``_getattr_`` 挡下。
"""
from __future__ import annotations

import ast
from typing import Any

from RestrictedPython.compile import compile_restricted_exec
from RestrictedPython.transformer import (INSPECT_ATTRIBUTES,
                                          RestrictingNodeTransformer,
                                          copy_locations)

#: 这些名字是执行底座本身，写进源码只会用来掏守卫，直接拒。
_FORBIDDEN_NAMES = frozenset({
    "__builtins__", "__import__", "__loader__", "__spec__", "__build_class__",
})


class SandboxSyntaxError(SyntaxError):
    """源码没有通过沙箱的编译期检查。"""


class SandboxPolicy(RestrictingNodeTransformer):
    """放宽版编译策略（见模块 docstring）。"""

    def check_name(self, node: Any, name: str | None,
                   allow_magic_methods: bool = False) -> None:
        if name is None:
            return
        if name.endswith("__roles__"):
            self.error(
                node,
                '"{0}" is reserved and may not be used.'.format(name))
        if name in _FORBIDDEN_NAMES:
            self.error(
                node,
                '"{0}" is part of the sandbox runtime and may not be '
                'referenced.'.format(name))

    def check_import_names(self, node: Any) -> Any:
        if getattr(node, "is_lazy", 0):
            # 3.15 的 lazy import 走 __lazy_import__，会绕过受控 __import__。
            self.error(node, "Lazy import statements are not allowed.")
        for name in node.names:
            if "*" in name.name:
                self.error(node, '"*" imports are not allowed.')
        # 别名不检查：_books / __future__ 这类名字由运行期导入器判定。
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> Any:
        """允许 ``x: int = 1``（插件里到处是带注解的赋值）。"""
        return self.node_contents_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> Any:
        """允许 ``self.count += 1``；属性目标由 ``_write_`` 代理读写。"""
        return self.node_contents_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> Any:
        """``a.b`` → ``_getattr_(a, "b")``，但不再按 ``_`` 前缀拦。"""
        if node.attr.endswith("__roles__"):
            self.error(
                node,
                '"{name}" is an invalid attribute name because it ends '
                'with "__roles__".'.format(name=node.attr))
        if node.attr in INSPECT_ATTRIBUTES:
            self.error(
                node,
                '"{name}" is a restricted name, that is forbidden to '
                'access in RestrictedPython.'.format(name=node.attr))
        if isinstance(node.ctx, ast.Load):
            node = self.node_contents_visit(node)
            new_node = ast.Call(
                func=ast.Name("_getattr_", ast.Load()),
                args=[node.value, ast.Constant(node.attr)],
                keywords=[])
            copy_locations(new_node, node)
            return new_node
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            node = self.node_contents_visit(node)
            new_value = ast.Call(
                func=ast.Name("_write_", ast.Load()),
                args=[node.value],
                keywords=[])
            copy_locations(new_value, node.value)
            node.value = new_value
            return node
        raise NotImplementedError(f"Unknown ctx type: {type(node.ctx)}")


def compile_module(source: str, filename: str = "<sandbox>") -> Any:
    """把插件源码编成沙箱代码对象；有错抛 :class:`SandboxSyntaxError`。"""
    result = compile_restricted_exec(
        source, filename=filename, policy=SandboxPolicy)
    if result.errors:
        raise SandboxSyntaxError("；".join(str(e) for e in result.errors))
    if result.code is None:  # pragma: no cover - 有 errors 时已返回
        raise SandboxSyntaxError("编译未产出代码对象")
    return result.code


__all__ = ["SandboxPolicy", "SandboxSyntaxError", "compile_module"]
