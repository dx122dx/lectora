# -*- coding: utf-8 -*-
"""-cKEY=VALUE / --config / --override 解析与字段覆盖。"""
from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from ..core.config import SourceInfo
from ..core.identifier import same_identifier

# --------------------------------------------------------------------------- #
# -cKEY=VALUE
# --------------------------------------------------------------------------- #

def _extract_overrides(argv: list[str]) -> tuple[dict[str, str], list[str]]:
    """扫描 argv，剥离所有 ``-cKEY=VALUE`` 形式的配置覆盖。"""
    overrides: dict[str, str] = {}
    rest: list[str] = []
    i = 0
    n = len(argv)
    while i < n:
        a = argv[i]

        if (a.startswith("-c") and len(a) > 3 and a[2] != "-"
                and "=" in a[2:]):
            key, _, value = a[2:].partition("=")
            overrides[key] = value
            i += 1
            continue

        if (a.startswith("-c") and len(a) > 2 and a[2] != "-"
                and "=" not in a[2:] and i + 1 < n):
            nxt = argv[i + 1]
            if nxt.startswith(".") and "=" in nxt:
                key, _, value = nxt[1:].partition("=")
                if key:
                    overrides[a[2:] + "." + key] = value
                    i += 2
                    continue

        rest.append(a)
        i += 1
    return overrides, rest


# --------------------------------------------------------------------------- #
# --config
# --------------------------------------------------------------------------- #

def _extract_config_file(argv: list[str]
                         ) -> tuple[Optional[str], list[str]]:
    """扫描 argv，剥离 ``--config FILE`` / ``--config=FILE``。"""
    config_file: Optional[str] = None
    rest: list[str] = []
    i = 0
    n = len(argv)
    while i < n:
        a = argv[i]
        if a == "--config":
            if i + 1 < n:
                config_file = argv[i + 1]
                i += 2
                continue
            rest.append(a)
            i += 1
            continue
        if a.startswith("--config="):
            config_file = a[len("--config="):]
            i += 1
            continue
        rest.append(a)
        i += 1
    return config_file, rest


# --------------------------------------------------------------------------- #
# --override
# --------------------------------------------------------------------------- #

def _parse_scalar(v: str) -> Any:
    low = v.strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none"):
        return None
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    return v


def _split_path(s: str) -> list[str]:
    return [p.strip() for p in s.split(".") if p.strip()]


@dataclass
class OverrideSpec:
    """一条 ``--override`` 规则。

    kind：
        "root"           → 改 NAME 对应的 dict 根（PATH 相对根）
        "all_params"     → 改 pipeline 里所有 module 的 params
        "module_params"  → 改 pipeline 里指定 module 的 params
    """

    source: str
    kind: str
    path: list[str] = field(default_factory=list)
    value: Any = None
    modules: list[str] = field(default_factory=list)


def _override_type(s: str) -> OverrideSpec:
    """解析 ``NAME[!|$|@MODS$]PATH=VALUE``。

    切分（从右往左）：
        =  最后出现处 → 分 spec / value
        $  有 → params 级；左侧再看 @
        !  无 $ 时 → root 级
    """
    if "=" not in s:
        raise argparse.ArgumentTypeError(
            f"应为 NAME[!|$|@MODS$]PATH=VALUE：{s!r}")
    left, _, value_s = s.rpartition("=")
    value = _parse_scalar(value_s)

    if "$" in left:
        pre, _, rest = left.rpartition("$")
        path = _split_path(rest)
        if not path:
            raise argparse.ArgumentTypeError(f"路径为空：{s!r}")
        if not pre:
            raise argparse.ArgumentTypeError(f"NAME 为空：{s!r}")

        if "@" in pre:
            name, _, mods_s = pre.rpartition("@")
            name = name.strip()
            if not name:
                raise argparse.ArgumentTypeError(f"NAME 为空：{s!r}")
            mods = [m.strip() for m in mods_s.split(",") if m.strip()]
            if not mods:
                raise argparse.ArgumentTypeError(
                    f"MODULES 为空（@ 后需列 module）：{s!r}")
            return OverrideSpec(source=name, kind="module_params",
                                path=path, value=value, modules=mods)

        return OverrideSpec(source=pre.strip(), kind="all_params",
                            path=path, value=value)

    if "!" in left:
        name, _, rest = left.rpartition("!")
        name = name.strip()
        if not name:
            raise argparse.ArgumentTypeError(f"NAME 为空：{s!r}")
        path = _split_path(rest)
        if not path:
            raise argparse.ArgumentTypeError(f"路径为空：{s!r}")
        return OverrideSpec(source=name, kind="root",
                            path=path, value=value)

    raise argparse.ArgumentTypeError(
        f"缺少 '!' 或 '$' 分隔符：{s!r}")


def _group_overrides(entries: list[OverrideSpec]
                     ) -> dict[str, list[OverrideSpec]]:
    out: dict[str, list[OverrideSpec]] = {}
    for spec in entries:
        out.setdefault(spec.source, []).append(spec)
    return out


# --------------------------------------------------------------------------- #
# 应用
# --------------------------------------------------------------------------- #

def _set_path(obj: Any, parts: list[str], value: Any) -> None:
    """按 dot 路径写值；中间缺失的 dict / list 会自动补。"""
    cur: Any = obj
    for p in parts[:-1]:
        if isinstance(cur, dict):
            nxt = cur.get(p)
            if not isinstance(nxt, (dict, list)):
                nxt = {}
                cur[p] = nxt
            cur = nxt
        elif isinstance(cur, list):
            if not p.isdigit():
                return
            idx = int(p)
            if idx < 0 or idx >= len(cur):
                return
            nxt = cur[idx]
            if not isinstance(nxt, (dict, list)):
                nxt = {}
                cur[idx] = nxt
            cur = nxt
        else:
            return
    last = parts[-1]
    if isinstance(cur, dict):
        cur[last] = value
    elif isinstance(cur, list) and last.isdigit():
        idx = int(last)
        if 0 <= idx < len(cur):
            cur[idx] = value


def _ensure_params(item: dict) -> dict:
    params = item.get("params")
    if not isinstance(params, dict):
        params = {}
        item["params"] = params
    return params


def _iter_pipeline(raw: dict[str, Any]) -> list[dict]:
    pipeline = raw.get("pipeline")
    if not isinstance(pipeline, list) or not pipeline:
        raise ValueError("source / format 没有 pipeline")
    for i, item in enumerate(pipeline):
        if not isinstance(item, dict):
            raise ValueError(
                f"pipeline[{i}] 不是 dict：{type(item).__name__}"
                f"（应在读入时归一化）")
    return pipeline


def _set_all_params(raw: dict[str, Any],
                    path: list[str], value: Any) -> None:
    for item in _iter_pipeline(raw):
        _set_path(_ensure_params(item), path, value)


def _set_module_params(raw: dict[str, Any],
                       modules: list[str],
                       path: list[str], value: Any, *,
                       registry) -> None:
    from ..module.registry import get_module

    pipeline = _iter_pipeline(raw)
    hits = 0

    for m in modules:
        if m.isdigit():
            idx = int(m)
            if idx < 0 or idx >= len(pipeline):
                raise ValueError(
                    f"pipeline 索引越界：{idx}（共 {len(pipeline)} 项）")
            _set_path(_ensure_params(pipeline[idx]), path, value)
            hits += 1
            continue

        try:
            mod = get_module(m, registry=registry)
        except KeyError as e:
            raise ValueError(f"未找到 module：{m}（{e}）") from e
        target = mod.manifest.qualified_name

        matched = False
        for item in pipeline:
            name = item.get("module")
            if not isinstance(name, str) or not name:
                continue
            # pipeline 里裸名 / ns:bare 两种写法都可能出现 → 按标识比较
            if same_identifier(name, target):
                _set_path(_ensure_params(item), path, value)
                matched = True
                hits += 1
        if not matched:
            raise ValueError(
                f"pipeline 中没有 module == {target.qualified}")

    if hits == 0:
        raise ValueError("没有匹配到任何 pipeline 项")


def _apply_overrides(raw: dict[str, Any],
                     entries: list[OverrideSpec], *,
                     registry) -> None:
    """在 raw（dict，就地修改）上应用一组规则。"""
    for spec in entries:
        if spec.kind == "root":
            _set_path(raw, spec.path, spec.value)
        elif spec.kind == "all_params":
            _set_all_params(raw, spec.path, spec.value)
        elif spec.kind == "module_params":
            _set_module_params(raw, spec.modules, spec.path, spec.value,
                               registry=registry)
        else:
            raise ValueError(f"未知 override kind：{spec.kind!r}")


def _apply_source_overrides(source: SourceInfo,
                            grouped: dict[str, list[OverrideSpec]], *,
                            registry) -> SourceInfo:
    entries = (grouped.get(source.qualified_name)
               or grouped.get(source.name))
    if not entries:
        return source

    raw: dict[str, Any] = asdict(source)
    if source.pipeline is not None:
        raw["pipeline"] = copy.deepcopy(source.pipeline)

    _apply_overrides(raw, entries, registry=registry)

    pipeline_out = raw.get("pipeline")
    if pipeline_out is not None and not isinstance(pipeline_out, list):
        raise ValueError(
            f"override 后 pipeline 类型非法："
            f"{type(pipeline_out).__name__}")

    return SourceInfo(
        name=source.name,
        description=str(raw.get("description", source.description)),
        path=str(raw.get("path", source.path)),
        method=dict(raw.get("method") or {}),
        pipeline=pipeline_out,
        parallel=raw.get("parallel", source.parallel),
        default=bool(raw.get("default", source.default)),
        namespace=source.namespace,
    )


def _grouped_for_format(grouped: dict[str, list[OverrideSpec]],
                        name: str) -> Optional[list[OverrideSpec]]:
    """取与 ``name`` 同一标识的 override 组（``ns:bare`` ↔ 裸名等价）。"""
    for key, entries in grouped.items():
        if same_identifier(key, name):
            return entries
    return None


def _apply_format_overrides(fmt: dict[str, Any],
                            grouped: dict[str, list[OverrideSpec]], *,
                            registry) -> dict[str, Any]:
    """对导出格式 dict 应用一组规则；返回新 dict（不就地改）。

    ``grouped`` 的键来自命令行（``-f`` 与 ``--override NAME$…`` 两处都写这
    个名字），按 :func:`..core.identifier.same_identifier` 比较：``txt`` 与
    ``builtin:txt`` 命中同一组。
    """
    name = str(fmt.get("name") or "")
    entries = _grouped_for_format(grouped, name)
    if not entries:
        return fmt

    raw: dict[str, Any] = copy.deepcopy(fmt)
    _apply_overrides(raw, entries, registry=registry)
    return raw


__all__ = [
    "_extract_overrides", "_extract_config_file",
    "OverrideSpec", "_override_type",
    "_group_overrides", "_grouped_for_format",
    "_apply_source_overrides", "_apply_format_overrides",
]