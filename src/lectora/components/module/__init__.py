# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""统一模块系统：Module / ModuleContext / pipeline / registry。"""
from .module import Module, ModuleManifest
from .context import ModuleContext
from .pipeline import PipelineError, parse_pipeline, link_modules
from .registry import ModuleRegistry

__all__ = [
    "Module", "ModuleManifest",
    "ModuleContext",
    "PipelineError", "parse_pipeline", "link_modules",
    "ModuleRegistry",
]
