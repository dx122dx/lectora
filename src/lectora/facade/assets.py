# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""资源域：``assets/`` 下的读写。

路径首段决定物理区（``sources/<ns>:<name>/``、``plugins/<ns>/``、
``modules/<ns>:<name>/``、``shared/<name>/``、``cache/``、``local/``，其余
落 ``assets/`` 根）。读写共用同一个 origin —— 放行与否只取决于调用者 token
的权限模式（``open://`` / ``delete://`` / ``json://`` 都不在默认权限集里）。
"""
from __future__ import annotations

from typing import IO, Any, Optional

from lectora.typecheck import FreeDict
from lectora.utils.json_file import JsonFile
from lectora.utils.images import image_cache_name
from .base import Domain
from .errors import FacadeNotFound


def _rel(path: Any) -> str:
    return str(path or "").strip().lstrip("/")


class AssetsDomain(Domain):
    """assets 区的公开读写面。"""

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #

    def get(self, path: str) -> IO[bytes]:
        """以二进制句柄打开（文件类内容的统一形态；调用方负责关闭）。"""
        return self._call(f"get://assets/{_rel(path)}")

    def read(self, path: str, *, encoding: str = "utf-8") -> IO[str]:
        """以文本句柄打开（``read://``，强制 ``mode=r``）。"""
        return self._call(f"read://assets/{_rel(path)}", encoding=encoding)

    def open(self, path: str, *, mode: str = "rb",
             encoding: Optional[str] = None, buffering: Optional[int] = None,
             newline: Optional[str] = None) -> IO[Any]:
        """打开（含写模式）：父目录不存在时自动创建。"""
        params: dict[str, str | int] = {"mode": mode}
        if encoding is not None:
            params["encoding"] = encoding
        if buffering is not None:
            params["buffering"] = buffering
        if newline is not None:
            params["newline"] = newline
        return self._call(f"open://assets/{_rel(path)}", **params)

    def json(self, path: str) -> JsonFile:
        """dot-accessor 视图（文件不存在给空 ``{}``，写回靠 ``flush()``）。"""
        return self._call(f"json://assets/{_rel(path)}")

    def field(self, path: str, dot: str) -> Any:
        """取 JSON 文件的字段值（``file$dot``）。"""
        return self._call(f"get://assets/{_rel(path)}${dot}")

    def urls(self, path: str, *, rel: str = "") -> list[str]:
        """把 ``path`` 处的 base 列表拼成候选 URL（每项是目录前缀）。"""
        params = {"path": rel} if rel else {}
        return self._call(f"url-bases://assets/{_rel(path)}", **params)

    def exists(self, path: str) -> bool:
        """文件是否存在（只区分 not_found，其余失败照常抛）。"""
        try:
            handle = self.get(path)
        except FacadeNotFound:
            return False
        handle.close()
        return True

    # ------------------------------------------------------------------ #
    # 写
    # ------------------------------------------------------------------ #

    def delete(self, path: str, *, recursive: bool = False) -> FreeDict:
        """删除文件 / 目录（目录必须 ``recursive=True``）。"""
        params = {"recursive": "1"} if recursive else {}
        return self._call(f"delete://assets/{_rel(path)}", **params)

    def write_text(self, path: str, text: str, *,
                   encoding: str = "utf-8") -> None:
        """覆盖写入文本（父目录自动创建）。"""
        with self.open(path, mode="w", encoding=encoding) as f:
            f.write(text)

    def write_bytes(self, path: str, data: bytes) -> None:
        """覆盖写入字节（父目录自动创建）。"""
        with self.open(path, mode="wb") as f:
            f.write(data)

    def save_image(self, data: bytes, cache_key: str) -> Optional[str]:
        """把图片字节写进 ``assets/cache``，返回文件名。

        非图片 / 超限 → ``None``（不是错误，调用方按"没缓存"处理）；
        无权限 / IO 失败 → 抛 ``FacadeError``。
        """
        name = image_cache_name(data, cache_key)
        if not name:
            return None
        handle = self.open(f"cache/{name}", mode="wb")
        with handle as f:
            f.write(data)
        return name


__all__ = ["AssetsDomain"]
