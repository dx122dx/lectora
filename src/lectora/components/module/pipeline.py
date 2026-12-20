# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""pipeline 解析与类型链校验。"""
from __future__ import annotations

from typing import Any

from lectora.components.config.contracts import PipelineStepRaw
from lectora.typecheck import FreeDict
from lectora.utils.console import get_logger
from . import bundle as B
from .module import Module

_log = get_logger("module.pipeline")


class PipelineError(Exception):
    pass


def normalize_pipeline(raw: Any) -> list[PipelineStepRaw]:
    """把 pipeline 定义里的 str 项转成 ``{"module": ..., "params": {}}``。

    - ``"get-web"`` → ``{"module": "get-web", "params": {}}``
    - dict 项：确保有 ``params``（dict）；缺则补 ``{}``
    - 其它类型原样保留（让 parse_pipeline 报错）

    幂等。**在外部 JSON 读入时就调用**，后续代码永远看到 dict。
    """
    if not isinstance(raw, list):
        return raw
    out: list[PipelineStepRaw] = []
    for item in raw:
        if isinstance(item, str):
            out.append({"module": item, "params": {}})
        elif isinstance(item, dict):
            d = dict(item)
            params = d.get("params")
            if not isinstance(params, dict):
                d["params"] = {}
            out.append(d)
        else:
            out.append(item)
    return out


def parse_pipeline(raw: list[PipelineStepRaw]
                   ) -> list[tuple[str, FreeDict]]:
    """把 pipeline 定义压成 ``[(module_name, params), ...]``。

    兼容 str / dict 两种形态（防御性：正常路径应先 normalize_pipeline）。
    """
    if not isinstance(raw, list):
        raise PipelineError(f"pipeline 应为数组，实际 {type(raw).__name__}")
    out: list[tuple[str, FreeDict]] = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            name, params = item, {}
        elif isinstance(item, dict):
            name = str(item.get("module") or "")
            params = dict(item.get("params") or {})
            if not name:
                raise PipelineError(f"pipeline[{i}] 缺少 module")
        else:
            raise PipelineError(f"pipeline[{i}] 格式错误：{item!r}")
        out.append((name, params))
    return out


def check_parallel(module: Module, step: int) -> None:
    """分派策略的装配期校验：取值非法、或与 ``exclusive`` 矛盾即报错。

    声明了「按 parallel 分派」却同时要求严格全局串行，说明两处声明互相打架；
    静默降级会让调用方以为并行真的生效，这里直接拒绝。
    """
    par = module.manifest.parallel
    errs = par.errors()
    if errs:
        raise PipelineError(
            f"第 {step} 个模块 {module.manifest.qualified_name!r}："
            + "；".join(errs))
    if par.is_parallel() and par.exclusive:
        raise PipelineError(
            f"第 {step} 个模块 {module.manifest.qualified_name!r} 声明 "
            f"parallel.mode='parallel'，但 parallel.exclusive=True："
            f"两者矛盾，请改成分派串行或取消独占")


def link_modules(modules: list[Module]) -> None:
    """按 io 链校验模块顺序。

    - 起点：第一个模块的 input_kind()；
    - 终点：最后一步输出必须是 builtin:done。
    """
    if not modules:
        raise PipelineError("pipeline 为空")

    for i, m in enumerate(modules, 1):
        check_parallel(m, i)

    prev = modules[0].manifest.input_kind()
    _log.debug("link_modules 起点 kind=%r，共 %d 步", prev, len(modules))
    if prev not in (B.BUILTIN_UPDATE_REQUEST, B.BUILTIN_CHAPTER):
        raise PipelineError(
            f"pipeline 起点非法：{prev!r}"
            f"（须为 {B.BUILTIN_UPDATE_REQUEST} 或 {B.BUILTIN_CHAPTER}）")

    for i, m in enumerate(modules):
        if not m.manifest.accepts(prev):
            raise PipelineError(
                f"第 {i+1} 个模块 {m.manifest.qualified_name!r} "
                f"不接受输入 {prev!r}"
                f"（可接受：{', '.join(m.manifest.io) or '(无)'}）")
        out = m.manifest.io[prev]
        _log.debug("  step %d: %s  %s → %s",
                   i + 1, m.manifest.qualified_name, prev, out)
        prev = out

    if prev != B.BUILTIN_DONE:
        raise PipelineError(
            f"pipeline 未以 {B.BUILTIN_DONE!r} 结束，实际输出 {prev!r}")
    _log.debug("link_modules OK，终点=%r", prev)


__all__ = [
    "PipelineError", "parse_pipeline", "link_modules", "check_parallel",
    "normalize_pipeline",
]