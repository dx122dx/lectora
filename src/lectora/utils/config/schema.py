# -*- coding: utf-8 -*-
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 dx122dx <dx122dx@foxmail.com>
"""ConfigSchema：一张声明表 → 适配 / 校验 / 快照 / 诊断。

统一入口是 :meth:`ConfigSchema.load`：给定原始数据与命令行覆盖，返回
``(问题清单, 快照)``。**不抛用户错误**——要不要因为问题清单终止由调用方
决定（``AppConfig`` 侧看 ``config.fail-fast``，启动参数侧一律终止）。
"""
from __future__ import annotations

import copy
import difflib
from pathlib import Path
from typing import Any, Collection, Generic, Mapping, TypeVar

from ...typecheck import FreeDict
from ..sentinels import MISSING, UNSET
from ..errors import ConfigError
from .errors import AdaptFallback
from .fields import ConfigTable, Field, iter_fields, lookup, split_key
from .problem import Problem
from .snapshot import build_node

T = TypeVar("T")


def _shape_of(fields: Collection[tuple[tuple[str, ...], Field]]) -> ConfigTable:
    """扁平 ``(路径, Field)`` → 嵌套键树（未知键遍历用）。"""
    tree: ConfigTable = {}
    for path, field in fields:
        cur = tree
        for seg in path[:-1]:
            nxt = cur.get(seg)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[seg] = nxt
            cur = nxt
        cur[path[-1]] = field
    return tree


class ConfigSchema(Generic[T]):
    """一张声明表的装载器。

    ``T`` 是快照节点的静态类型，由生成的 ``schema.pyi`` 绑定；运行期快照是
    :class:`types.SimpleNamespace`。
    """

    def __init__(self, table: ConfigTable) -> None:
        self._table: ConfigTable = table
        self._fields: tuple[tuple[tuple[str, ...], Field], ...] = tuple(
            iter_fields(table))
        self._by_path: dict[tuple[str, ...], Field] = dict(self._fields)
        self._shape: ConfigTable = _shape_of(self._fields)

    # ---- 表 ---- #

    @property
    def fields(self) -> tuple[tuple[tuple[str, ...], Field], ...]:
        """``((键路径, Field), ...)``：声明顺序。"""
        return self._fields

    @property
    def field_by_path(self) -> dict[tuple[str, ...], Field]:
        return self._by_path

    # ---- 统一入口 ---- #

    def load(self, data: FreeDict, overrides: Mapping[str, str] | None = None, *,
             root: Path | str | None = None) -> tuple[list[Problem], T]:
        """装载：``(-c 键校验 → 覆盖合并 → 结构检查 → 逐字段适配 → 快照)``。

        ``root`` 是路径字段的相对基准；调用方按自己的来源给（配置 = 项目根，
        引导 = 已解析的根）。
        """
        ov = dict(overrides or {})
        self.validate_overrides(ov)

        base = Path(root) if root is not None else Path.cwd()
        merged, problems = self.merge_overrides(data, ov)
        problems += self.check_structure(merged)
        values, value_problems = self.adapt_all(
            merged, root=base, from_text={split_key(k) for k in ov})
        problems += value_problems
        return problems, self.build_snapshot(values)

    def build_snapshot(self, values: dict[tuple[str, ...], object]) -> T:
        """「路径 → 已适配值」→ 快照（值的唯一存储，不做拷贝）。"""
        return build_node(self._table, values)  # type: ignore[return-value]

    # ---- 键校验 ---- #

    def validate_overrides(self, overrides: Mapping[str, str], *,
                           flag: str = "-c") -> None:
        """命令行键必须落在表里；未知键带上就近建议（``flag`` 决定文案）。"""
        all_keys = [".".join(p) for p, _ in self._fields]
        for k in overrides:
            path = split_key(k)
            if not path:
                raise ValueError(
                    f"空的 {flag} 键：{k!r}"
                    f"（正确形式：{flag}KEY=VALUE）")
            if path not in self._by_path:
                sugg = difflib.get_close_matches(
                    k, all_keys, n=3, cutoff=0.5)
                hint = (f"；是否想输入：{' 或 '.join(sugg)}"
                        if sugg else "")
                raise ValueError(
                    f"未知的 {flag} 键：{k}{hint}\n"
                    f"    可用：{', '.join(all_keys)}")

    # ---- 来源合并 ---- #

    def merge_overrides(self, data: FreeDict,
                        overrides: Mapping[str, str]
                        ) -> tuple[FreeDict, list[Problem]]:
        """把命令行覆盖写进原始 dict（点分键按层展开）。

        不经过 JSON 中转：表里可以有 ``Path`` 这类非 JSON 值（引导键就是），
        覆盖写入只按段铺路。
        """
        if not overrides:
            return copy.deepcopy(data), []
        merged = copy.deepcopy(data)
        problems: list[Problem] = []
        for k, v in overrides.items():
            segs = k.split(".")
            cur = merged
            for i, seg in enumerate(segs[:-1]):
                nxt = cur.get(seg)
                if not isinstance(nxt, dict):
                    if seg in cur:
                        # 文件里该路径上不是对象（如 ``"plugin": "sb"``）：
                        # 命令行覆盖优先，把这一层换掉；换掉前的形态问题要留痕。
                        problems.append(Problem(
                            path=".".join(segs[:i + 1]),
                            reason=f"不是对象（实际是 "
                                   f"{type(nxt).__name__}）",
                            note="已被命令行覆盖替换，原值失效"))
                    nxt = {}
                    cur[seg] = nxt
                cur = nxt
            cur[segs[-1]] = v
        return merged, problems

    # ---- 结构检查 ---- #

    def check_structure(self, data: FreeDict) -> list[Problem]:
        """按表的键树走一遍：未知键 / 段形态异常 → 诊断条目。

        不抛错、不改 data：被忽略的段在下游取值时自然取不到，从而回落该字段
        的默认值。
        """
        problems: list[Problem] = []
        self._walk(data, self._shape, (), problems)
        return problems

    def _walk(self, raw: FreeDict, table: ConfigTable, prefix: tuple[str, ...],
              problems: list[Problem]) -> None:
        for key, value in raw.items():
            child = table.get(key)
            path = ".".join(prefix + (key,))
            if child is None:
                sugg = difflib.get_close_matches(
                    key, list(table), n=1, cutoff=0.6)
                problems.append(Problem(
                    path=path, reason="是未知配置键",
                    hint=(f"（是否想输入：{'.'.join(prefix + (sugg[0],))}）"
                          if sugg else "")))
                continue
            if isinstance(child, dict):
                if not isinstance(value, dict):
                    problems.append(Problem(
                        path=path,
                        reason=f"必须是对象，实际是 {type(value).__name__}",
                        note="已忽略该段，其下字段回落默认值"))
                    continue
                self._walk(value, child, prefix + (key,), problems)

    # ---- 逐字段适配 ---- #

    def adapt_all(self, data: FreeDict, *, root: Path,
                  from_text: Collection[tuple[str, ...]] = ()) \
            -> tuple[dict[tuple[str, ...], object], list[Problem]]:
        """逐字段 adapt + validate，返回 ``({路径: 值}, 诊断列表)``。

        值不合形态时（适配器 / validator 抛 :class:`AdaptFallback`）**回落**：
        回落值取信号里的替代值，没有就用 ``Field.default``，再走一遍 adapt +
        validator（与「字段缺失」同一条路径）。配置写错不该让程序起不来。
        """
        values: dict[tuple[str, ...], object] = {}
        problems: list[Problem] = []
        for path, f in self._fields:
            value = lookup(data, path)
            if value is MISSING:
                value = f.default
            try:
                if path in from_text and isinstance(value, str):
                    value = f.type.from_cli(value)
                value = f.type.adapt(value, root=root)
                if value is not None and f.validator is not None:
                    value = f.validator(value)
            except AdaptFallback as e:
                dotted = ".".join(path)
                fallback = f.default if e.value is UNSET else e.value
                problems.append(Problem(
                    path=dotted, reason=f"无效：{e.message}",
                    fallback=fallback))
                value = self._reflow(f, fallback, dotted, root)
            values[path] = value
        return values, problems

    def _reflow(self, f: Field, fallback: Any, dotted: str, root: Path) -> Any:
        """回落值再走一遍 adapt + validator；回落值本身也不可用 = 程序错误。"""
        try:
            value = f.type.adapt(fallback, root=root)
            if value is not None and f.validator is not None:
                value = f.validator(value)
            return value
        except AdaptFallback as e:
            raise ConfigError(f"{dotted} 的默认值无法使用：{e.message}") from e


__all__ = ["ConfigSchema"]
