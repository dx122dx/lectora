# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""插件根：文件夹 / zip 的统一抽象。

- 文件夹：``pathlib.Path`` 直接读写；
- zip：``zipfile.Path`` 读取（不解压），``zipimport`` 加载模块；
- 对外接口完全一致，``loader.py`` / ``manifest.py`` / ``deps.py`` /
  ``trust.py`` 无需区分两种形式。

★ 按插件隔离模块命名空间 + 每插件单例：
    多个插件可能都用 ``modules/`` 作为内部包（``modules/hello.py``、
    ``modules/pick.py``……）。``sys.modules["modules"]`` 只能存在一个；
    第二个插件 import ``modules.pick`` 会命中第一个的 ``modules/``，
    导致 ``ModuleNotFoundError``。

    解决方案：加载插件模块时，先把**本插件已知顶层包**的 ``sys.modules``
    条目暂存移除、再装入本插件缓存的命名空间；加载完成后把**落点在本插件
    目录内**的模块（不论属于哪个顶层包）存回缓存、从全局表移除，最后恢复
    暂存。这样：

    - 每个插件拿到自己的顶层包，互不干扰；
    - **同一插件的多个 ref 复用同一批模块对象**（``entry`` → 命名空间
      缓存）—— 否则 ``modules.common`` 这种被多个模块共享的模块会被执行
      多份，节流表 / 锁 / 缓存等模块级状态全部分裂；
    - **插件内部的跨顶层包 import 也共享同一批对象**：插件同时有
      ``modules/`` 与 ``scripts/`` 时，``scripts/x.py`` 里的
      ``from modules import common`` 必须拿到与 ref 直取同一份
      ``modules.common``。若只按 ``(entry, top_pkg)`` 分桶，跨顶层包的
      import 会拿到第二份，且窗口内新导入的 ``modules.*`` 会被留在
      ``sys.modules`` 里泄漏出插件命名空间。
"""
from __future__ import annotations

import importlib
import sys
import zipfile
from contextlib import contextmanager
from types import ModuleType
from pathlib import Path
from typing import Any, Generator, Iterator, Optional

from lectora.utils.json import read_text_smart
from lectora.utils.paths import has_dotdot, is_contained, norm_rel

_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".mypy_cache",
              ".ruff_cache", ".tox", ".eggs"}
_SKIP_FILES = {".DS_Store", "Thumbs.db"}
_SKIP_SUFFIX = (".pyc", ".pyo")

class PluginModuleCache:
    """一次插件视图生命周期内的模块命名空间缓存。

    按**插件入口**（文件夹路径 / ``zip+内层前缀``）分桶：同一插件的所有 ref、
    以及插件内部的跨顶层包 import 都必须复用同一批模块对象。

    作用域归持有者而不是进程：插件改名 / 删除 / 重新发现后不该继续复用旧
    模块对象，``PluginView.reload()`` 会连同发现结果一起丢弃。
    """

    def __init__(self) -> None:
        self._namespaces: dict[str, dict[str, ModuleType]] = {}
        self._tops: dict[str, set[str]] = {}

    def clear(self) -> None:
        self._namespaces.clear()
        self._tops.clear()

    @contextmanager
    def isolated(self, entry: str, top_pkg: str) -> Generator[None, None, None]:
        """临时把 ``entry`` 加入 sys.path，并按插件隔离模块命名空间。

        进入时：
            - 把 ``entry`` 插到 ``sys.path[0]``（若不存在）
            - 把 ``sys.modules`` 里本插件已知顶层包的条目**暂存移除**
              （可能是别的插件 / site-packages 的同名包），再装入本插件的缓存
        退出时：
            - 把**落点在 entry 之内**的模块（不论属于哪个顶层包）存回本插件
              缓存，并从全局表移除
            - 恢复之前暂存的条目

        关键点是退出时**按落点**收，而不是按 ``top_pkg`` 前缀收：插件里
        ``from modules import common`` 这种跨顶层包 import 同样被收进本插件的
        缓存 —— 既保证下次复用同一批对象，也不把 ``modules.*`` 泄漏到
        ``sys.modules``。
        """
        added = entry not in sys.path
        if added:
            sys.path.insert(0, entry)
            importlib.invalidate_caches()

        namespace = self._namespaces.setdefault(entry, {})
        tops = self._tops.setdefault(entry, set())
        tops.add(top_pkg)

        stashed: dict[str, ModuleType] = {}
        for key in list(sys.modules.keys()):
            if key.split(".", 1)[0] in tops:
                stashed[key] = sys.modules.pop(key)
        sys.modules.update(namespace)      # 复用本插件已加载的模块

        try:
            yield
        finally:
            if added:
                try:
                    sys.path.remove(entry)
                except ValueError:
                    pass
            # 按落点收走本插件的一切（含窗口内新引入的其它顶层包），再从全局表
            # 移除 —— 下次加载本插件仍拿到同一批对象，其它插件看不到它们。
            namespace.clear()
            for key, mod in list(sys.modules.items()):
                if _belongs_to(mod, entry):
                    namespace[key] = mod
                    tops.add(key.split(".", 1)[0])
            for key in namespace:
                sys.modules.pop(key, None)
            sys.modules.update(stashed)


class PluginRoot:
    """一个插件的内容根。

    - ``PluginRoot(name, folder=...)``            → 文件夹形式
    - ``PluginRoot(name, zip_path=..., inner=...)`` → zip 形式

    ``inner`` 是 zip 内的顶层目录前缀（顶层下沉后的目录名）；
    ``""`` 表示 zip 根。
    """

    def __init__(self, name: str, *,
                 folder: Optional[Path] = None,
                 zip_path: Optional[Path] = None,
                 inner: str = "",
                 cache: Optional[PluginModuleCache] = None) -> None:
        if (folder is None) == (zip_path is None):
            raise ValueError("必须且只能指定 folder 或 zip_path 之一")

        self.name: str = name
        self._cache: PluginModuleCache = cache or PluginModuleCache()
        self._folder: Optional[Path] = None
        self._zip_path: Optional[Path] = None
        self._inner: str = ""
        self._zroot: Optional[zipfile.Path] = None

        if folder is not None:
            p = Path(folder).resolve()
            if not p.is_dir():
                raise NotADirectoryError(f"插件目录不存在: {p}")
            self._folder = p
        else:
            zp = Path(zip_path).resolve()          # type: ignore[arg-type]
            if not zp.is_file():
                raise FileNotFoundError(f"插件 zip 不存在: {zp}")
            if not zipfile.is_zipfile(zp):
                raise ValueError(f"不是合法的 zip：{zp}")
            self._zip_path = zp
            self._inner = _norm_rel(inner)
            self._zroot = _open_zroot(zp, self._inner)

    # ------------------------------------------------------------------ #
    # 诊断
    # ------------------------------------------------------------------ #

    def display_path(self) -> str:
        if self._folder is not None:
            return str(self._folder)
        suffix = f"!{self._inner}" if self._inner else "!"
        return f"{self._zip_path}{suffix}"

    @property
    def folder(self) -> Optional[Path]:
        """仅文件夹形式有值。"""
        return self._folder

    @property
    def zip_path(self) -> Optional[Path]:
        """仅 zip 形式有值。"""
        return self._zip_path

    @property
    def inner(self) -> str:
        """zip 内顶层目录（顶层下沉后）；文件夹形式恒为 ""。"""
        return self._inner

    @property
    def is_zip(self) -> bool:
        return self._zip_path is not None

    # ------------------------------------------------------------------ #
    # 只读访问
    # ------------------------------------------------------------------ #

    def read_bytes(self, rel: str) -> bytes:
        rel = _norm_rel(rel)
        if self._folder is not None:
            return (self._folder / rel).read_bytes()
        assert self._zroot is not None
        return _walk_zpath(self._zroot, rel).read_bytes()

    def read_text(self, rel: str) -> str:
        return read_text_smart(rel, self.read_bytes(rel))

    def read_file_within(self, rel: str, *, root_rel: str) -> bytes:
        """读取 ``root_rel`` 目录内的 ``rel``；拒绝 ``..``、绝对路径与符号链接逃逸。"""
        raw_rel = str(rel or "")
        raw_root = str(root_rel or "")
        if (not raw_rel or raw_rel.startswith(("/", "\\"))
                or raw_root.startswith(("/", "\\"))
                or has_dotdot(raw_rel) or has_dotdot(raw_root)):
            raise ValueError(f"资产路径非法：{rel!r}")
        rel_norm = norm_rel(raw_rel)
        root_norm = norm_rel(raw_root)
        if not rel_norm:
            raise ValueError(f"资产路径非法：{rel!r}")
        if self._folder is not None:
            base = (self._folder / root_norm).resolve()
            if not is_contained(base, self._folder):
                raise PermissionError(f"资产目录越界：{root_rel!r}")
            target = (base / rel_norm).resolve()
            if not is_contained(target, base):
                raise PermissionError(f"资产路径越界：{rel!r}")
            if not target.is_file():
                raise FileNotFoundError(rel)
            return target.read_bytes()
        combined = f"{root_norm}/{rel_norm}" if root_norm else rel_norm
        if not self.is_file(combined):
            raise FileNotFoundError(rel)
        return self.read_bytes(combined)

    def is_file(self, rel: str) -> bool:
        rel = _norm_rel(rel)
        if self._folder is not None:
            return (self._folder / rel).is_file()
        assert self._zroot is not None
        try:
            return _walk_zpath(self._zroot, rel).is_file()
        except (KeyError, zipfile.BadZipFile, OSError):
            return False

    def iter_files(self) -> Iterator[tuple[str, bytes]]:
        """遍历插件内所有文件（跳过缓存 / 系统文件）。

        产出 ``(rel_posix, bytes)``；不读目录条目。
        """
        if self._folder is not None:
            yield from _iter_files_folder(self._folder)
        else:
            assert self._zip_path is not None
            yield from _iter_files_zip(self._zip_path, self._inner)

    # ------------------------------------------------------------------ #
    # 模块 import
    # ------------------------------------------------------------------ #

    def import_module(self, dotted: str) -> Any:
        if self._folder is not None:
            return _import_from_folder(self._folder, dotted, self._cache)
        assert self._zip_path is not None
        return _import_from_zip(self._zip_path, self._inner, dotted, self._cache)


# --------------------------------------------------------------------------- #
# 路径 / zpath 工具
# --------------------------------------------------------------------------- #

def _norm_rel(rel: str) -> str:
    """rel 归一（唯一实现在 ``lectora.utils.paths.norm_rel``）。"""
    return norm_rel(rel)


def _open_zroot(zip_path: Path, inner: str) -> zipfile.Path:
    root = zipfile.Path(zip_path)
    if not inner:
        return root
    for part in inner.split("/"):
        root = root / part
    return root


def _walk_zpath(root: zipfile.Path, rel: str) -> zipfile.Path:
    p = root
    for part in rel.split("/"):
        p = p / part
    return p


# --------------------------------------------------------------------------- #
# 模块归属判定（PluginModuleCache.isolated 用）
# --------------------------------------------------------------------------- #

def _norm_origin(p: Any) -> str:
    """路径 / 模块来源归一成 posix 串（只在本模块内部比较用）。"""
    return str(p or "").replace("\\", "/").rstrip("/")


def _module_origin(mod: Any) -> str:
    """模块的落点：``__file__``；命名空间包（无 ``__file__``）退回 ``__path__``。"""
    f = getattr(mod, "__file__", None)
    if f:
        return _norm_origin(f)
    paths = getattr(mod, "__path__", None)
    if paths:
        try:
            return _norm_origin(next(iter(paths), ""))
        except TypeError:              # pragma: no cover - __path__ 不可迭代
            return ""
    return ""


def _belongs_to(mod: Any, entry: str) -> bool:
    """模块是否来自本插件。

    按**落点前缀**判定，文件夹与 zip 两种形态同口径（zip 形态的 entry 是
    ``<zip>/<inner>``，不是真实目录，所以这里不能用
    ``lectora.utils.paths.is_contained``：判的是 import 来源归属，不是文件系统包含性）。
    """
    origin = _module_origin(mod)
    base = _norm_origin(entry)
    return bool(origin) and (origin == base or origin.startswith(base + "/"))


# --------------------------------------------------------------------------- #
# 文件夹遍历
# --------------------------------------------------------------------------- #

def _iter_files_folder(folder: Path) -> Iterator[tuple[str, bytes]]:
    try:
        paths = sorted(folder.rglob("*"))
    except OSError:
        return
    for p in paths:
        if not p.is_file():
            continue
        rel_parts = p.relative_to(folder).parts
        if any(part in _SKIP_DIRS for part in rel_parts):
            continue
        if p.name in _SKIP_FILES:
            continue
        if p.suffix in _SKIP_SUFFIX:
            continue
        rel = p.relative_to(folder).as_posix()
        try:
            yield rel, p.read_bytes()
        except OSError:
            continue


# --------------------------------------------------------------------------- #
# zip 遍历：直接扫 namelist，避免递归 iterdir 重复扫描
# --------------------------------------------------------------------------- #

def _iter_files_zip(zip_path: Path, inner: str) -> Iterator[tuple[str, bytes]]:
    prefix = (inner + "/") if inner else ""
    try:
        zf = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile):
        return
    try:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir():
                continue
            if prefix and not name.startswith(prefix):
                continue
            rel = name[len(prefix):] if prefix else name
            if not rel:
                continue
            parts = rel.split("/")
            if any(p in _SKIP_DIRS for p in parts[:-1]):
                continue
            if parts[-1] in _SKIP_FILES:
                continue
            if parts[-1].endswith(_SKIP_SUFFIX):
                continue
            try:
                data = zf.read(info)
            except (OSError, zipfile.BadZipFile):
                continue
            yield rel, data
    finally:
        zf.close()


# --------------------------------------------------------------------------- #
# 模块 import
# --------------------------------------------------------------------------- #

def _import_from_folder(root: Path, dotted: str,
                        cache: PluginModuleCache) -> Any:
    """加载 ``root`` 下的 ``dotted`` 模块；隔离同名顶层包（详见模块 docstring）。"""
    entry = str(root)
    top = dotted.split(".", 1)[0]
    with cache.isolated(entry, top):
        return importlib.import_module(dotted)


def _import_from_zip(zip_path: Path, inner: str, dotted: str,
                     cache: PluginModuleCache) -> Any:
    """通过 zipimport 加载 zip 内的模块；隔离同名顶层包。"""
    entry = str(zip_path) + (f"/{inner}" if inner else "")
    top = dotted.split(".", 1)[0]
    with cache.isolated(entry, top):
        try:
            return importlib.import_module(dotted)
        except ImportError as e:
            raise ImportError(
                f"zip 内未找到模块 {dotted!r}（{entry}）: {e}") from e


__all__ = ["PluginRoot"]