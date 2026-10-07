# -*- coding: utf-8 -*-
"""覆盖表：用户手写的规则，按类别作用于 pipeline-like 目标。

覆盖目录（config 的 ``overrides`` 字段，默认 ``data/overrides/``）下的全部
``*.json`` 按文件名字典序合并为一张规则表；每条规则 = ``Selector``（匹配谁）
+ 两种动作之一：

- **点赋值**：``path`` + ``value``，``path`` 是**相对 params** 的 dot 路径；
- **整块替换**：``replace``（只允许 ``name`` / ``params``；``params`` 整块替换）。

三类目标（``category``）：``source`` / ``export`` / ``pipeline``，三者都是
pipeline-like，因此规则**只能修改 pipeline 内容**（pipeline 项的 ``module`` /
``params``），源与格式的其它字段不接受覆盖。

字符串便捷写法（等价于点赋值）::

    [category/]NAME[,NAME...][@M1,M2]$PATH=VALUE

    "source/sc@get-repo$strategy=tarball"
    "source,pipeline/a,*:bare$retry.max_times=100"
    "pipeline/f26e1f1d7726980e$retry.max_times=100"

对象写法（超集：任意 JSON 值、多值、通配）::

    {"selector": {"category": "source", "module": "shugudu.org:get-book"},
     "path": "base_url", "value": "https://suduguu.com/"}
    {"selector": {"identifier": "lgqm.halu.lu:*", "module": "*"},
     "path": "retry.max_times", "value": 100}
    {"selector": {"category": "source", "identifier": "…", "module": "…"},
     "replace": {"name": "some:new-mod", "params": {…}}}

匹配形态（category / NAME / module 三处都支持逗号列表）：

- ``*``                全部
- ``ns:*``             该命名空间全部
- ``*:bare``           跨命名空间同名（可多命中）
- ``ns:bare``          精确
- 裸 ``bare``          按名唯一匹配（内置优先；多义 → 未命中并提示）

未命中口径：基于**目标全集**判定 —— 规则的目标在全集里都不存在 → WARNING
（写错了）；存在但本次目标不匹配 → skip；目标命中而 module 未命中 → WARNING。
WARNING 进程内去重（占位符会反复执行同一 pipeline）。
"""
from __future__ import annotations

import copy
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Optional

from ..core.config import ConfigError, read_text_smart
from ..core.console import get_logger
from ..core.identifier import BUILTIN_NAMESPACE

if TYPE_CHECKING:  # 仅类型：SourceInfo 在函数内延迟 import（避免顶层耦合）
    from ..core.config import SourceInfo

_log = get_logger("pipeline.overrides")

CATEGORIES = ("source", "export", "pipeline")
"""覆盖目标的类别；三者都是 pipeline-like，规则只改 pipeline 内容。"""

DEFAULT_DIRNAME = "overrides"
"""覆盖目录名（相对 ``data_dir``；config 的 ``overrides`` 字段可改）。"""

_FILE_GLOB = "*.json"
_PIPELINE_PREFIX = "pipeline-"
_PIPELINE_GLOB = "pipeline-*.json"

_REPLACE_KEYS = ("name", "params")
_RULE_KEYS = ("selector", "path", "value", "replace")


class OverrideError(ValueError):
    """覆盖规则语法错误（文件侧包装成 ConfigError，命令行侧转用法错误）。"""


# =========================================================================== #
# 数据结构
# =========================================================================== #

@dataclass(frozen=True)
class Selector:
    """规则的匹配条件：类别 + 目标名 + 模块名。**不含 path。**

    ``categories`` 为空元组表示「类别未定」—— 只会出现在命令行解析
    （``--override`` 的类别由命令上下文补齐）；文件形态由 ``load_rules``
    拒绝空类别。
    """

    categories: tuple[str, ...]
    targets: tuple[str, ...] | None    # None = "*"
    modules: tuple[str, ...] | None    # None = 不限定


@dataclass
class Rule:
    """一条覆盖规则：Selector + 点赋值（path/value）或 replace。"""

    selector: Selector
    path: tuple[str, ...] | None = None
    value: Any = None
    replace: dict[str, Any] | None = None
    origin: str = ""                   # 来源描述（如 "tuning.json[0]" / "--override"）
    text: str = ""                     # 原文（告警展示与去重）


# =========================================================================== #
# 标量解析（字符串形态的 VALUE）
# =========================================================================== #

def parse_scalar(text: str) -> Any:
    """``true``/``false``/``null``/int/float 之外的原文串按字符串处理。"""
    low = str(text).strip().lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none"):
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        pass
    return text


# =========================================================================== #
# 解析：值列表（逗号）
# =========================================================================== #

def _as_values(raw: Any, *, what: str, prefix: str) -> list[str]:
    """字符串（按逗号拆）/ 数组 → 去空、strip 后的字符串列表。"""
    if isinstance(raw, str):
        raw_vals: list[Any] = raw.split(",")
    elif isinstance(raw, (list, tuple)):
        raw_vals = list(raw)
    else:
        raise OverrideError(f"{prefix}{what} 必须是字符串或数组")
    out: list[str] = []
    for v in raw_vals:
        s = str(v).strip()
        if not s:
            raise OverrideError(f"{prefix}{what} 含空项：{raw!r}")
        out.append(s)
    if not out:
        raise OverrideError(f"{prefix}{what} 不能为空")
    return out


def _names(raw: Any, what: str, *, prefix: str) -> tuple[str, ...] | None:
    """目标名 / 模块名列表；出现 ``*`` → ``None``（= 不限定）。"""
    if raw is None:
        return None
    vals = _as_values(raw, what=what, prefix=prefix)
    if "*" in vals:
        return None
    return tuple(vals)


def _categories(raw: Any, *, prefix: str,
                default_category: Optional[str]) -> tuple[str, ...]:
    if raw is None:
        if default_category:
            return (default_category,)
        return ()          # 未定：命令行由上下文补齐；文件形态由 load_rules 拒绝
    out: list[str] = []
    for c in _as_values(raw, what="category", prefix=prefix):
        if c not in CATEGORIES:
            raise OverrideError(
                f"{prefix}未知 category：{c!r}（可用：{', '.join(CATEGORIES)}）")
        if c not in out:
            out.append(c)
    return tuple(out)


# =========================================================================== #
# 解析：selector
# =========================================================================== #

def _split_selector_path(text: str, *, prefix: str
                         ) -> tuple[str, tuple[str, ...] | None]:
    """把 ``NAME[@MODS]$PATH`` 切成 ``(NAME[@MODS], PATH)``；无 ``$`` → path=None。"""
    if "$" not in text:
        return text.strip(), None
    head, _, tail = text.partition("$")
    return head.strip(), _parse_path(tail, prefix=prefix)


def _parse_path(text: str, *, prefix: str) -> tuple[str, ...]:
    """dot 路径（相对 params）；数字段保留给索引。"""
    text = str(text or "").strip()
    if not text:
        raise OverrideError(f"{prefix}path 为空")
    parts = tuple(p.strip() for p in text.split("."))
    if any(not p for p in parts):
        raise OverrideError(f"{prefix}path 含空段：{text!r}")
    if parts[0] == "params":
        raise OverrideError(
            f"{prefix}path 相对 params，不要再写 'params.' 前缀：{text!r}")
    return parts


def _parse_selector_str(text: str, *, prefix: str,
                        default_category: Optional[str]) -> Selector:
    text = str(text or "").strip()
    if not text:
        raise OverrideError(f"{prefix}selector 不能为空")
    if "!" in text:
        raise OverrideError(
            f"{prefix}不再支持 '!' 形态：{text!r}"
            f"（path 相对 params，请改用 NAME[@MODS]$PATH=VALUE）")
    if "$" in text:
        raise OverrideError(
            f"{prefix}selector 里不应含 '$'：{text!r}（path 属规则本身）")

    head = text
    categories: tuple[str, ...] | None = None
    if "/" in head:
        cat_raw, _, head = head.partition("/")
        categories = _categories(cat_raw, prefix=prefix, default_category=None)

    modules: tuple[str, ...] | None = None
    if "@" in head:
        name_raw, _, mod_raw = head.rpartition("@")
        modules = _names(mod_raw, "module", prefix=prefix)
    else:
        name_raw = head

    targets = _names(name_raw, "NAME", prefix=prefix)
    if categories is None:
        categories = _categories(None, prefix=prefix,
                                 default_category=default_category)
    return Selector(categories=categories, targets=targets, modules=modules)


def _parse_selector_dict(raw: dict[str, Any], *, prefix: str,
                         default_category: Optional[str]) -> Selector:
    unknown = set(raw) - {"category", "identifier", "module"}
    if unknown:
        hint = "（path / value / replace 属规则顶层，不在 selector 内）" \
            if unknown & {"path", "value", "replace"} else ""
        raise OverrideError(
            f"{prefix}selector 不认识的键：{sorted(unknown)}{hint}")

    raw_cat = raw.get("category")
    if raw_cat is None:
        # 带 identifier（目标名）的规则天然是 source 类别（唯一可推断的组合）
        inferred = ("source",) if "identifier" in raw else None
        categories = _categories(inferred, prefix=prefix,
                                 default_category=default_category)
    else:
        categories = _categories(raw_cat, prefix=prefix, default_category=None)

    return Selector(
        categories=categories,
        targets=_names(raw.get("identifier"), "identifier", prefix=prefix),
        modules=_names(raw.get("module"), "module", prefix=prefix),
    )


def parse_selector(spec: str | dict, *, default_category: Optional[str] = None,
                   where: str = "") -> Selector:
    """解析 selector（字符串 / 对象），不含 path。"""
    prefix = f"{where}：" if where else ""
    if isinstance(spec, str):
        return _parse_selector_str(spec, prefix=prefix,
                                   default_category=default_category)
    if isinstance(spec, dict):
        return _parse_selector_dict(spec, prefix=prefix,
                                    default_category=default_category)
    raise OverrideError(f"{prefix}selector 必须是字符串或对象")


# =========================================================================== #
# 解析：规则
# =========================================================================== #

def _parse_replace(raw: Any, *, prefix: str) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw:
        raise OverrideError(
            f"{prefix}replace 必须是非空对象（可含 name / params）")
    unknown = set(raw) - set(_REPLACE_KEYS)
    if unknown:
        raise OverrideError(
            f"{prefix}replace 只允许 name / params，得到：{sorted(unknown)}")
    out: dict[str, Any] = {}
    if "name" in raw:
        name = str(raw["name"] or "").strip()
        if not name:
            raise OverrideError(f"{prefix}replace.name 不能为空")
        out["name"] = name
    if "params" in raw:
        params = raw["params"]
        if not isinstance(params, dict):
            raise OverrideError(f"{prefix}replace.params 必须是对象")
        out["params"] = params
    return out


def _rule_text(item: Any) -> str:
    if isinstance(item, str):
        return item
    try:
        text = json.dumps(item, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = str(item)
    return text if len(text) <= 160 else text[:157] + "..."


def parse_rule(item: str | dict, *, default_category: Optional[str] = None,
               where: str = "") -> Rule:
    """解析一条规则（字符串便捷写法 / 对象形态）。"""
    prefix = f"{where}：" if where else ""
    origin = where or ""
    text = _rule_text(item)

    if isinstance(item, str):
        raw_text = item.strip()
        if not raw_text:
            raise OverrideError(f"{prefix}规则不能为空")
        if "=" not in raw_text:
            raise OverrideError(f"{prefix}字符串规则缺少 '='：{raw_text!r}")
        left, _, value_s = raw_text.rpartition("=")
        if "!" in left:
            raise OverrideError(
                f"{prefix}不再支持 '!' 形态：{raw_text!r}"
                f"（path 相对 params，请改用 NAME[@MODS]$PATH=VALUE）")
        sel_text, path = _split_selector_path(left, prefix=prefix)
        if path is None:
            raise OverrideError(
                f"{prefix}缺少 '$'（应为 [category/]NAME[@MODS]$PATH=VALUE）："
                f"{raw_text!r}")
        selector = parse_selector(sel_text, default_category=default_category,
                                  where=where)
        return Rule(selector=selector, path=path,
                    value=parse_scalar(value_s), origin=origin, text=text)

    if not isinstance(item, dict):
        raise OverrideError(
            f"{prefix}规则必须是字符串或对象，实际 {type(item).__name__}")
    unknown = set(item) - set(_RULE_KEYS)
    if unknown:
        raise OverrideError(
            f"{prefix}规则不认识的键：{sorted(unknown)}"
            f"（可用：{', '.join(_RULE_KEYS)}）")
    if "selector" not in item:
        raise OverrideError(f"{prefix}规则缺少 selector")

    has_path = "path" in item
    has_value = "value" in item
    has_replace = "replace" in item
    if has_replace and (has_path or has_value):
        raise OverrideError(f"{prefix}replace 与 path / value 互斥")

    raw_sel = item["selector"]
    sel_path: tuple[str, ...] | None = None
    if isinstance(raw_sel, str):
        sel_text, sel_path = _split_selector_path(raw_sel, prefix=prefix)
        selector = parse_selector(sel_text, default_category=default_category,
                                  where=where)
    else:
        selector = parse_selector(raw_sel, default_category=default_category,
                                  where=where)

    if has_replace:
        if sel_path is not None:
            raise OverrideError(
                f"{prefix}selector 已含 '$path'，不能再给 replace")
        return Rule(selector=selector,
                    replace=_parse_replace(item["replace"], prefix=prefix),
                    origin=origin, text=text)

    if sel_path is not None and has_path:
        raise OverrideError(
            f"{prefix}path 给了两次（selector 里的 '$' 与顶层 path）")
    path = _parse_path(item["path"], prefix=prefix) if has_path else sel_path
    if path is None:
        raise OverrideError(f"{prefix}规则需要 path + value，或 replace")
    if not has_value:
        raise OverrideError(f"{prefix}path 形态需要 value")
    return Rule(selector=selector, path=path, value=item["value"],
                origin=origin, text=text)


# =========================================================================== #
# 匹配
# =========================================================================== #

def _split_name(name: str) -> tuple[str, str]:
    ns, sep, bare = name.partition(":")
    return (ns, bare) if sep else ("", name)


def _ns(name: str) -> str:
    return _split_name(name)[0]


def _bare(name: str) -> str:
    return _split_name(name)[1]


def _resolve_bare(bare: str, names: list[str]) -> list[str] | None:
    """裸名唯一匹配（内置优先）；多义 → ``None``。"""
    hits = [n for n in names if _bare(n) == bare]
    if not hits:
        return []
    builtin = [n for n in hits if _ns(n) in ("", BUILTIN_NAMESPACE)]
    if len(builtin) == 1:
        return builtin
    if len(hits) == 1:
        return hits
    return None


def match_names(patterns: tuple[str, ...] | None,
                names: Iterable[str]) -> tuple[list[str], Optional[str]]:
    """按五形态匹配目标名（category / NAME / module 通用）；返回 ``(命中, 未命中原因)``。"""
    pool = list(names)
    if patterns is None:
        return pool, None

    hits: list[str] = []
    reasons: list[str] = []

    def _take(items: Iterable[str]) -> None:
        for n in items:
            if n not in hits:
                hits.append(n)

    for pat in patterns:
        p = pat.strip()
        if p == "*":
            _take(pool)
            continue
        if p.startswith("*:") and p.count(":") == 1:
            found = [n for n in pool if _bare(n) == p[2:]]
        elif p.endswith(":*") and p.count(":") == 1:
            found = [n for n in pool if _ns(n) == p[:-2]]
        elif ":" in p:
            ns, _, bare = p.partition(":")
            found = [n for n in pool if _split_name(n) == (ns, bare)]
        else:
            found = _resolve_bare(p, pool)
            if found is None:
                cand = ", ".join(n for n in pool if _bare(n) == p)
                reasons.append(f"裸名 {p!r} 命中多个（{cand}）：请改用 ns:bare")
                continue
        if not found:
            reasons.append(f"未找到 {p!r}")
            continue
        _take(found)
    return hits, ("；".join(reasons) or None)


def _select_items(items: list[dict[str, Any]],
                  modules: tuple[str, ...] | None
                  ) -> tuple[list[dict[str, Any]], list[str]]:
    """按模块条件挑选 pipeline 项；返回 ``(命中项, 未命中原因)``。"""
    if modules is None:
        return list(items), []
    hits: list[dict[str, Any]] = []
    reasons: list[str] = []
    seen: set[int] = set()
    names = [str(it.get("module") or "") for it in items]

    def _take(found: list[dict[str, Any]]) -> None:
        for it in found:
            if id(it) not in seen:
                seen.add(id(it))
                hits.append(it)

    for m in modules:
        if m == "*":
            _take(list(items))
            continue
        if m.isdigit():
            idx = int(m)
            if 0 <= idx < len(items):
                _take([items[idx]])
            else:
                reasons.append(f"pipeline 索引越界：{m}（共 {len(items)} 项）")
            continue
        matched, reason = match_names((m,), names)
        if reason:
            reasons.append(f"module {m!r}：{reason}")
            continue
        _take([it for it, name in zip(items, names) if name and name in matched])
    return hits, reasons


# =========================================================================== #
# 写入
# =========================================================================== #

def _set_path(target: dict[str, Any], path: list[str], value: Any) -> None:
    """按 dot 路径写值（相对 params）；中间缺失的 dict / list 自动补。"""
    cur: Any = target
    for p in path[:-1]:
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
    last = path[-1]
    if isinstance(cur, dict):
        cur[last] = value
    elif isinstance(cur, list) and last.isdigit():
        idx = int(last)
        if 0 <= idx < len(cur):
            cur[idx] = value


def _apply_rule_to_items(items: list[dict[str, Any]], rule: Rule, *,
                         warn_missing: bool = True) -> None:
    """把一条规则作用到 pipeline 项列表（就地修改）。

    ``warn_missing=False``：模块未命中不告警（调用方已按**目标全集**判过
    一次 —— 同一规则会套用到多个目标，单个目标没有某模块是正常的）。
    """
    if not items:
        if warn_missing:
            _warn(rule, "目标没有可覆盖的 pipeline 内容")
        return
    hits, reasons = _select_items(items, rule.selector.modules)
    if warn_missing:
        for reason in reasons:
            _warn(rule, reason)
    for it in hits:
        if rule.replace is not None:
            if "name" in rule.replace:
                it["module"] = rule.replace["name"]
            if "params" in rule.replace:
                it["params"] = copy.deepcopy(rule.replace["params"])
            continue
        params = it.get("params")
        if not isinstance(params, dict):
            params = {}
            it["params"] = params
        _set_path(params, list(rule.path or ()), rule.value)


# =========================================================================== #
# 告警（进程内去重：占位符会反复执行同一 pipeline）
# =========================================================================== #

_warned: set[tuple[str, str, str]] = set()


def _warn(rule: Rule, reason: str) -> None:
    key = (rule.origin, rule.text, reason)
    if key in _warned:
        return
    _warned.add(key)
    _log.warning("覆盖规则未生效（%s）：%s", rule.origin or rule.text, reason)


# =========================================================================== #
# 应用入口（均返回新对象，不改入参）
# =========================================================================== #

def _rules_for(rules: Iterable[Rule], category: str) -> list[Rule]:
    return [r for r in rules if category in r.selector.categories]


def _source_raw(source: "SourceInfo") -> dict[str, Any]:
    raw = asdict(source)
    if source.pipeline is not None:
        raw["pipeline"] = copy.deepcopy(source.pipeline)
    return raw


def _source_from_raw(source: "SourceInfo", raw: dict[str, Any]) -> "SourceInfo":
    from ..core.config import SourceInfo
    return SourceInfo(
        id=source.id,                     # 标识不可被覆盖（它是身份）
        name=str(raw.get("name", source.name)),
        description=str(raw.get("description", source.description)),
        path=str(raw.get("path", source.path)),
        method=dict(raw.get("method") or {}),
        pipeline=raw.get("pipeline", source.pipeline),
        parallel=raw.get("parallel", source.parallel),
        default=bool(raw.get("default", source.default)),
        namespace=source.namespace,
    )


def _apply_rule_to_container(raw: dict[str, Any], rule: Rule, *,
                             warn_missing: bool = True) -> None:
    pipeline = raw.get("pipeline")
    if not isinstance(pipeline, list) or not pipeline:
        if warn_missing:
            _warn(rule, "目标没有可覆盖的 pipeline 内容")
        return
    items = [it for it in pipeline if isinstance(it, dict)]
    _apply_rule_to_items(items, rule, warn_missing=warn_missing)


def _warn_missing_modules(rule: Rule, module_pool: list[str]) -> None:
    """按目标全集判定模块名/索引是否写得出来（写错 → 一条 WARNING）。"""
    for m in rule.selector.modules or ():
        if m == "*":
            continue
        if m.isdigit():
            continue                    # 索引是目标相关的，无法按全集判定
        _hits, reason = match_names((m,), module_pool)
        if reason:
            _warn(rule, f"module {m!r}：{reason}")


def apply_source_rules(sources: list["SourceInfo"],
                       rules: Iterable[Rule], *,
                       all_names: Optional[Iterable[str]] = None
                       ) -> list["SourceInfo"]:
    """对源列表应用 ``category=source`` 的规则；返回新列表。"""
    active = _rules_for(rules, "source")
    if not active or not sources:
        return list(sources)

    pool = list(all_names) if all_names is not None else \
        [s.qualified_name for s in sources]
    by_name: dict[str, "SourceInfo"] = {}
    for s in sources:
        by_name.setdefault(s.qualified_name, s)
        by_name.setdefault(s.id, s)

    # 模块名存在性按「源的并集」判定一次：一条规则会套用到多个源，
    # 单个源没有某模块是正常的（静默跳过），名字写错才值得报警。
    module_pool = sorted({str(it.get("module") or "")
                          for s in sources
                          for it in (s.pipeline or [])
                          if isinstance(it, dict)} - {""})

    raws: dict[str, dict[str, Any]] = {}
    for rule in active:
        hits, reason = match_names(rule.selector.targets, pool)
        if reason:
            _warn(rule, reason)
        _warn_missing_modules(rule, module_pool)
        for n in hits:
            s = by_name.get(n)
            if s is None:
                continue
            raw = raws.get(s.qualified_name)
            if raw is None:
                raw = _source_raw(s)
                raws[s.qualified_name] = raw
            _apply_rule_to_container(raw, rule, warn_missing=False)

    out: list["SourceInfo"] = []
    for s in sources:
        raw = raws.get(s.qualified_name)
        out.append(s if raw is None else _source_from_raw(s, raw))
    return out


def apply_format_rules(fmt: dict[str, Any], rules: Iterable[Rule], *,
                       all_names: Optional[Iterable[str]] = None
                       ) -> dict[str, Any]:
    """对单个导出格式应用 ``category=export`` 的规则；返回新 dict。"""
    active = _rules_for(rules, "export")
    if not active:
        return fmt

    name = str(fmt.get("id") or "")
    pool = list(all_names) if all_names is not None else [name]
    raw = copy.deepcopy(fmt)
    for rule in active:
        hits, reason = match_names(rule.selector.targets, pool)
        if reason:
            _warn(rule, reason)
        if name not in hits:
            continue
        _apply_rule_to_container(raw, rule)
    return raw


def apply_pipeline_rules(steps: list[Any], rules: Iterable[Rule], *,
                         pipeline_name: str,
                         all_names: Optional[Iterable[str]] = None
                         ) -> list[Any]:
    """对单个占位符 pipeline 的步骤应用 ``category=pipeline`` 的规则。

    ``pipeline_name`` 是该 pipeline 的名字（``pipeline-<hash>.json`` 的 hash）。
    """
    active = _rules_for(rules, "pipeline")
    if not active or not steps:
        return steps

    pool = list(all_names) if all_names is not None else [pipeline_name]
    out = copy.deepcopy(steps)
    items = [it for it in out if isinstance(it, dict)]
    for rule in active:
        hits, reason = match_names(rule.selector.targets, pool)
        if reason:
            _warn(rule, reason)
        if pipeline_name not in hits:
            continue
        _apply_rule_to_items(items, rule)
    return out


# =========================================================================== #
# 目录加载（含 mtime / size 签名缓存）
# =========================================================================== #

_rules_cache: dict[tuple, list[Rule]] = {}
_names_cache: dict[tuple, tuple[str, ...]] = {}


def _dir_signature(d: Path, *, pattern: str = _FILE_GLOB) -> tuple:
    """目录内容签名：``(文件名, mtime_ns, size)``；不读文件内容。"""
    if not d.is_dir():
        return ()
    out: list[tuple[str, int, int]] = []
    for p in sorted(d.glob(pattern)):
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file():
            out.append((p.name, st.st_mtime_ns, st.st_size))
    return tuple(out)


def _load_file(path: Path) -> list[Rule]:
    try:
        text = read_text_smart(path.name, path.read_bytes())
    except (OSError, ValueError) as e:
        raise ConfigError(f"覆盖表读取失败：{e}", path=path) from e
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigError(
            f"覆盖表不是合法 JSON：{e.msg}（第 {e.lineno} 行第 {e.colno} 列）",
            path=path) from e
    if not isinstance(raw, list):
        raise ConfigError(
            f"覆盖表顶层必须是数组，实际是 {type(raw).__name__}", path=path)
    rules: list[Rule] = []
    for i, item in enumerate(raw):
        try:
            rule = parse_rule(item, where=f"{path.name}[{i}]")
        except OverrideError as e:
            raise ConfigError(str(e), path=path) from e
        if not rule.selector.categories:
            raise ConfigError(
                f"{path.name}[{i}]：规则必须能推断出 category"
                f"（写 {'/'.join(CATEGORIES)}，或带 source 字段）", path=path)
        rules.append(rule)
    return rules


def load_rules(overrides_dir: Path | str) -> list[Rule]:
    """读覆盖目录下全部 ``*.json``（名字字典序）并合并为一张规则表。

    目录不存在 → 空表（零开销）；文件语法错 → ``ConfigError``（fail-fast）。
    按「文件名 + mtime + size」签名缓存，占位符热路径不重复读盘。
    """
    d = Path(overrides_dir)
    sig = _dir_signature(d)
    key = ("rules", str(d), sig)
    cached = _rules_cache.get(key)
    if cached is not None:
        return list(cached)

    rules: list[Rule] = []
    if d.is_dir():
        for p in sorted(d.glob(_FILE_GLOB)):
            if p.is_file():
                rules.extend(_load_file(p))
    _rules_cache.clear()
    _rules_cache[key] = rules
    return list(rules)


def pipeline_names(lock_dir: Path | str) -> tuple[str, ...]:
    """``lock`` 目录下全部占位符 pipeline 名（``pipeline-<hash>.json`` 的 hash）。

    作为 ``pipeline`` 类别规则的「目标全集」（判定未命中）；带签名缓存。
    """
    d = Path(lock_dir)
    sig = _dir_signature(d, pattern=_PIPELINE_GLOB)
    key = ("names", str(d), sig)
    cached = _names_cache.get(key)
    if cached is not None:
        return cached

    names: list[str] = []
    for p in sorted(d.glob(_PIPELINE_GLOB)):
        stem = p.name[len(_PIPELINE_PREFIX):-len(".json")]
        if stem:
            names.append(stem)
    _names_cache.clear()
    _names_cache[key] = tuple(names)
    return tuple(names)


def reset_caches() -> None:
    """清空覆盖表 / 名字缓存与告警去重（重载配置与测试用）。"""
    _rules_cache.clear()
    _names_cache.clear()
    _warned.clear()


__all__ = [
    "CATEGORIES", "DEFAULT_DIRNAME", "OverrideError", "Rule", "Selector",
    "parse_selector", "parse_rule", "parse_scalar", "match_names",
    "load_rules", "pipeline_names", "reset_caches",
    "apply_source_rules", "apply_format_rules", "apply_pipeline_rules",
]
