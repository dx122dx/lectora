# -*- coding: utf-8 -*-
"""插件根：文件夹 / zip 的统一抽象。

- 文件夹：``pathlib.Path`` 直接读写；
- zip：``zipfile.Path`` 读取（不解压），``zipimport`` 加载模块；
- 对外接口完全一致，``loader.py`` / ``manifest.py`` / ``deps.py`` /
  ``trust.py`` 无需区分两种形式。

★ 同名顶层包隔离 + 每插件单例：
    多个插件可能都用 ``modules/`` 作为内部包（``modules/hello.py``、
    ``modules/pick.py``……）。``sys.modules["modules"]`` 只能存在一个；
    第二个插件 import ``modules.pick`` 会命中第一个的 ``modules/``，
    导致 ``ModuleNotFoundError``。

    解决方案：加载插件模块时，先把与本次顶层包同名的 ``sys.modules``
    条目**暂存移除**；加载完成后把本次加载的条目存进**按插件缓存的
    命名空间**，再从全局表移除、恢复暂存。这样：

    - 每个插件拿到自己的顶层包，互不干扰；
    - **同一插件的多个 ref 复用同一批模块对象**（``(entry, top_pkg)`` →
      命名空间缓存）—— 否则 ``modules.common`` 这种被多个模块共享的
      模块会被执行多份，节流表 / 锁 / 缓存等模块级状态全部分裂
      （审计 §3.5）。
"""
from __future__ import annotations

import importlib
import sys
import zipfile
import zipimport
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator, Iterator, Optional

from ..core.config import read_text_smart

_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".mypy_cache",
              ".ruff_cache", ".tox", ".eggs"}
_SKIP_FILES = {".DS_Store", "Thumbs.db"}
_SKIP_SUFFIX = (".pyc", ".pyo")

# 每插件的模块命名空间缓存：(entry, top_pkg) → {模块名: 模块对象}。
# 同一插件的多个 ref 必须复用同一批模块对象（见 _isolated_module_namespace）。
_PLUGIN_NS: dict[tuple[str, str], dict[str, Any]] = {}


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
                 inner: str = "") -> None:
        if (folder is None) == (zip_path is None):
            raise ValueError("必须且只能指定 folder 或 zip_path 之一")

        self.name = name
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
            return _import_from_folder(self._folder, dotted)
        assert self._zip_path is not None
        return _import_from_zip(self._zip_path, self._inner, dotted)


# --------------------------------------------------------------------------- #
# 路径 / zpath 工具
# --------------------------------------------------------------------------- #

def _norm_rel(rel: str) -> str:
    return "/".join(x for x in str(rel or "").replace("\\", "/").split("/")
                    if x and x != ".")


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
# 同名顶层包隔离
# --------------------------------------------------------------------------- #

@contextmanager
def _isolated_module_namespace(entry: str,
                               top_pkg: str) -> Generator[None, None, None]:
    """临时把 ``entry`` 加入 sys.path，并隔离 ``top_pkg`` 命名空间。

    进入时：
        - 把 ``entry`` 插到 sys.path[0]（若不存在）
        - 把 ``sys.modules`` 里所有 ``top_pkg`` 及其子模块**暂存移除**
        - 装入本插件已缓存的命名空间（同一插件复用同一批模块对象）
    退出时：
        - 从 sys.path 移除 ``entry``
        - 把本次加载的条目存回本插件的缓存，再从全局表移除
        - 恢复之前暂存的条目

    这样多个插件都能拥有自己的 ``modules/`` 而互不污染，同一插件的多个
    ref 也共享同一份模块级状态（节流 / 锁 / 缓存）。
    """
    added = entry not in sys.path
    if added:
        sys.path.insert(0, entry)
        importlib.invalidate_caches()

    cache = _PLUGIN_NS.setdefault((entry, top_pkg), {})
    stashed: dict[str, Any] = {}
    for key in list(sys.modules.keys()):
        if key == top_pkg or key.startswith(top_pkg + "."):
            stashed[key] = sys.modules.pop(key)
    sys.modules.update(cache)          # 复用本插件已加载的模块

    try:
        yield
    finally:
        if added:
            try:
                sys.path.remove(entry)
            except ValueError:
                pass
        # 把本次（首次）加载的条目存回本插件的命名空间缓存，
        # 再从全局表移除 —— 下次加载本插件仍拿到同一批对象，
        # 其它插件看不到它们。
        cache.clear()
        cache.update({k: m for k, m in sys.modules.items()
                      if k == top_pkg or k.startswith(top_pkg + ".")})
        for key in list(cache):
            sys.modules.pop(key, None)
        # 恢复暂存的旧条目
        sys.modules.update(stashed)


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

def _import_from_folder(root: Path, dotted: str) -> Any:
    """加载 ``root`` 下的 ``dotted`` 模块；隔离同名顶层包（详见模块 docstring）。"""
    entry = str(root)
    top = dotted.split(".", 1)[0]
    with _isolated_module_namespace(entry, top):
        return importlib.import_module(dotted)


def _import_from_zip(zip_path: Path, inner: str, dotted: str) -> Any:
    """通过 zipimport 加载 zip 内的模块；隔离同名顶层包。"""
    entry = str(zip_path) + (f"/{inner}" if inner else "")
    top = dotted.split(".", 1)[0]
    with _isolated_module_namespace(entry, top):
        try:
            return importlib.import_module(dotted)
        except ImportError as e:
            raise ImportError(
                f"zip 内未找到模块 {dotted!r}（{entry}）: {e}") from e


__all__ = ["PluginRoot"]