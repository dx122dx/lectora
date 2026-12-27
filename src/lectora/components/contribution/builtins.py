# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""内置 Kind 启动登记与内置模块静态记录的惰性加载。"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lectora.components.contribution.registry import Contributions


def register_builtin_kinds(contributions: "Contributions") -> None:
    """登记内核领域拥有的 Kind（回调惰性 import，定义在各自领域模块）。"""
    from lectora.components.catalog.kinds import (BUILTIN_KINDS as CATALOG,
                                                   )
    from lectora.components.cli.kinds import COMMAND_KIND
    from lectora.components.module.kinds import BUILTIN_KINDS as MODULE
    from lectora.components.plugin.script_kind import SCRIPT_KIND
    from lectora.components.resource.kinds import (BUILTIN_KINDS as RESOURCE,
                                                    )

    for kind in (*MODULE, *CATALOG, SCRIPT_KIND, COMMAND_KIND, *RESOURCE):
        contributions.register_builtin_kind(kind)


def load_builtin_contributions(contributions: "Contributions") -> None:
    """首次访问登记表时填充内置模块的静态贡献记录。"""
    from lectora.components.module.kinds import MODULE_KIND
    from lectora.components.module.registry import load_builtin_modules
    from lectora.utils.identifier import BUILTIN_NAMESPACE, Identifier

    from .contribution import SOURCE_BUILTIN, Contribution

    for name, mod in load_builtin_modules():
        contributions.add_builtin_contribution(Contribution(
            kind=MODULE_KIND.id,
            ident=Identifier(BUILTIN_NAMESPACE, name),
            data=mod,
            name=mod.manifest.name,
            description=mod.manifest.description,
            source=SOURCE_BUILTIN))


__all__ = ["register_builtin_kinds", "load_builtin_contributions"]
