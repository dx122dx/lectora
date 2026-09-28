# -*- coding: utf-8 -*-
"""依赖检查：requirements.txt → packaging + importlib.metadata。"""
from __future__ import annotations

import re
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version

from packaging.requirements import InvalidRequirement, Requirement

from .root import PluginRoot


def check_requirements(root: PluginRoot) -> list[str]:
    """返回不满足的 requirement 描述列表（空 = 全部满足）。

    - 逐行解析：剥离整行注释与行内注释（`` # comment``）；
    - 跳过 ``-x`` 选项行（``-r`` / ``-e`` / ``--index-url`` / ``--hash``）；
    - 用 ``packaging.requirements.Requirement`` 解析；
    - 用 ``importlib.metadata.version()`` 查实际安装版本；
    - 用 ``Requirement.specifier`` 校验；marker 不满足时跳过。
    """
    if not root.is_file("requirements.txt"):
        return []

    try:
        text = root.read_text("requirements.txt")
    except (OSError, ValueError):
        return ["无法读取 requirements.txt"]

    missing: list[str] = []

    for lineno, raw in enumerate(text.splitlines(), start=1):
        # 剥行内注释：`\s+#` 前置空白保证 URL 片段（`x#frag`）不被误伤
        # 剥整行注释与行内注释；`(^|\s+)#` 不误伤 URL 片段（`x#frag`）
        line = re.sub(r"(^|\s+)#.*$", "", raw).strip()
        if not line:
            continue
        if line.startswith("-"):
            # -r / -e / --index-url / --hash 等选项行
            continue

        try:
            req = Requirement(line)
        except InvalidRequirement as e:
            missing.append(f"第 {lineno} 行语法错误：{line!r}（{e}）")
            continue

        # environment marker：不满足 → 跳过
        if req.marker is not None:
            try:
                if not req.marker.evaluate():
                    continue
            except Exception:
                continue

        try:
            installed = pkg_version(req.name)
        except PackageNotFoundError:
            missing.append(f"{req.name}（未安装）")
            continue

        if req.specifier and not req.specifier.contains(
                installed, prereleases=True):
            missing.append(
                f"{req.name}（需 {req.specifier}，实际 {installed}）")

    return missing


__all__ = ["check_requirements"]