# -*- coding: utf-8 -*-
"""速读谷脚本的共享实现：书名清洗 / 源条目模板 / 抓书名 / 缓存寻址 / 配置旋钮。

两个脚本（``add_book`` / ``clear_cache``）与测试都从这里取，同一件事只写一遍。
站点相关的请求层与节流仍留在 ``modules/common.py``（模块与脚本共用）。
"""
from __future__ import annotations

import hashlib
from typing import Any, Optional

from modules import book as _book
from modules import common as _common

#: 本插件命名空间（plugin / module assets 区的目录名）。
NS = _common.PLUGIN_NS
BASE_URL = _common.BASE_URL

#: 请求类旋钮的缺省值。**不堆命令行 flag**：可用插件配置覆盖 ——
#: ``plugins config set shudugu.org min_interval=2.5``（持久化）或
#: ``-cplugin:shudugu.org:min_interval=2.5``（只本次）。
DEFAULTS: dict[str, Any] = {
    "min_interval": 2.0,
    "jitter": 0.6,
    "read_timeout": 30.0,
    "html_fallback": True,
    #: 加书时是否联网抓书名（关掉 = 旧脚本的 ``--offline``；失败本来也会回退）
    "title_fetch": True,
}

_UNSAFE = '/\\:*?"<>|\t\n\r'

# Windows 保留名（大小写不敏感）—— 目录名撞上会无法创建 / 行为异常
_WIN_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)})
_MAX_NAME = 80

_TRUE = ("true", "1", "yes", "on")
_FALSE = ("false", "0", "no", "off", "")


def _as_bool(raw: Any) -> bool:
    """宽松真值：``"false"`` 也要认成 False（否则字符串会静默变 True）。"""
    if isinstance(raw, bool):
        return raw
    text = str(raw).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ValueError(f"不是布尔：{raw!r}")


def knobs(settings: dict) -> dict:
    """从插件配置取请求类旋钮（缺省见 :data:`DEFAULTS`）。

    坏值**忽略并回落缺省**（附一条提示）：配置写错不该让加书直接失败。
    """
    out: dict[str, Any] = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        raw = (settings or {}).get(key)
        if raw is None:
            continue
        try:
            out[key] = _as_bool(raw) if isinstance(default, bool) else float(raw)
        except (TypeError, ValueError):
            print(f"  ⚠ 插件配置 {key}={raw!r} 无效，按缺省 {default!r} 处理")
    return out


def _safe(s: str, *, max_len: int = _MAX_NAME) -> str:
    """书名 → 可作目录名的安全片段。

    - 非法字符（``/\\:*?"<>|`` 与控制字符）替换为 ``_``；
    - 去首尾空白与点（Windows 不允许目录名以点结尾）；
    - Windows 保留名（CON / NUL / COM1…）加 ``_`` 前缀；
    - 超长截断为「可读前缀 + 短哈希」，保留唯一性。
    """
    s = "".join("_" if ch in _UNSAFE else ch for ch in str(s or ""))
    s = s.strip().strip(".") or "book"
    if s.split(".")[0].upper() in _WIN_RESERVED:
        s = "_" + s
    if len(s) > max_len:
        digest = hashlib.sha1(s.encode("utf-8")).hexdigest()[:8]
        s = s[:max_len - 9].rstrip(" .") + "-" + digest
    return s


def cache_rel(book_id: str, ns: str = NS) -> str:
    """一书中转缓存的**内部寻址**路径（不含 runner 前缀）。

    ``assets/modules/<ns>:get-txt/cache/<book_id>``
    → ``<assets>/local/modules/<ns>/get-txt/cache/<book_id>``。
    """
    bid = _book.resolve_book_id(book_id, BASE_URL)
    return f"assets/modules/{ns}:get-txt/cache/{bid}"


def build_source(book_id: str, *, title: Optional[str] = None,
                 path: Optional[str] = None, name: Optional[str] = None,
                 html_fallback: bool = True, min_interval: float = 2.0,
                 jitter: float = 0.6, force: bool = False) -> dict:
    """构造一条 source 条目（与 README 模板一致）。

    ``read_timeout`` **不属于条目**（它是抓书名那一次的读超时），因此不在这里。
    """
    bid = _book.resolve_book_id(book_id, BASE_URL)
    if name is None:
        name = f"shudugu-{bid}"
    if path is None:
        # 有书名就用书名建目录（非法字符替换为 _），否则退回 book_id
        path = f"Shudugu/{_safe(title or bid)}/"
    pipeline: list = [
        {"module": "shudugu.org:get-book",
         "params": {"book_id": bid, "min_interval": min_interval,
                    "jitter": jitter}},
        {"module": "shudugu.org:get-txt",
         "params": {"html_fallback": html_fallback,
                    **({"force": True} if force else {})}},
        "shudugu.org:split-txt",
        "shudugu.org:fill-chapters",
        "builtin:update-library",
    ]
    return {
        "name": name,
        "description": f"速读谷：{title or bid}",
        "path": path,
        "parallel": False,
        "pipeline": pipeline,
    }


def fetch_title(book_id: str, *, base_url: str = BASE_URL,
                min_interval: float = 2.0, jitter: float = 0.6,
                read_timeout: float = 30.0) -> Optional[str]:
    """抓一次书籍页拿书名（1 个请求，走插件自带节流）。失败返回 ``None``。

    用 ``get-book`` 模块自己的 ``retry`` 策略（与模块同口径）；域名自愈留给模块，
    这里与旧脚本一致只用默认域名。失败**只告警**：书名拿不到就用 book_id 兜底。
    """
    base = base_url.rstrip("/")
    url = f"{base}/{_book.resolve_book_id(book_id, base)}/"
    try:
        html = _common.decode_bytes(_common.fetch_bytes(
            url, policy=_book.GET_BOOK.manifest.retry,
            referer=f"{base}/", min_interval=min_interval, jitter=jitter,
            read_timeout=read_timeout))
        return _book.parse_book_page(html).get("title") or None
    except Exception as e:                       # noqa: BLE001（尽力而为）
        print(f"  ⚠ 未能联网取书名（将用 book_id 兜底）：{e}")
        return None


__all__ = ["NS", "BASE_URL", "DEFAULTS", "knobs", "cache_rel", "build_source",
           "fetch_title"]
