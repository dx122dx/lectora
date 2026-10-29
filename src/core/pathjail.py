# -*- coding: utf-8 -*-
"""受限路径对象与受控文件句柄：插件拿不到根，也拿不到宿主绝对路径。

真实路径存在**模块级注册表**里（弱引用键控，随对象回收），对象自身没有承载
路径的槽位；实例访问一律拒绝下划线名字，所以 `obj._real` 这类内部入口在
插件手里就是 `AttributeError`。宿主用 :func:`real_path` 取回真实路径；本模块
不在沙箱默认名单里（``src.core`` 只放行 types / retry / console / text），
插件连它都导入不到。

越界判定是两道：``path_jail.Jail``（规范化 + 符号链接解析 + ``..`` / 绝对路径
拒绝）与 :func:`src.core.paths.is_contained`（解析后包含性），任一道拒绝即拒绝。
"""

from __future__ import annotations

import os
import shutil
import weakref
from functools import lru_cache
from pathlib import Path
from typing import Any, IO, Iterator, Optional, Union

from .paths import has_dotdot, is_contained, norm_rel

_PathLike = Union[str, Path]

#: 构造凭据：只有本模块能发出 ``PathJail``，插件即便拿到 ``type(obj)`` 也造不出
#: 一个指向别处的实例。
_ROOT_KEY = object()

#: 对象 → ``(根, 相对路径)``。对象本身是弱键，回收即条目消失。
_ENTRIES: "weakref.WeakKeyDictionary[PathJail, tuple[Path, str]]" = (
    weakref.WeakKeyDictionary())

#: 受控句柄 → 真实句柄。``SafeHandle`` 同样不持有原始对象。
_HANDLES: "weakref.WeakKeyDictionary[SafeHandle, IO[Any]]" = (
    weakref.WeakKeyDictionary())

#: 句柄的展示标签（文件名、模式）。同样随对象回收。
_LABELS: "weakref.WeakKeyDictionary[SafeHandle, tuple[str, str]]" = (
    weakref.WeakKeyDictionary())

#: 允许的 open 模式字符：读、写、追加、独占、二进制、文本、更新。
_OPEN_CHARS = frozenset("rwaxbt+")


@lru_cache(maxsize=64)
def _jail(root_str: str) -> Any:
    """按根字符串缓存 ``Jail``：构造会规范化根路径，不必每次重算。"""
    from path_jail import Jail

    return Jail(root_str)


def _split_root(obj: "PathJail") -> tuple[Path, str]:
    try:
        return _ENTRIES[obj]
    except KeyError as exc:                       # 已被回收 / 非本模块构造
        raise RuntimeError("受限路径对象已失效") from exc


def _check_rel(rel: str) -> str:
    """拒绝绝对路径与 ``..``：写法的第一道闸，在拼接前就挡住。"""
    text = str(rel or "")
    if not text:
        return ""
    if text.startswith(("/", "\\")) or Path(text).is_absolute() \
            or Path(text).drive:
        raise PermissionError(f"只接受根内相对路径：{text!r}")
    if has_dotdot(text):
        raise PermissionError(f"路径不能包含 ..：{text!r}")
    return norm_rel(text)


def _real(obj: "PathJail") -> Path:
    root, rel = _split_root(obj)
    if not rel:
        return root
    try:
        got = Path(_jail(str(root)).join(rel))
    except (ValueError, OSError) as exc:
        raise PermissionError(f"路径越界：{rel!r}") from exc
    if not is_contained(got, root):
        raise PermissionError(f"路径越界：{rel!r}")
    return got


def _collect(obj: "PathJail", found: Iterator[Path]) -> list["PathJail"]:
    root, _rel = _split_root(obj)
    canonical = root.resolve()
    out: list[PathJail] = []
    for item in found:
        if not is_contained(item, root):           # 符号链接指到根外：不算命中
            continue
        try:
            out.append(make_jail(root, item.resolve()
                                 .relative_to(canonical).as_posix()))
        except (ValueError, OSError):
            continue
    return sorted(out)


def make_jail(root: _PathLike, rel: str = "") -> "PathJail":
    """宿主专用工厂：插件侧拿不到本模块，也就没有这个入口。"""
    return PathJail(root, rel, _key=_ROOT_KEY)


class PathJail:
    """只在某个根目录内活动的路径对象（插件视图）。

    构造只接受宿主给出的根（凭据由 :func:`make_jail` 携带）；此后所有操作都
    相对该根，越界即 ``PermissionError``。不实现 ``__fspath__``，``os`` /
    ``shutil`` 直接用它会 ``TypeError``。
    """

    __slots__ = ("__weakref__",)

    def __init__(self, root: _PathLike, rel: str = "", *,
                 _key: Optional[object] = None) -> None:
        if _key is not _ROOT_KEY:
            raise TypeError("PathJail 只能由宿主创建")
        root_path = Path(root)
        if not root_path.is_dir():
            raise NotADirectoryError(f"受限根不是目录：{root_path.name}")
        _ENTRIES[self] = (root_path, _check_rel(rel))

    def __getattribute__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return object.__getattribute__(self, name)

    # ------------------------------------------------------------------ #
    # 取值
    # ------------------------------------------------------------------ #
    @property
    def name(self) -> str:
        return Path(_split_root(self)[1] or ".").name

    @property
    def stem(self) -> str:
        return Path(_split_root(self)[1] or ".").stem

    @property
    def suffix(self) -> str:
        return Path(_split_root(self)[1] or ".").suffix

    @property
    def parent(self) -> "PathJail":
        root, rel = _split_root(self)
        parent = Path(rel).parent.as_posix()
        return make_jail(root, "" if parent == "." else parent)

    # ------------------------------------------------------------------ #
    # 拼接
    # ------------------------------------------------------------------ #
    def joinpath(self, *parts: _PathLike) -> "PathJail":
        root, rel = _split_root(self)
        merged = rel
        for part in parts:
            text = str(part)
            if Path(text).is_absolute() or Path(text).drive:
                raise PermissionError(f"只接受根内相对路径：{text!r}")
            merged = f"{merged}/{text}" if merged else text
        return make_jail(root, merged)

    def __truediv__(self, other: _PathLike) -> "PathJail":
        return self.joinpath(other)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, PathJail):
            return NotImplemented
        return _split_root(self)[1] < _split_root(other)[1]

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def exists(self) -> bool:
        return _real(self).exists()

    def is_file(self) -> bool:
        return _real(self).is_file()

    def is_dir(self) -> bool:
        return _real(self).is_dir()

    def iterdir(self) -> list["PathJail"]:
        root, rel = _split_root(self)
        out: list[PathJail] = []
        for item in _real(self).iterdir():
            child = make_jail(root, f"{rel}/{item.name}" if rel else item.name)
            if is_contained(_real(child), root):
                out.append(child)
        return sorted(out)

    def glob(self, pattern: str) -> list["PathJail"]:
        return _collect(self, _real(self).glob(pattern))

    def rglob(self, pattern: str) -> list["PathJail"]:
        return _collect(self, _real(self).rglob(pattern))

    # ------------------------------------------------------------------ #
    # 读写
    # ------------------------------------------------------------------ #
    def read_text(self, encoding: str = "utf-8",
                  errors: Optional[str] = None) -> str:
        return _real(self).read_text(encoding=encoding, errors=errors)

    def read_bytes(self) -> bytes:
        return _real(self).read_bytes()

    def write_text(self, data: str, encoding: str = "utf-8") -> int:
        return _real(self).write_text(data, encoding=encoding)

    def write_bytes(self, data: bytes) -> int:
        return _real(self).write_bytes(data)

    def open(self, mode: str = "rb") -> "SafeHandle":
        if not mode or set(mode) - _OPEN_CHARS:
            raise ValueError(f"不支持的模式：{mode!r}")
        raw = _real(self).open(mode)
        return SafeHandle(raw, self.name, mode)

    def save_stream(self, handle: Any) -> int:
        """把源句柄的内容流式写进本路径（不整块读入内存）。"""
        src = _raw_of(handle)
        with _real(self).open("wb") as dst:
            shutil.copyfileobj(src, dst, 64 * 1024)
            return dst.tell()

    def copy_to(self, dest: "PathJail") -> None:
        shutil.copyfile(_real(self), _real(dest))

    def hardlink_to(self, dest: "PathJail") -> None:
        os.link(_real(self), _real(dest))

    # ------------------------------------------------------------------ #
    # 目录操作
    # ------------------------------------------------------------------ #
    def mkdir(self, parents: bool = False, exist_ok: bool = False) -> None:
        _real(self).mkdir(parents=parents, exist_ok=exist_ok)

    def unlink(self, missing_ok: bool = False) -> None:
        _real(self).unlink(missing_ok=missing_ok)

    # ------------------------------------------------------------------ #
    # 展示：只有相对形式
    # ------------------------------------------------------------------ #
    def __str__(self) -> str:
        return _split_root(self)[1] or "."

    def __repr__(self) -> str:
        return f"PathJail({_split_root(self)[1]!r})"

    def __bool__(self) -> bool:
        return True


def _raw_of(handle: Any) -> IO[Any]:
    """取真实句柄：``SafeHandle`` 查注册表，其余原样返回（宿主用）。"""
    if isinstance(handle, SafeHandle):
        try:
            return _HANDLES[handle]
        except KeyError as exc:
            raise ValueError("文件句柄已关闭") from exc
    return handle


class SafeHandle:
    """受控文件句柄：转发读写方法，**不暴露** ``name`` 与底层对象。

    真实句柄存在注册表里，实例访问拒绝下划线名字；``repr`` 只含调用方给出的
    标签（通常是文件名），因此 ``f.name`` / ``f._raw()`` 两条路都走不通。
    """

    __slots__ = ("__weakref__",)

    def __init__(self, raw: IO[Any], label: str = "", mode: str = "") -> None:
        _HANDLES[self] = raw
        _LABELS[self] = (label, mode)

    def __getattribute__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return object.__getattribute__(self, name)

    def read(self, size: int = -1) -> Any:
        return _raw_of(self).read(size)

    def readline(self, size: int = -1) -> Any:
        return _raw_of(self).readline(size)

    def readlines(self, hint: int = -1) -> Any:
        return _raw_of(self).readlines(hint)

    def write(self, data: Any) -> Any:
        return _raw_of(self).write(data)

    def writelines(self, lines: Any) -> None:
        _raw_of(self).writelines(lines)

    def seek(self, offset: int, whence: int = 0) -> Any:
        return _raw_of(self).seek(offset, whence)

    def tell(self) -> int:
        return _raw_of(self).tell()

    def truncate(self, size: Optional[int] = None) -> int:
        raw = _raw_of(self)
        return raw.truncate(size) if size is not None else raw.truncate()

    def flush(self) -> None:
        _raw_of(self).flush()

    def close(self) -> None:
        try:
            raw = _HANDLES.pop(self)
        except KeyError:
            return
        closer = getattr(raw, "close", None)
        if closer is not None:
            closer()

    def readable(self) -> bool:
        return _raw_of(self).readable()

    def writable(self) -> bool:
        return _raw_of(self).writable()

    def seekable(self) -> bool:
        return _raw_of(self).seekable()

    @property
    def closed(self) -> bool:
        return self not in _HANDLES

    @property
    def mode(self) -> str:
        return _LABELS.get(self, ("", ""))[1]

    @property
    def size(self) -> int:
        """字节数；省得插件去碰 ``os.SEEK_END`` 之类的平台常量。"""
        raw = _raw_of(self)
        pos = raw.tell()
        raw.seek(0, os.SEEK_END)
        try:
            return raw.tell()
        finally:
            raw.seek(pos)

    def __iter__(self) -> "SafeHandle":
        return self

    def __next__(self) -> Any:
        return next(_raw_of(self))

    def __enter__(self) -> "SafeHandle":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    def __repr__(self) -> str:
        label = _LABELS.get(self, ("", ""))[0]
        return f"SafeHandle({label!r})"


def real_path(obj: Any) -> Path:
    """宿主专用：把受限对象还原成真实路径（其余入参按 ``Path`` 解释）。"""
    if isinstance(obj, PathJail):
        return _real(obj)
    return Path(obj)


__all__ = ["PathJail", "SafeHandle", "make_jail", "real_path"]
