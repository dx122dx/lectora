# -*- coding: utf-8 -*-
"""插件模块加载器：读源码 → 受限编译 → 受限命名空间执行。

和 ``importlib.import_module`` 的区别只有一处，但很关键：模块**源码**先过
:func:`src.sandbox.policy.compile_module`，执行时用的是
:func:`src.sandbox.namespace.build_namespace` 造的限制命名空间，``import``
也换成 :class:`src.sandbox.imports.SandboxImporter`。包语义、相对导入、
``sys.modules`` 的注册与回收都与普通 import 保持一致，这样插件代码不用改。

模块的 ``__file__`` 写成绝对路径，交给 ``PluginRoot.import_module`` 外层的
``_isolated_module_namespace`` 按落点回收——受限模块不会留在全局
``sys.modules`` 里。
"""
from __future__ import annotations

import importlib.abc
import importlib.util
import sys
import types
from pathlib import Path
from typing import Any, Iterable, Mapping

from .imports import SandboxImporter
from .namespace import build_namespace
from .policy import SandboxSyntaxError, compile_module


class _SourceLoader(importlib.abc.Loader):
    """只提供给 importlib / linecache 的元信息，不参与真实导入。

    没有它，模块缺 ``__spec__.loader``，``linecache`` 每次取 traceback 都会
    发 DeprecationWarning。
    """

    def __init__(self, source: str, filename: str, is_package: bool) -> None:
        self._source: str = source
        self._filename: str = filename
        self._is_package: bool = is_package

    def get_source(self, fullname: str) -> str:
        return self._source

    def get_filename(self, fullname: str) -> str:
        return self._filename

    def is_package(self, fullname: str) -> bool:
        return self._is_package

    def get_code(self, fullname: str) -> Any:
        raise ImportError("沙箱模块不能被 importlib 重新导入")


class PluginModuleLoader:
    """从插件根读源码、受限编译、按包语义缓存。"""

    def __init__(self, root: Any, *,
                 tree: Mapping[str, Any] | None = None,
                 allow: Iterable[str] = (),
                 printer: Any = None) -> None:
        self.root: Any = root
        self.importer: SandboxImporter = SandboxImporter(tree, allow=allow,
                                                         loader=self)
        self._printer_factory: Any = printer
        self._modules: dict[str, types.ModuleType] = {}

    # -- 对外 ---------------------------------------------------------- #

    def load(self, dotted: str) -> types.ModuleType:
        cached = self._modules.get(dotted)
        if cached is not None:
            return cached

        parent = ""
        if "." in dotted:
            parent, _, _leaf = dotted.rpartition(".")
            self.load(parent)          # 父包先就位

        rel = dotted.replace(".", "/")
        init_rel = f"{rel}/__init__.py"
        if self._exists(init_rel):
            source_rel, is_package = init_rel, True
        elif self._exists(f"{rel}.py"):
            source_rel, is_package = f"{rel}.py", False
        elif self._has_children(rel):
            return self._namespace_package(dotted)
        else:
            raise ImportError(
                f"插件内没有模块 {dotted!r}（找不到 {rel}.py 或 "
                f"{rel}/__init__.py）；相对导入/包名要与目录结构一致")
        source = self.root.read_text(source_rel)
        filename = self._abs_path(source_rel)
        code = compile_module(source, filename)

        loader = _SourceLoader(source, filename, is_package)
        module = types.ModuleType(dotted)
        module.__dict__.update(build_namespace(
            self.importer, printer=self._new_printer()))
        module.__dict__.update({
            "__name__": dotted,
            "__file__": filename,
            "__package__": dotted if is_package else parent,
            "__loader__": loader,
            "__spec__": importlib.util.spec_from_loader(
                dotted, loader, origin=filename),
        })
        module.__dict__["__builtins__"]["__name__"] = "builtins"

        sys.modules[dotted] = module
        try:
            exec(code, module.__dict__)
        except SandboxSyntaxError:
            sys.modules.pop(dotted, None)
            raise
        except Exception:
            sys.modules.pop(dotted, None)
            raise
        self._modules[dotted] = module
        if parent:
            setattr(self._modules[parent], dotted.rsplit(".", 1)[1], module)
        return module

    def try_load(self, dotted: str) -> types.ModuleType | None:
        try:
            return self.load(dotted)
        except (ImportError, OSError, KeyError, ValueError, SandboxSyntaxError):
            return None

    def import_relative(self, package: str, name: str, level: int,
                        fromlist: Any) -> types.ModuleType:
        parts = [p for p in package.split(".") if p] if package else []
        drop = max(level - 1, 0)
        if drop:
            parts = parts[:len(parts) - drop] if drop <= len(parts) else []
        base = ".".join(parts)
        if name:
            target = f"{base}.{name}" if base else name
            return self.load(target)
        if not base:
            raise ImportError("相对导入缺少 __package__，无法定位插件包")
        module = self.load(base)
        for item in (fromlist or ()):
            if not isinstance(item, str) or item == "*":
                continue
            sub = self.try_load(f"{base}.{item}")
            if sub is not None:
                setattr(module, item, sub)
        return module

    # -- 内部 ---------------------------------------------------------- #

    def _exists(self, rel: str) -> bool:
        try:
            return bool(self.root.is_file(rel))
        except (OSError, KeyError):
            return False

    def _has_children(self, rel: str) -> bool:
        """``rel`` 是不是一个没有 ``__init__.py`` 的命名空间包目录。"""
        prefix = f"{rel}/"
        try:
            return any(path.startswith(prefix)
                       for path, _data in self.root.iter_files())
        except (OSError, KeyError):
            return False

    def _namespace_package(self, dotted: str) -> types.ModuleType:
        """建一个只有 ``__path__`` 的包，交给后续子模块加载。"""
        module = types.ModuleType(dotted)
        module.__dict__.update({
            "__path__": [],
            "__package__": dotted,
            "__file__": self._abs_path(dotted.replace(".", "/")),
        })
        sys.modules[dotted] = module
        self._modules[dotted] = module
        if "." in dotted:
            parent, _, leaf = dotted.rpartition(".")
            parent_mod = self._modules.get(parent)
            if parent_mod is not None:
                setattr(parent_mod, leaf, module)
        return module

    def _abs_path(self, rel: str) -> str:
        folder = getattr(self.root, "folder", None)
        if isinstance(folder, Path):
            return str(folder / rel)
        zip_path = getattr(self.root, "_zip_path", None)
        if isinstance(zip_path, Path):
            inner = getattr(self.root, "_inner", "") or ""
            return str(zip_path) + (f"/{inner}/{rel}" if inner else f"/{rel}")
        return rel

    def _new_printer(self) -> Any:
        if self._printer_factory is None:
            return None
        try:
            return self._printer_factory()
        except TypeError:  # pragma: no cover - 允许直接传实例
            return self._printer_factory


__all__ = ["PluginModuleLoader"]
