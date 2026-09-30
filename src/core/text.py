# -*- coding: utf-8 -*-
"""跨模块文本工具：HTML 纯文本抽取、相对链接解析、XML 非法控制字符清洗。

此前 ``_strip_tags`` 在 scan / transform / fetch 各写一份（前两份逐字相同），
``_cp_resolve_url`` 与 ``_scrap_resolve_url`` 近乎逐字相同 —— 此处是唯一实现。
"""
from __future__ import annotations

import hashlib
import html
import re
import urllib.parse
from typing import Any

import yaml

_TAG_RE = re.compile(r"<[^>]+>")

# XML 1.0 合法字符之外的控制字符；``\t``(0x09) / ``\n``(0x0a) / ``\r``(0x0d)
# 不在区间内，因此天然保留。
_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def front_matter(data: dict) -> str:
    """dict → front matter 块（``---`` 包裹，末尾带换行，无空行）。

    加不加引号、多行字符串、``:``/``[`` 开头等特殊字符全交给 PyYAML 按规范
    决定：手写版本（``_yaml_quote``）不转义 ``\\n``，标题里的换行会被 YAML
    折叠成空格（静默变形，PyYAML 会正确转义）。
    """
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False,
                          default_flow_style=False, indent=2).rstrip("\n")
    return f"---\n{text}\n---\n"


def short_digest(s: str, length: int = 16) -> str:
    """``sha256(s)`` 的前 ``length`` 位 hex —— 缓存名 / 产物名用（**非安全用途**）。

    统一此前散在 asset / transform / export 的 ``sha256(...)[:N]`` 写法
    （N 各处 12 或 16）。
    """
    return hashlib.sha256(str(s).encode("utf-8")).hexdigest()[:length]


def strip_tags(s: str) -> str:
    """去 HTML 标签 + ``&nbsp;`` 归一 + 实体反转义（粗提取纯文本）。"""
    out = _TAG_RE.sub("", str(s or ""))
    out = out.replace("&nbsp;", " ").replace("\u00a0", " ")
    return html.unescape(out).strip()


def xml_safe(value: Any) -> str:
    """转成可安全写进 XML / HTML 的文本（剔除 XML 非法控制字符）。

    抓来的正文 / 标题可能夹带 ``\\x02`` / ``\\x0c`` / ``\\x1f`` 一类字符，
    对 XML 系（docx 的 lxml、PDF / EPUB 的 HTML 解析）是硬错误：写 run /
    解析树时直接抛 ``ValueError: All strings must be XML compatible``。

    这里是**唯一**剔除点：同一个字符不允许在两条渲染路径上有两种规则。
    ``\\t`` / ``\\r`` / ``\\n`` 是合法空白，保留；纯文本输出（TXT）不进
    XML 系，不经过此处。
    """
    return _XML_ILLEGAL.sub("", str(value))


def validate_encoding(name: str | None) -> str:
    """校验 Python 编解码名；非法 → ``ValueError``（返回归一后的名字）。

    TXT 导出的 encoding 是**开放**取值（模块 ``examples`` 只是建议），所以这里
    只问"是不是一个存在的 codec"，不做白名单 —— 白名单会把 utf-16 / gb18030
    这类合法编码挡在门外。
    """
    import codecs

    text = str(name or "").strip()
    if not text:
        raise ValueError("编码不能为空")
    try:
        codecs.lookup(text)
    except LookupError as e:
        raise ValueError(f"未知编码：{text!r}") from e
    return text


def resolve_url(link: str, base: str = "") -> str:
    """相对链接 → 绝对 URL。

    - 空链接 → ``""``（不把站点根当内容抓）
    - 已有 scheme 或 ``//`` → 原样
    - 以 ``/`` 开头 → 站点根 ``base`` + link
    - 其余 → ``urljoin(base + "/", link)``
    """
    link = str(link or "")
    if not link:
        return ""
    if link.startswith(("http://", "https://", "//")):
        return link
    base = str(base or "").rstrip("/")
    if link.startswith("/"):
        return base + link
    return urllib.parse.urljoin(base + "/", link)


__all__ = ["front_matter", "resolve_url", "short_digest", "strip_tags",
           "validate_encoding", "xml_safe"]
