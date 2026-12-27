# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""贡献域：Kind 契约、贡献模型与 Session 级登记表。"""
from .contribution import (
    SOURCE_BUILTIN, SOURCE_DYNAMIC_PREFIX, Contribution, ContributionDecl,
    ContributionRemovedView, ContributionView, ContributionWriteView,
    is_dynamic, source_dynamic, source_plugin)
from .kind import (
    ContributionKind, ContributionSource, default_to_view,
    parse_file_declarations, parse_ref_declarations, read_json_list)
from .registry import Contributions

__all__ = [
    "SOURCE_BUILTIN", "SOURCE_DYNAMIC_PREFIX",
    "source_plugin", "source_dynamic", "is_dynamic",
    "Contribution", "ContributionDecl", "ContributionView",
    "ContributionWriteView", "ContributionRemovedView",
    "ContributionKind", "ContributionSource", "default_to_view",
    "parse_ref_declarations", "parse_file_declarations", "read_json_list",
    "Contributions",
]
