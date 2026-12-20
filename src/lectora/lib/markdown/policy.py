# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""策略层：图片与链接「原文 → 可用目标」的解析。

md 层不认识 ``AssetStore`` / URI / 鉴权 —— 这些都通过注入的策略回调完成
（网页 stream、导出 offline、纯透传三种）。**鉴权仍在唯一入口**
``SecurityManager.check``（由 ``AssetStore.local(token)`` 内部触发），
策略只负责把结果翻译成渲染器需要的字符串。

约定（三者一致，供三个渲染器共用）：

    图片 ``resolve(src, alt)``:
        返回 URL      → 正常渲染 <img>
        返回 None     → **缺失**（渲染器出占位：HTML 的 img-missing /
                        docx 的「[图片：alt]」）
        返回 ""       → **丢弃**（空 src，不渲染任何东西）

    链接 ``rewrite(href, text)``:
        返回 ``(新 href, 附加属性 dict)``；不需要改动就原样返回 ``(href, {})``
"""
from __future__ import annotations

import html as _html
import urllib.parse
from typing import Any, Callable, Optional, Protocol

from lectora.utils.console import get_logger
from lectora.components.resource.uri import Parser
from lectora.utils.uri_classify import is_anchor, is_external
from lectora.components.security import TokenLike

_log = get_logger("markdown.policy")

__all__ = [
    "ImageResolver", "LinkPolicy",
    "passthrough_image", "stream_image", "offline_image",
    "PassthroughLinks", "LibraryLinks", "NullLinks", "null_link",
    "library_link_factory",
]


# =========================================================================== #
# 图片
# =========================================================================== #

class ImageResolver(Protocol):
    def __call__(self, src: str, alt: str = "") -> Optional[str]: ...


def passthrough_image(src: str, alt: str = "") -> Optional[str]:
    """纯透传：src 原样（空 src → 丢弃）。"""
    return str(src or "") if (src or "").strip() else ""


def stream_image(src: str, alt: str = "") -> Optional[str]:
    """网页渲染：**内部** src（assets / content）包装为 ``/api/internal?uri=``。

    其余（``data:`` / ``http(s)`` / ``mailto:`` / ``#anchor`` / 无 scheme …）
    一律原样，交给浏览器 —— 后端不代理，防 SSRF。**不下载、不查缓存**。
    """
    s = str(src or "")
    if not s.strip():
        return ""
    if Parser.parse(s).origin_type in ("assets", "content"):
        return "/api/internal?uri=" + urllib.parse.quote(s, safe="")
    return s


def offline_image(store: Any, token: Optional[TokenLike] = None,
                  *, allow_download: bool = True) -> ImageResolver:
    """导出渲染：``AssetStore.local`` 同步解析 → ``file://``；未命中 → None。

    - ``data:`` 保留内联（不落盘，WeasyPrint / EPUB 阅读器自行处理）；
    - ``store`` 为 None（无资源环境）时退化为纯透传。
    """
    def resolve(src: str, alt: str = "") -> Optional[str]:
        s = str(src or "")
        if not s.strip():
            return ""
        if s.lstrip().startswith("data:") or store is None:
            return s
        asset = store.local(s, token, allow_download=allow_download)
        if asset is None:
            _log.debug("offline_image 图片缺失 src=%s", s)
            return None
        return str(asset.as_file_url())

    return resolve


# =========================================================================== #
# 链接
# =========================================================================== #

class LinkPolicy(Protocol):
    def rewrite(self, href: str, text: str = "") -> tuple[str, dict[str, str]]: ...


class NullLinks:
    """不做任何改写（href 原样、无附加属性）。"""

    def rewrite(self, href: str, text: str = "") -> tuple[str, dict[str, str]]:
        return str(href or ""), {}


#: ``NullLinks`` 的单例（保持「拿一个策略对象就用」的写法简洁）
null_link = NullLinks()


class PassthroughLinks:
    """只把外链补上 ``target=_blank rel=noopener``（不改 href）。"""

    def rewrite(self, href: str, text: str = "") -> tuple[str, dict[str, str]]:
        raw = str(href or "")
        if is_external(raw):
            return raw, {"target": "_blank", "rel": "noopener"}
        return raw, {}


class LibraryLinks:
    """站内链接 / wiki 链接改写。

    四分支：

    1. 锚点（``#`` / ``mailto:`` / ``data:`` …）→ 原样；
    2. 外链（``http(s)`` / ``//``）→ 原 href + ``target`` / ``rel``；
    3. 站内链接命中 VFS → ``href="#"`` + ``data-vfs-path`` / ``data-vfs-kind``
       （前端 JS 据此跳转，是稳定协议）；
    4. 未命中且有 ``wiki_base`` / ``wiki_path`` → 拼成 wiki 绝对 URL
       + ``target`` / ``rel``。
    """

    def __init__(self, vfs: Any, md_path: str = "", *,
                 wiki_base: str = "", wiki_path: str = "") -> None:
        self._vfs: Any = vfs
        self._md_path: str = md_path
        self._wiki_base: str = str(wiki_base or "").rstrip("/")
        self._wiki_path: str = str(wiki_path or "")

    # ---- 对外 ---- #
    def rewrite(self, href: str, text: str = "") -> tuple[str, dict[str, str]]:
        # 站内 / 相对 href 的可读原文由解析层还原（``parser._href``）；
        # 这里再兜一层 HTML 实体反转义
        raw = _html.unescape(str(href or "")).strip()
        if not raw or is_anchor(raw):
            return raw, {}
        if is_external(raw):
            return raw, {"target": "_blank", "rel": "noopener"}

        hit = self.resolve_href(raw)
        if hit is not None:
            path, kind = hit
            return "#", {"data-vfs-path": path, "data-vfs-kind": kind}

        if not self._wiki_base or not self._wiki_path:
            return raw, {}
        url = (self._wiki_base + raw if raw.startswith("/")
               else urllib.parse.urljoin(self._wiki_base + self._wiki_path, raw))
        return url, {"target": "_blank", "rel": "noopener"}

    # ---- 站内候选路径解析 ---- #
    def resolve_href(self, href: str) -> Optional[tuple[str, str]]:
        if is_anchor(href) or is_external(href):
            return None
        clean = href.split("#", 1)[0].split("?", 1)[0]
        if not clean:
            return None

        candidates: list[str] = []
        if clean.startswith("/"):
            r = clean.lstrip("/")
            candidates.append(r)
            if r.startswith("wiki/"):
                candidates.append(r[5:])
        else:
            md_dir = self._md_path.rsplit("/", 1)[0] if "/" in self._md_path \
                else ""
            raw = f"{md_dir}/{clean}" if md_dir else clean
            parts: list[str] = []
            for p in raw.split("/"):
                if p in ("", "."):
                    continue
                if p == "..":
                    if parts:
                        parts.pop()
                    continue
                parts.append(p)
            candidates.append("/".join(parts))
            if self._md_path:
                candidates.append(f"{self._md_path}/{clean}")

        for c in candidates:
            try:
                c = urllib.parse.unquote(c)
            except Exception:  # noqa: BLE001 —— 非法 % 转义按原样试
                pass
            c = c.strip("/")
            if c.endswith(".md"):
                c = c[:-3]
            if not c:
                continue
            ch = self._vfs.read(c, load=False) if self._vfs is not None else None
            if ch is not None:
                return (c, "dir" if ch.is_volume else "md")
        return None


def library_link_factory(vfs: Any, md_path: str = "", *,
                         wiki_base: str = "",
                         wiki_path: str = "") -> Callable[[], LibraryLinks]:
    """便捷工厂（保持调用方写法简洁）。"""
    return lambda: LibraryLinks(vfs, md_path, wiki_base=wiki_base,
                                wiki_path=wiki_path)
