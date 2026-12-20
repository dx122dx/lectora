# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""图片字节原语：magic 判型、缓存命名、落盘与 ``data:`` 解码。

这些规则被下载队列、插件（``save_image``）与 webview 共用，各写一份就会在
「同一个字节流被判成两种类型」上分叉。
"""
from __future__ import annotations

import base64
import threading
import urllib.parse
from pathlib import Path
from typing import Optional

from lectora.utils.text import short_digest

MAX_IMAGE_BYTES = 20 * 1024 * 1024

#: 已知图片后缀 → 规范后缀（扩展名归一）。
_EXT_MAP = {
    ".jpg": ".jpg", ".jpeg": ".jpg", ".png": ".png", ".gif": ".gif",
    ".webp": ".webp", ".svg": ".svg", ".bmp": ".bmp", ".ico": ".ico",
}


def is_http_url(u: str) -> bool:
    """是否为下载队列处理的 http(s) URL（其余 scheme 不进队列）。"""
    low = (u or "").strip().lower()
    return low.startswith("http://") or low.startswith("https://")


def looks_like_image(data: bytes) -> bool:
    """按 magic number 粗判是否为图片字节。"""
    if not data:
        return False
    head = data[:16]
    return (
        head[:8] == b"\x89PNG\r\n\x1a\n"
        or head[:3] == b"\xff\xd8\xff"
        or head[:6] in (b"GIF87a", b"GIF89a")
        or (head[:4] == b"RIFF" and data[8:12] == b"WEBP")
        or head[:2] == b"BM"
        or head[:4] == b"\x00\x00\x01\x00"
        or b"<svg" in head.lower()
    )


def sniff_image_ext(data: bytes) -> str:
    """从 magic 推扩展名；未识别 → ``".img"``。"""
    head = data[:16]
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if head[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if head[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if b"<svg" in head.lower():
        return ".svg"
    if head[:2] == b"BM":
        return ".bmp"
    if head[:4] == b"\x00\x00\x01\x00":
        return ".ico"
    return ".img"


def image_cache_name(data: bytes, cache_key: str) -> Optional[str]:
    """cache 文件名（``<sha16><ext>``）；非图片 / 超限 → ``None``。

    命名规则只在这里出现一次：落盘（``save_image_bytes``）与 internal 层的
    ``open://assets/cache/<name>`` 必须指向同一个文件。
    """
    if not data or len(data) > MAX_IMAGE_BYTES:
        return None
    if not looks_like_image(data):
        return None
    ext = sniff_image_ext(data)
    return f"{short_digest(cache_key)}{ext}"


def save_image_bytes(assets_dir: Path | str,
                     data: bytes,
                     cache_key: str) -> Optional[str]:
    """把 ``data`` 落盘到 ``<assets_dir>/cache/{name}``。

    返回文件名（不含目录）；失败 / 非图片 / 超限 → ``None``。
    已存在同名文件 → 不重复写，直接返回文件名。
    """
    name = image_cache_name(data, cache_key)
    if not name:
        return None
    dest = Path(assets_dir) / "cache" / name
    if not dest.is_file():
        try:
            # 原子写（同 _download）：避免半截文件被当成有效缓存
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.parent / f".{dest.name}.{threading.get_ident()}.part"
            try:
                tmp.write_bytes(data)
                tmp.replace(dest)
            finally:
                tmp.unlink(missing_ok=True)
        except OSError:
            return None
    return name


def decode_data_uri(src: str) -> Optional[bytes]:
    """``data:<mime>[;base64],<payload>`` → bytes；非 base64 / 格式错误 → None。"""
    if not src or not src.startswith("data:"):
        return None
    head, sep, payload = src[5:].partition(",")
    if not sep or not head or not payload:
        return None
    if not head.endswith(";base64"):
        return None
    try:
        return base64.b64decode(payload, validate=False)
    except Exception:
        return None


def url_to_cache_name(url: str) -> Optional[str]:
    path_part = url.split("?", 1)[0].split("#", 1)[0]
    ext = Path(path_part).suffix.lower()
    ext = _EXT_MAP.get(ext, ".img")
    return f"{short_digest(url)}{ext}"


def quote_url(url: str) -> str:
    try:
        parts = urllib.parse.urlsplit(url)
        path = urllib.parse.quote(parts.path, safe="/%:@&=+$,;~*'()!-._")
        return urllib.parse.urlunsplit(parts._replace(path=path))
    except ValueError:
        return url


__all__ = ["MAX_IMAGE_BYTES", "is_http_url", "looks_like_image",
           "sniff_image_ext", "image_cache_name", "save_image_bytes",
           "decode_data_uri", "url_to_cache_name", "quote_url"]
