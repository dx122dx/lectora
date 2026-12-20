# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""本机字体清单：``get://fonts/local`` 的产出，也给 pdf-render 反查字体文件。

三件事：
    - :func:`local_fonts`      跨平台字体目录 + 后缀白名单，TTC 逐面展开；
    - :func:`font_names`       去重族名（CJK 优先），导出面板的下拉就是它；
    - :func:`find_font_file`   族名 → 字体文件（pdf-render 要把文件嵌进 PDF）。

族名解析用 fonttools（依赖里已有，weasyprint 也用它）读 ``name`` 表；判中文
优先看 OS/2 的 unicode range 位（便宜），缺表才扫 cmap；解析失败回退文件名
stem。**清单只是建议**：任意族名 / 任意 ``.ttf/.ttc/.otf`` 路径仍然可用
（选项口径见 ``module.ParamProperty.examples``）。

只读本机字体目录、不联网；按目录 mtime 做进程内缓存（装 / 删字体才重扫）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional, TypedDict

from lectora.utils.console import get_logger

if TYPE_CHECKING:  # 仅类型：fontTools 在打开字体文件时才 import
    from fontTools.ttLib import TTFont

_log = get_logger("resource.fonts")

_SUFFIXES = frozenset({".ttf", ".ttc", ".otf", ".otc"})
# 常用汉字（判"是否中文字体"，用于把中文族名排在前面）：命中多数即算
_CJK_PROBES = (0x4E00, 0x6587, 0x5B57, 0x9AD8, 0x56FD)
_CJK_MIN_HITS = 4
# ``name`` 表：16 = typographic family，1 = family；中文名优先
_NAME_IDS = (16, 1)


class FontFace(TypedDict):
    """本机一个字体面（TTC 里的每个 face 各一项）。"""

    family: str        # 族名（docx 写进 OOXML；pdf 用它取文件）
    path: str          # 字体文件绝对路径
    index: int         # TTC 内 face 索引（非 TTC = 0）
    cjk: bool          # 是否覆盖常用汉字


# --------------------------------------------------------------------------- #
# 目录表
# --------------------------------------------------------------------------- #

def font_dirs() -> list[Path]:
    """本机字体目录（按平台给候选；只保留存在的）。"""
    home = Path.home()
    if sys.platform.startswith("win"):
        win = os.environ.get("WINDIR") or r"C:\Windows"
        cands = [Path(win) / "Fonts"]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            cands.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    elif sys.platform == "darwin":
        cands = [Path("/System/Library/Fonts"), Path("/Library/Fonts"),
                 home / "Library" / "Fonts"]
    else:
        cands = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
                 home / ".local" / "share" / "fonts", home / ".fonts"]
    return [p for p in cands if p.is_dir()]


# --------------------------------------------------------------------------- #
# 单个字体文件 → face
# --------------------------------------------------------------------------- #

def _has_han(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _family_name(font: Any) -> str:
    """族名：nameID 16 优先、其次 1；同一 nameID 里中文名优先。"""
    best: Optional[tuple[int, int]] = None
    found = ""
    try:
        records = font["name"].names
    except Exception:  # 表缺失 / 损坏
        return ""
    for rec in records:
        if rec.nameID not in _NAME_IDS:
            continue
        try:
            text = str(rec.toUnicode()).strip()
        except Exception:
            continue
        if not text:
            continue
        score = (0 if rec.nameID == 16 else 1,
                 0 if _has_han(text) else 1)
        if best is None or score < best:
            best, found = score, text
    return found


def _cjk_from_os2(font: Any) -> Optional[bool]:
    """靠 OS/2 的 unicode range 位判中文（便宜）；没表 / 全 0 → ``None``。

    bit 48 = CJK Unified Ideographs（基本区），bit 59 = 扩展 B。
    """
    try:
        os2 = font["OS/2"]
    except Exception:
        return None
    flags = []
    for i in (1, 2, 3, 4):
        try:
            flags.append(int(getattr(os2, f"ulUnicodeRange{i}", 0) or 0))
        except Exception:
            flags.append(0)
    if not any(flags):
        return None
    for rng, bit in ((1, 16), (2, 27)):
        if flags[rng - 1] & (1 << bit):
            return True
    return False


def _has_cjk(font: Any) -> bool:
    """是否中文字体：OS/2 位优先（便宜），缺表再扫 cmap 探针。"""
    known = _cjk_from_os2(font)
    if known is not None:
        return known
    try:
        cmap = font.getBestCmap()
    except Exception:
        return False
    if not cmap:
        return False
    hits = sum(1 for cp in _CJK_PROBES if cp in cmap)
    return hits >= _CJK_MIN_HITS


def _open_fonts(path: Path
                ) -> tuple[list["TTFont"], Callable[[], None]]:
    """打开字体文件里的所有 face；返回 ``(fonts, 关闭函数)``。

    TTC/OTC 用 ``TTCollection`` 一次读入并复用（逐面重开会读两遍目录）。
    """
    from fontTools.ttLib import TTFont

    if path.suffix.lower() in (".ttc", ".otc"):
        try:
            from fontTools.ttLib import TTCollection
            coll = TTCollection(str(path), lazy=True)
            return (list(coll.fonts), coll.close)
        except Exception as e:
            _log.debug("TTC 读失败 path=%s: %s", path, e)
    try:
        font = TTFont(str(path), fontNumber=0, lazy=True)
    except Exception as e:
        _log.debug("字体读失败 path=%s: %s", path, e)
        return ([], lambda: None)
    return ([font], font.close)


def _faces_in(path: Path) -> list[FontFace]:
    """把一个字体文件解析成 1..n 个 face；解析失败回退文件名 stem。"""
    fonts, closer = _open_fonts(path)
    out: list[FontFace] = []
    try:
        for idx, font in enumerate(fonts):
            family = ""
            cjk = False
            try:
                family = _family_name(font)
                cjk = _has_cjk(font)
            except Exception as e:
                _log.debug("字体解析失败 path=%s idx=%d: %s", path, idx, e)
            out.append(FontFace(family=family or path.stem,
                                path=str(path), index=idx, cjk=cjk))
    finally:
        closer()
    if not out:                     # 打开失败 / 空文件：至少留一个文件名占位
        out.append(FontFace(family=path.stem, path=str(path),
                            index=0, cjk=False))
    return out


# --------------------------------------------------------------------------- #
# 扫描（进程内缓存，按目录 mtime 失效）
# --------------------------------------------------------------------------- #

_cache: dict[tuple[tuple[str, int], ...], list[FontFace]] = {}


def _stamp(dirs: list[Path]) -> tuple[tuple[str, int], ...]:
    parts = []
    for d in dirs:
        try:
            parts.append((str(d), d.stat().st_mtime_ns))
        except OSError:
            parts.append((str(d), 0))
    return tuple(parts)


def local_fonts(*, refresh: bool = False) -> list[FontFace]:
    """本机字体清单；进程内按目录 mtime 缓存。

    顺序 = 导出面板下拉的顺序（没指定字体时默认选中第一项），所以按
    「有中文能力 → 中文族名 → 族名 → face 序」排（不删任何字体，只是排序）。
    """
    dirs = font_dirs()
    key = _stamp(dirs)
    if not refresh and key in _cache:
        return list(_cache[key])

    faces: list[FontFace] = []
    for d in dirs:
        try:
            files = sorted(p for p in d.rglob("*")
                           if p.suffix.lower() in _SUFFIXES and p.is_file())
        except OSError as e:
            _log.warning("字体目录不可读 dir=%s: %s", d, e)
            continue
        for p in files:
            faces.extend(_faces_in(p))
    faces.sort(key=lambda f: (not f["cjk"], not _has_han(f["family"]),
                              f["family"].lower(), f["index"]))
    _cache.clear()
    _cache[key] = faces
    _log.debug("local_fonts: dirs=%d faces=%d", len(dirs), len(faces))
    return list(faces)


def font_names(*, refresh: bool = False) -> list[str]:
    """去重后的族名（保持 CJK 优先的扫描顺序）。"""
    out: list[str] = []
    seen: set[str] = set()
    for face in local_fonts(refresh=refresh):
        name = face["family"]
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def find_font_file(family: str) -> Optional[tuple[str, str]]:
    """族名 → ``(族名, 字体文件)``；精确优先，其次大小写不敏感。"""
    key = str(family or "").strip()
    if not key:
        return None
    faces = local_fonts()
    for face in faces:
        if face["family"] == key:
            return (face["family"], face["path"])
    low = key.lower()
    for face in faces:
        if face["family"].lower() == low:
            return (face["family"], face["path"])
    return None


__all__ = ["FontFace", "font_dirs", "local_fonts", "font_names",
           "find_font_file"]
