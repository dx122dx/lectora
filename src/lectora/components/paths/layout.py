# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""目录布局：由引导期与配置快照派生的进程级路径。

``data/lock`` 下的每个文件、VFS 根、资源根、任务根、覆盖表目录都从这里取。
各处自己 ``data_dir / "lock" / ...`` 会让「锁目录在哪」变成多个可能值 ——
改默认位置时必然漏改一处。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 仅类型：避免运行期依赖配置装载
    from lectora.components.config.schema import ConfigSnapshot
    from lectora.core.bootstrap import Boot

#: ``lock/`` 下的文件名：落盘位置只在 :class:`Paths` 里出现一次。
LOCK_DIRNAME = "lock"
TOKENS_FILENAME = "tokens.json"
PLUGIN_TRUST_FILENAME = "plugin-lock.json"
SOURCES_LOCK_FILENAME = "sources-lock.json"


def lock_dir(data_dir: str | Path) -> Path:
    """``<data>/lock``：只有 data 目录可用（无 Session 的装配路径）时用。"""
    return Path(data_dir) / LOCK_DIRNAME


@dataclass(frozen=True, slots=True)
class Paths:
    """进程级目录布局（由引导期与配置快照派生，不含任何可变状态）。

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
    def from_boot(cls, boot: "Boot", snapshot: "ConfigSnapshot") -> "Paths":
        """按引导期与配置快照派生布局（不读盘、不建目录）。"""
        return cls(
            project_root=boot.snapshot.root,
            data_dir=boot.snapshot.data,
            content_dir=snapshot.content,
            assets_dir=snapshot.assets,
            tasks_dir=snapshot.tasks.dir,
            overrides_dir=snapshot.overrides,
            plugin_code_dir=snapshot.plugins,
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


__all__ = [
    "LOCK_DIRNAME", "Paths", "PLUGIN_TRUST_FILENAME",
    "SOURCES_LOCK_FILENAME", "TOKENS_FILENAME", "lock_dir",
]
