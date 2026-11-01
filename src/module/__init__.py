# -*- coding: utf-8 -*-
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
