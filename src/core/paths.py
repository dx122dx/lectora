# -*- coding: utf-8 -*-
"""路径：进程级目录布局与路径工具（core 层，零内部依赖）。

「根包含性」只此一份实现：多处各写一遍必然出现语义分叉（``path == root``
的结论就不一致）。

:class:`Paths` 是**目录布局的唯一拼写处**：``data/lock`` 下的每个文件、VFS 根、
资源根、任务根、覆盖表目录都从这里取。各处自己 ``data_dir / "lock" / ...``
会让「锁目录在哪」变成多个可能值 —— 改默认位置时必然漏改一处。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 仅类型：避免 core.paths 依赖配置装配
    from .config import AppConfig

#: ``lock/`` 下的文件名：落盘位置只在 :class:`Paths` 里出现一次。
LOCK_DIRNAME = "lock"
TOKENS_FILENAME = "tokens.json"
PLUGIN_TRUST_FILENAME = "plugin-lock.json"
SOURCES_LOCK_FILENAME = "sources-lock.json"


def is_contained(target: Path, root: Path) -> bool:
    """``target`` 解析后是否落在 ``root`` 解析结果之内（**含根自身**）。

    用真实路径比较而非字符串前缀：``..`` 与符号链接逃逸都会被拒。
    """
    try:
        return target.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def has_dotdot(rel: str) -> bool:
    """``rel`` 是否含 ``..`` 段（``\\`` 一律视作分隔符）。"""
    return ".." in str(rel or "").replace("\\", "/").split("/")


def norm_rel(rel: str, *, strip_md: bool = False) -> str:
    """rel 归一：``\\``→``/``、丢空段与 ``.``；``strip_md`` 时去 ``.md`` 后缀。"""
    s = str(rel or "").replace("\\", "/").strip()
    if strip_md and s.endswith(".md"):
        s = s[:-3]
    return "/".join(p for p in s.split("/") if p and p != ".")


def is_hidden_name(name: str) -> bool:
    """``content/`` 隐藏条目契约：以 ``.`` 开头的名字**保留**（不展示/不导出/不计入）。"""
    return str(name or "").startswith(".")


# 危险文件名字符：路径分隔符 + Windows 非法字符 + 控制字符。
# 「落盘前清洗」（pipeline.naming.safe_name）与「入参校验」（webview /
# export-files）共用这一份集合。
DANGEROUS_FILENAME_CHARS = frozenset('/\\:*?"<>|') | frozenset(
    chr(c) for c in range(32))


def is_valid_filename(name: str) -> bool:
    """入参校验：非空、无危险字符、不是 ``.`` / ``..``（中文标点合法）。"""
    s = str(name or "")
    if not s or s in (".", ".."):
        return False
    return not (set(s) & DANGEROUS_FILENAME_CHARS)


def is_valid_rel_path(rel: str) -> bool:
    """rel 路径入参校验：允许 ``/`` 分层，其余危险字符一律拒（``..`` 另行拦）。"""
    s = str(rel or "")
    return bool(s) and not (set(s) & (DANGEROUS_FILENAME_CHARS - {"/"}))


# =========================================================================== #
# Paths：目录布局
# =========================================================================== #

def lock_dir(data_dir: str | Path) -> Path:
    """``<data>/lock``：只有 data 目录可用（无 Session 的装配路径）时用。"""
    return Path(data_dir) / LOCK_DIRNAME


@dataclass(frozen=True, slots=True)
class Paths:
    """进程级目录布局（由 ``AppConfig`` 派生，不含任何可变状态）。

    ``content_dir`` / ``assets_dir`` / ``tasks_dir`` / ``overrides_dir`` 取配置
    快照；``plugin_code_dir`` 是**插件代码**目录（信任指纹的对象），与
    ``data/plugins/<ns>/``（插件数据）无关 —— 后者由 ``plugin.settings`` 负责，
    因为命名空间形态校验只有那一处。
    """

    project_root: Path
    data_dir: Path
    content_dir: Path
    assets_dir: Path
    tasks_dir: Path
    overrides_dir: Path
    plugin_code_dir: Path

    def __post_init__(self) -> None:
        # frozen dataclass 的字段归一化：str / 相对路径统一成展开后的 Path
        for name in ("project_root", "data_dir", "content_dir", "assets_dir",
                     "tasks_dir", "overrides_dir", "plugin_code_dir"):
            object.__setattr__(self, name,
                               Path(getattr(self, name)).expanduser())

    @classmethod
    def from_config(cls, config: "AppConfig") -> "Paths":
        """按配置快照派生布局（不读盘、不建目录）。"""
        snap = config.snapshot
        return cls(
            project_root=config.project_root,
            data_dir=config.data_dir,
            content_dir=snap.content,
            assets_dir=snap.assets,
            tasks_dir=snap.tasks.dir,
            overrides_dir=snap.overrides,
            plugin_code_dir=snap.plugins,
        )

    # ---- data/lock 下的落点 ---- #

    @property
    def lock_dir(self) -> Path:
        """锁与凭证目录（``<data>/lock``）。"""
        return lock_dir(self.data_dir)

    @property
    def token_store(self) -> Path:
        """持久化 token 表（``lock/tokens.json``）。"""
        return self.lock_dir / TOKENS_FILENAME

    @property
    def plugin_trust(self) -> Path:
        """插件信任表（``lock/plugin-lock.json``）。"""
        return self.lock_dir / PLUGIN_TRUST_FILENAME

    @property
    def sources_lock(self) -> Path:
        """源更新状态（``lock/sources-lock.json``）。"""
        return self.lock_dir / SOURCES_LOCK_FILENAME


__all__ = ["DANGEROUS_FILENAME_CHARS", "LOCK_DIRNAME", "Paths",
           "PLUGIN_TRUST_FILENAME", "SOURCES_LOCK_FILENAME", "TOKENS_FILENAME",
           "has_dotdot", "is_contained", "is_hidden_name", "is_valid_filename",
           "is_valid_rel_path", "lock_dir", "norm_rel"]
